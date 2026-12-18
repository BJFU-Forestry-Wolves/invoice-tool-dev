'use strict';
const path = require('node:path');
const {spawn} = require('node:child_process');
const {randomBytes, createHash} = require('node:crypto');
const {once} = require('node:events');
const fs = process.versions.electron ? require('original-fs') : require('node:fs');
const fsp = fs.promises;
const {inventory, buildId, verifyManifest, rebuild} = require('./update-delta.cjs');
const {createUpdateService} = require('./update-service.cjs');
const hash = data => createHash('sha256').update(data).digest('hex');
const marker = '.invoice-electron-install';
const uninstaller = '卸载工作台.exe';
const prefix = '.invoice-update-';
const helper = 'resources/Updater.exe';

async function installationFiles(root) {
  const files = [];
  for (const name of [marker, uninstaller]) {
    const file = path.join(root, name);
    const stat = await fsp.lstat(file).catch(e => {
      if (e.code !== 'ENOENT') throw e;
    });
    if (!stat) continue;
    if (!stat.isFile() || stat.isSymbolicLink() || stat.size > 1048576)
      throw Error('安装信息异常，请使用完整安装包');
    const bytes = await fsp.readFile(file);
    if (name === marker && bytes.toString('utf8').replace(/^\uFEFF/, '') !== 'InvoicePlatformWorkbench')
      throw Error('无法验证安装标记');
    files.push({path:name, size:bytes.length, sha256:hash(bytes)});
  }
  if (files.length === 1) throw Error('安装信息不完整，请使用完整安装包');
  return files;
}

// The updater receives a hash pinned by this running, verified copy. No path or
// executable is supplied by the renderer. The plan is outside both app trees.
async function prepare({root, current, publicKey, raw, signature, file}) {
  const manifest = verifyManifest(raw, signature, publicKey);
  const delta = manifest.deltas.find(d => d.fromVersion === current);
  const oldFiles = await inventory(root);
  if (!delta || buildId(oldFiles) !== delta.fromBuild) throw Error('本地文件已变化，请使用完整包');
  const extra = await installationFiles(root);
  const parent = path.dirname(root);
  const disk = await fsp.statfs(parent);
  if (disk.bavail * disk.bsize < manifest.files.reduce((n,f)=>n+f.size, 128*1024*1024))
    throw Error('程序所在磁盘空间不足，请释放空间后重试');
  const nonce = randomBytes(16).toString('hex');
  const tx = path.join(parent, prefix + nonce);
  await fsp.mkdir(tx);
  const stage = path.join(tx, 'stage');
  try {
    await fsp.mkdir(stage);
    await rebuild(root, stage, file, manifest, delta);
    for (const item of extra)
      await fsp.copyFile(path.join(root,item.path), path.join(stage,item.path), fs.constants.COPYFILE_EXCL);
    const exe = path.join(tx,'Updater.exe');
    await fsp.copyFile(path.join(root,helper),exe,fs.constants.COPYFILE_EXCL);
    if (hash(await fsp.readFile(exe)) !== oldFiles.find(f => f.path === helper)?.sha256)
      throw Error('更新助手验证失败');
    const plan = JSON.stringify({root,installed:!!extra.length,version:manifest.version,nonce,
      files:manifest.files.concat(extra),oldFiles:oldFiles.concat(extra)});
    await fsp.writeFile(path.join(tx,'plan.json'),plan,{flag:'wx'});
    return {tx,exe,digest:hash(plan),nonce};
  } catch (e) {
    await fsp.rm(tx,{recursive:true,force:true}).catch(()=>{});
    throw e;
  }
}

function registerUpdates({app,window,ipcMain,shell,isMain,connection,hasChildren}) {
  const root = path.dirname(process.execPath);
  const dir = path.join(app.getPath('userData'),'updates');
  const installed = fs.existsSync(path.join(root,marker));
  const current = app.getVersion();
  const publicKey = app.isPackaged ? require('node:fs').readFileSync(path.join(__dirname,'update-public.pem'),'utf8') : '';
  const nonce = app.commandLine.getSwitchValue('invoice-update-ready');
  const checkIdle = async () => {
    if (hasChildren()) throw Error('请先关闭复核和预览窗口');
    const local = connection();
    if (!local) throw Error('请等待工作台就绪');
    const query = async route => {
      const response = await fetch(local.base + '/api/v1/' + route, {
        headers:{Authorization:'Bearer '+local.token},redirect:'error',signal:AbortSignal.timeout(5000)});
      if (!response.ok) throw Error('无法确认任务状态，请稍后重试');
      return response.json();
    };
    const [workspaces,models] = await Promise.all([query('workspaces'),query('models')]);
    if (workspaces.some(w=>w.busy) || models.installing || hasChildren())
      throw Error('请等待所有任务完成并关闭其他窗口');
    if (await window.webContents.executeJavaScript(
      "!!document.querySelector('[data-dirty=\"true\"],dialog[open]:not(.update-panel),.modal-backdrop')"))
      throw Error('请先保存修改并关闭弹窗');
  };
  let installing = false, handedOff = false;
  const service = createUpdateService({
    current, installed, dir, publicKey,
    buildId: async () => buildId(await inventory(root)),
    fetchImpl: (...args)=>globalThis.fetch(...args),
    notify: state => { if (!window.isDestroyed()) window.webContents.send('updates:state',state); },
    openRelease: version => shell.openExternal('https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases' +
      (version && /^\d+\.\d+\.\d+$/.test(version) ? '/tag/electron-v'+version : '')),
    async install(payload) {
      if (installing || !app.isPackaged) throw Error('当前无法安装更新');
      installing = true;
      let transaction;
      try {
        await checkIdle();
        window.setEnabled(false);
        transaction = await prepare({...payload,root,current,publicKey});
        await checkIdle();
        const {tx,exe,digest} = transaction;
        const child = spawn(exe,[String(process.pid),digest],{
          cwd:tx, detached:true,stdio:'ignore',windowsHide:true});
        await once(child,'spawn');
        child.unref();
        handedOff = true;
        app.quit();
      } catch (err) {
        installing = false;
        if (!window.isDestroyed()) window.setEnabled(true);
        if (transaction) await fsp.rm(transaction.tx,{recursive:true,force:true}).catch(()=>{});
        throw err;
      }
    }
  });
  window.on('close', event => { if (installing && !handedOff) event.preventDefault(); });
  let acknowledged = false;
  ipcMain.handle('updates:action', async(event,name,arg)=>{
    if (!isMain(event)) throw Error('仅工作台主窗口可管理更新');
    if (name === 'ready' && !acknowledged && /^[0-9a-f]{32}$/.test(nonce)) {
      const tx = path.join(path.dirname(root),prefix+nonce);
      const stat = await fsp.lstat(tx);
      if (!stat.isDirectory() || stat.isSymbolicLink()) throw Error('无效更新目录');
      await fsp.writeFile(path.join(tx,'ready.txt'),nonce,{flag:'wx'});
      acknowledged = true;
    }
    return service.action(name,arg);
  });
  app.once('will-quit',()=>service.dispose());
}
module.exports = {registerUpdates,prepare,installationFiles};
