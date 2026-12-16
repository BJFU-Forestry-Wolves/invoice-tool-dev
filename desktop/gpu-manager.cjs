const fs = require('node:fs/promises');
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');
const {randomUUID} = require('node:crypto');
const path = require('node:path');
const {signedManifest, remoteRelease, downloadReleasePart, digest, official, trustedMirrors, failure} = require('./gpu-download.cjs');

const runFile = promisify(execFile);
const GiB = 1024 ** 3;
const DEVICE_ID = /^GPU-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SLOT = /^slot-[a-f0-9-]{36}$/;
const fixedErrors = new Set(['GPU_SIGNATURE','GPU_MANIFEST','GPU_SOURCE','GPU_OFFLINE_MEDIA','GPU_DOWNLOAD','GPU_RANGE',
  'GPU_DIGEST','GPU_ARCHIVE_SIZE','GPU_DISK','GPU_DRIVER','GPU_MEMORY','GPU_MODELS',
  'GPU_SELFTEST','GPU_DAMAGED','GPU_UNAVAILABLE','GPU_BUSY','GPU_HELPER','GPU_SELECTION']);

async function jsonFile(file) {
  if ((await fs.stat(file)).size > 65536) throw failure('GPU_MANIFEST');
  return JSON.parse(await fs.readFile(file, 'utf8'));
}

async function write(file, data) {
  await fs.mkdir(path.dirname(file), {recursive: true});
  const temp = file + '.' + randomUUID() + '.tmp';
  try {
    await fs.writeFile(temp, JSON.stringify(data), {flag:'wx'});
    await fs.rename(temp, file);
  } finally { await fs.rm(temp, {force:true}).catch(() => {}); }
}

function compatible(hardware, manifest, preferred = '') {
  if (hardware.cuda < (manifest?.cuda ?? 12060)) return null;
  const candidates = hardware.devices.filter(device => DEVICE_ID.test(device.uuid) &&
    device.capability >= (manifest?.minimumCapability ?? 75) &&
    device.capability < 100 && device.memory >= (manifest?.minimumMemory ?? 4 * GiB))
    .sort((a,b) => (b.free ?? b.memory) - (a.free ?? a.memory));
  return candidates.find(device => device.uuid === preferred) ?? candidates[0] ?? null;
}

function createGpuManager({app, root, resources, dialog, shell, window, ipcMain, isMain}) {
  const gpu = path.join(root, 'runtimes', 'gpu');
  const downloads = path.join(root, 'runtimes', 'downloads');
  const hardwareFolder = path.join(root, 'hardware');
  const policy = path.join(hardwareFolder, 'settings.json');
  const activeFile = path.join(gpu, 'active.json');
  const selection = path.join(app.getPath('userData'), 'gpu-session-' + randomUUID() + '.json');
  const workspaceRoot = process.env.INVOICE_DATA_ROOT || path.join(app.getPath('userData'), 'runtime');
  const modelsRoot = process.env.INVOICE_DATA_ROOT ? path.join(workspaceRoot, 'models') : path.join(root, 'models');
  const bundledModels = path.join(resources, 'cpu-models');
  const offline = path.join(resources, 'offline-gpu');
  const settings = {autoInstall:true, fallback:true, preferred:'', paused:false};
  const codeRoot = path.join(__dirname, '..');
  const internal = path.join(resources, 'platform_backend', '_internal');
  const manifestPath = path.join(app.isPackaged ? internal : codeRoot, 'models', 'manifest.json');
  const localSource = process.env.INVOICE_DATA_ROOT && /^http:\/\/127\.0\.0\.1:\d{1,5}\/$/.test(process.env.INVOICE_GPU_TEST_SOURCE ?? '') ?
    process.env.INVOICE_GPU_TEST_SOURCE : '';
  let sources = localSource ? [localSource] : [official];
  let key = '';
  let hardware = {adapters:[],devices:[],driver:'',cuda:0,network:'unknown'};
  let state = {phase:'detecting', active:null, progress:null, error:null, benchmark:null, offlineBundle:false};
  let current, paused = false, stopping = false, preferredMode = 'auto';

  const snapshot = () => ({...state, settings:{...settings}, hardware});
  const update = changes => {
    if (stopping) return;
    state = {...state, ...changes};
    if (!window.isDestroyed()) window.webContents.send('gpu:progress', snapshot());
  };
  function exposedError(error, fallback = 'GPU_HELPER') {
    return fixedErrors.has(error?.code) ? error.code : fallback;
  }
  async function helper(args, signal, timeout = 20000) {
    const exe = app.isPackaged ? path.join(resources, 'platform_backend', 'platform_backend.exe') :
      process.env.INVOICE_PYTHON || path.join(codeRoot, '.platform-venv', 'Scripts', 'python.exe');
    const prefix = app.isPackaged ? [] : ['-m','platform_app.cli'];
    try {
      const {stdout} = await runFile(exe, [...prefix, 'gpu-helper', ...args], {
        cwd: app.isPackaged ? resources : codeRoot, windowsHide:true, timeout, signal, maxBuffer:128*1024,
        env:{...process.env,PYTHONUTF8:'1'},
      });
      return JSON.parse(stdout.trim().split(/\r?\n/).at(-1));
    } catch { throw failure('GPU_HELPER'); }
  }
  function operation(work, fallback) {
    if (current) return Promise.resolve(snapshot());
    if (stopping) return Promise.resolve(snapshot());
    const controller = new AbortController();
    current = controller;
    return Promise.resolve().then(() => work(controller.signal)).catch(error => {
      update({phase:paused ? 'paused' : 'failed', error:paused ? null : exposedError(error,fallback), progress:null});
    }).finally(() => { current = null; }).then(snapshot);
  }
  async function findModels(signal) {
    for (const folder of new Set([modelsRoot, path.join(workspaceRoot,'models'), bundledModels])) {
      if (await fs.stat(folder).catch(() => null) &&
          (await helper(['models', folder, manifestPath],signal).catch(() => null))?.ok) return folder;
    }
    throw failure('GPU_MODELS');
  }
  async function selfTest(folder, device, signal, benchmark = false) {
    const models = await findModels(signal);
    const python = path.join(folder,'python','python.exe');
    const system = process.env.SystemRoot || 'C:\\Windows';
    const env = {...process.env, PATH:[path.dirname(python),path.join(system,'System32'),system].join(';'),
      CUDA_VISIBLE_DEVICES:device.uuid,PYTHONUTF8:'1',DISABLE_MODEL_SOURCE_CHECK:'True'};
    for (const name of Object.keys(env)) if (/^(PYTHONHOME|PYTHONPATH|VIRTUAL_ENV|CUDA_PATH.*)$/i.test(name)) delete env[name];
    const args = ['-B','-u','-m','order_date.gpu_worker','--self-test','--models',models,'--manifest',manifestPath];
    if (benchmark) args.push('--benchmark');
    try {
      const {stdout} = await runFile(python,args,{cwd:folder,env,signal,timeout:240000,windowsHide:true,maxBuffer:512*1024});
      return stdout.split(/\r?\n/).filter(line => line.startsWith('{')).map(line => JSON.parse(line)).find(line => line.self_test === 'passed') ??
        Promise.reject(failure('GPU_SELFTEST'));
    } catch { throw failure('GPU_SELFTEST'); }
  }
  async function checkTree(folder, manifest, full) {
    const index = path.join(folder, 'runtime-files.json');
    if (await digest(index) !== manifest.indexSha256) throw failure('GPU_DAMAGED');
    const contents = JSON.parse(await fs.readFile(index,'utf8'));
    const markers = ['python/python.exe','python/python311.dll','app/order_date/gpu_worker.py'];
    const entries = full ? Object.entries(contents) : markers.map(name => [name, contents[name]]);
    for (const [name, expected] of entries) {
      if (!expected || path.isAbsolute(name) || name.split('/').some(segment => !segment || segment === '..')) throw failure('GPU_DAMAGED');
      const file = path.join(folder,...name.split('/'));
      const stat = await fs.lstat(file);
      if (!stat.isFile() || stat.size !== expected.bytes || (full || markers.includes(name)) && await digest(file) !== expected.sha256) {
        throw failure('GPU_DAMAGED');
      }
    }
  }
  async function activate(slot, envelope, manifest, device, result) {
    const previous = await jsonFile(activeFile).catch(() => null);
    const activation = {slot,envelope,uuid:device.uuid,driver:hardware.driver,cuda:hardware.cuda,
      model:await digest(manifestPath), selfTest:result, previous:previous?.slot === slot ? previous.previous : previous?.slot};
    await write(activeFile,activation);
    await write(path.join(hardwareFolder,'validation.json'),{driver:hardware.driver,uuid:device.uuid,version:manifest.version,passed:true});
    await write(selection,{slot,uuid:device.uuid});
    update({phase:'ready',active:{version:manifest.version,device:device.name,uuid:device.uuid,cuda:'12.6'},progress:null,error:null});
  }
  async function useInstalled(signal, full = false) {
    const active = await jsonFile(activeFile).catch(() => null);
    if (!active || !SLOT.test(active.slot)) {
      await fs.rm(selection,{force:true});
      update({active:null});
      return false;
    }
    const folder = path.join(gpu,active.slot);
    let manifest;
    try {
      manifest = signedManifest(active.envelope,key);
      await checkTree(folder,manifest,full);
    } catch {
      await fs.rm(selection,{force:true});
      await fs.rm(path.join(hardwareFolder,'validation.json'),{force:true});
      update({active:null});
      throw failure('GPU_DAMAGED');
    }
    const device = compatible(hardware,manifest,settings.preferred);
    if (!device) {
      await fs.rm(selection,{force:true});
      update({active:null});
      return false;
    }
    const cached = !full && active.selfTest?.self_test === 'passed' && active.uuid === device.uuid &&
      active.driver === hardware.driver && active.cuda === hardware.cuda && active.model === await digest(manifestPath);
    if (!cached) {
      await fs.rm(selection,{force:true});
      update({phase:'verifying',active:null});
    }
    const result = cached ? active.selfTest : await selfTest(folder,device,signal);
    await activate(active.slot,active.envelope,manifest,device,result);
    return true;
  }
  async function installerArchive() {
    const receipt = await fs.readFile(path.join(offline,'installed-source.txt'),'utf8').catch(() => '');
    const [file, sha] = receipt.trim().split(/\r?\n/);
    if (!sha || !/^[0-9a-f]{64}$/.test(sha) || !path.isAbsolute(file) || path.extname(file).toLowerCase()!=='.zip') return null;
    return (await fs.stat(file).catch(() => null))?.isFile() ? file : null;
  }
  async function bundleSource() {
    const data = await jsonFile(path.join(offline,'gpu-manifest.json')).catch(() => null);
    if (!data || !key) return null;
    const manifest = signedManifest(JSON.stringify(data),key);
    for (const part of manifest.parts) {
      if ((await fs.lstat(path.join(offline,part.name)).catch(() => null))?.size !== part.bytes)
        return installerArchive();
    }
    return offline;
  }
  async function reclaim(signal, manifest = null) {
    if (!state.active || !await installerArchive()) return 0;
    if (!manifest) {
      if (!await useInstalled(signal,true)) return 0;
      manifest = signedManifest(JSON.stringify(await jsonFile(path.join(offline,'gpu-manifest.json'))),key);
    }
    const file = path.join(gpu,'.reclaim-'+randomUUID()+'.json');
    try {
      await write(file,manifest);
      return (await helper(['reclaim-offline',offline,file],signal,180000)).freed;
    } finally { await fs.rm(file,{force:true}).catch(() => {}); }
  }
  async function storageUsage() {
    async function bytes(folder) {
      let total=0;
      for (const entry of await fs.readdir(folder,{withFileTypes:true}).catch(() => [])) {
        const file=path.join(folder,entry.name);
        if (entry.isDirectory()) total+=await bytes(file);
        else if (entry.isFile()) total+=(await fs.lstat(file).catch(() => null))?.size??0;
      }
      return total;
    }
    const [runtime, cache, source, media] = await Promise.all([bytes(gpu),bytes(downloads),bytes(offline),installerArchive()]);
    let reclaimable=0;
    if (state.active&&media) {
      const envelope=await jsonFile(path.join(offline,'gpu-manifest.json'));
      for (const part of signedManifest(JSON.stringify(envelope),key).parts) {
        const info=await fs.lstat(path.join(offline,part.name)).catch(() => null);
        if (info?.isFile()&&info.size===part.bytes) reclaimable+=info.size;
      }
    }
    return {runtime,cache,source,reclaimable};
  }
  async function install(signal, directory = null) {
    let local;
    if (directory) local = path.extname(directory).toLowerCase()==='.zip' ?
      (await helper(['offline-manifest',directory],signal)).envelope :
      JSON.stringify(await jsonFile(path.join(directory,'gpu-manifest.json')));
    const {envelope, manifest, source} = local ?
      {envelope:local, manifest:signedManifest(local,key)} : await remoteRelease(sources,key,signal);
    const device = compatible(hardware,manifest,settings.preferred);
    if (!device) throw failure('GPU_DRIVER');
    if (device.free !== null && device.free < 1.25 * GiB) throw failure('GPU_MEMORY');
    await fs.mkdir(gpu,{recursive:true});
    const cache = path.join(downloads,manifest.sha256);
    await fs.mkdir(cache,{recursive:true});
    const disk = await fs.statfs(root);
    if (disk.bavail * disk.bsize < (directory ? 0 : 1) * manifest.archiveBytes + manifest.installedBytes + GiB) throw failure('GPU_DISK');
    if (!directory) {
      const started = Date.now();
      let accounted = 0, speed = 0, previous = 0, last = started;
      update({phase:'downloading',error:null,progress:{bytes:0,total:manifest.archiveBytes,speed:0,remaining:null}});
      const orderedSources = [source, ...sources.filter(candidate => candidate !== source)];
      for (const part of manifest.parts) {
        await downloadReleasePart(orderedSources,part,path.join(cache,part.name),signal,bytes => {
          const now = Date.now(), total = accounted + bytes;
          if (now - last < 500) return;
          speed = Math.max(0,(total - previous) * 1000 / (now - last));
          previous = total;
          last = now;
          update({progress:{bytes:total,total:manifest.archiveBytes,speed,remaining:speed ? (manifest.archiveBytes-total)/speed : null}});
        });
        accounted += part.bytes;
      }
    }
    signal.throwIfAborted();
    const stage = await fs.mkdtemp(path.join(gpu,'.stage-'));
    const slot = 'slot-' + randomUUID();
    try {
      const recipe = path.join(stage,'manifest.json'), files = path.join(stage,'files');
      update({phase:'installing',progress:null,error:null});
      await write(recipe,manifest);
      await helper(['extract-parts',directory || cache,recipe,files],signal,300000);
      try { await checkTree(files,manifest,true); } catch { throw failure('GPU_DAMAGED'); }
      update({phase:'verifying'});
      const result = await selfTest(files,device,signal);
      signal.throwIfAborted();
      await fs.rename(files,path.join(gpu,slot));
      await activate(slot,envelope,manifest,device,result);
      if (directory === offline) await reclaim(signal,manifest).catch(() => {});
      if (!directory) for (const part of manifest.parts) await fs.rm(path.join(cache,part.name),{force:true}).catch(() => {});
    } finally {
      if (path.dirname(path.resolve(stage)) === path.resolve(gpu)) await fs.rm(stage,{recursive:true,force:true}).catch(() => {});
    }
  }
  async function detect(signal, auto = false) {
    update({phase:'detecting',error:null});
    hardware = await helper(['probe'],signal);
    await write(path.join(hardwareFolder,'device.json'),hardware);
    const device = compatible(hardware,null,settings.preferred);
    if (!device) {
      await fs.rm(selection,{force:true});
      const nvidia = hardware.adapters.some(adapter => adapter.vendor === 4318);
      update({phase:!hardware.cuda && nvidia ? 'driver-missing' : hardware.devices.length ? 'driver-incompatible' : 'cpu',active:null});
      return;
    }
    if (preferredMode === 'cpu' && auto) { update({phase:'cpu'}); return; }
    if (key && await useInstalled(signal)) return;
    if (!key) { update({phase:'component-unavailable'}); return; }
    if (auto && settings.autoInstall && !settings.paused && state.offlineBundle) {
      const bundled = await bundleSource();
      if (bundled) { await install(signal,bundled); return; }
    }
    if (auto && settings.autoInstall && !settings.paused && hardware.network === 'unmetered' &&
        (!process.env.INVOICE_DATA_ROOT || localSource)) {
      await install(signal);
      return;
    }
    update({phase:settings.paused ? 'paused' : hardware.network === 'unmetered' ? 'missing' : 'awaiting-consent'});
  }

  const action = (name, callback) => ipcMain.handle('gpu:' + name,(event,...args) => {
    if (!isMain(event)) throw new Error('GPU_SOURCE');
    return callback(...args);
  });
  action('status', snapshot);
  action('detect', () => operation(signal => detect(signal)));
  action('install', () => operation(async signal => {
    paused=false; settings.paused=false; await write(policy,settings);
    if (!hardware.devices.length) hardware = await helper(['probe'],signal);
    const bundled = state.offlineBundle ? await bundleSource() : null;
    if (state.offlineBundle && !bundled) throw failure('GPU_OFFLINE_MEDIA');
    await install(signal,bundled);
  },'GPU_DOWNLOAD'));
  action('pause', async () => {
    paused=true;
    settings.paused=true;
    if (state.phase === 'downloading') current?.abort();
    await write(policy,settings);
    if (!current) update({phase:'paused'});
    return snapshot();
  });
  action('verify', () => operation(async signal => {
    if (!await useInstalled(signal,true)) throw failure('GPU_UNAVAILABLE');
  },'GPU_SELFTEST'));
  action('import', async () => {
    if (current) return snapshot();
    const result = await dialog.showOpenDialog(window,{properties:['openFile'],filters:[{name:'GPU 清单或原始离线安装包',extensions:['json','zip']}]});
    if (result.canceled) return snapshot();
    const selected = result.filePaths[0];
    return operation(signal => install(signal,path.extname(selected).toLowerCase()==='.zip' ? selected : path.dirname(selected)),'GPU_MANIFEST');
  });
  action('settings', async next => {
    if (typeof next?.autoInstall !== 'boolean' || typeof next?.fallback !== 'boolean' ||
        !(next.preferred === '' || hardware.devices.some(device => device.uuid === next.preferred))) throw new Error('GPU_SELECTION');
    const changed = next.preferred !== settings.preferred;
    Object.assign(settings,{autoInstall:next.autoInstall,fallback:next.fallback,preferred:next.preferred});
    await write(policy,settings);
    if (changed && !current) return operation(signal => detect(signal));
    update({});
    return snapshot();
  });
  action('benchmark', () => operation(async signal => {
    const previous = await jsonFile(activeFile).catch(() => null);
    const device = hardware.devices.find(item => item.uuid === previous?.uuid);
    if (!previous || !SLOT.test(previous.slot) || !device || !state.active) throw failure('GPU_UNAVAILABLE');
    update({phase:'benchmarking',benchmark:null});
    const modelRoot = await findModels(signal);
    const cpu = await helper(['benchmark',modelRoot,manifestPath],signal,240000);
    const gpuResult = await selfTest(path.join(gpu,previous.slot),device,signal,true);
    update({phase:'ready',benchmark:{cpu:cpu.seconds,gpu:gpuResult.seconds}});
  }));
  action('measure-storage', storageUsage);
  action('reclaim-storage', () => operation(signal => reclaim(signal)));
  action('storage', async () => { await fs.mkdir(path.dirname(gpu),{recursive:true}); await shell.openPath(path.dirname(gpu)); });
  action('driver', () => shell.openExternal('https://www.nvidia.com/Download/index.aspx'));

  return {
    env:{INVOICE_MANAGED_GPU_ROOT:gpu,INVOICE_GPU_SELECTION:selection,INVOICE_GPU_POLICY:policy,
      INVOICE_SHARED_MODELS:modelsRoot,INVOICE_BUNDLED_MODELS:bundledModels},
    start:mode => {
      preferredMode = mode;
      return operation(async signal => {
        if (process.platform !== 'win32' || process.arch !== 'x64') { update({phase:'cpu'}); return; }
        const saved = await jsonFile(policy).catch(() => null);
        if (saved) for (const name of ['autoInstall','fallback','paused']) if (typeof saved[name] === 'boolean') settings[name] = saved[name];
        if (DEVICE_ID.test(saved?.preferred ?? '')) settings.preferred = saved.preferred;
        key = await fs.readFile(path.join(resources,'gpu-channel','public.pem'),'utf8').catch(() => '');
        if (app.isPackaged && !localSource) {
          const configured = await jsonFile(path.join(__dirname,'gpu-mirrors.json')).catch(error => {
            if (error.code === 'ENOENT') return [];
            throw error;
          });
          sources = [official, ...trustedMirrors(configured)];
        }
        update({offlineBundle:(await fs.stat(path.join(offline,'gpu-manifest.json')).catch(() => null))?.isFile() ?? false});
        await detect(signal,true);
      });
    },
    stop:() => { stopping=true; current?.abort(); void fs.rm(selection,{force:true}).catch(() => {}); },
  };
}

module.exports = {createGpuManager,compatible};
