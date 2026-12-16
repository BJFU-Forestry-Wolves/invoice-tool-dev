const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {randomBytes} = require('node:crypto');
const {pathToFileURL} = require('node:url');
const {setTimeout: delay} = require('node:timers/promises');

const hints = {
  FILE:'程序文件缺失或为空，请完整解压 ZIP 或重新下载。',
  PATH:'目录路径过长，请解压到较短的本地目录，检查数据目录长度。',
  ACCESS:'程序文件无法读取，请检查目录权限。',
  DATA:'数据目录或数据库无法写入，请检查目录权限、剩余空间及占用情况。',
  SPAWN:'无法创建后端进程，请检查系统架构、文件权限及安全软件记录。',
  EXIT:'后端提前退出，请检查程序完整性、运行库和安全软件记录。',
  PORT:'后端在 90 秒内未报告端口，请检查磁盘负载后重试。',
  PROTOCOL:'后端启动响应异常，请重新解压同一版本的完整程序。',
  HEALTH:'本地服务在 30 秒内未就绪，请检查本机回环通信及代理设置。',
  WEB:'工作台页面加载失败，请重新加载或检查网页资源。',
  STOP:'旧进程未能退出，请关闭应用后重试。'
};
const failure = (kind, detail='') => Object.assign(new Error(kind), {kind, detail});
const systemCode = e => /^(?:E[A-Z0-9_]{1,24}|UNKNOWN)$/.test(e?.code) ? e.code : '';
function summary(text) {
  // Only emit fixed labels. Tracebacks can contain documents, paths and credentials.
  return ['PermissionError','FileNotFoundError','ModuleNotFoundError','ImportError',
    'OperationalError','WinError','DLL load failed','MemoryError','ValueError','OSError']
    .find(label=>text.includes(label)) || 'unknown';
}
function append(folder, line) {
  fs.mkdirSync(folder,{recursive:true});
  const name = i => path.join(folder,i ? 'startup.'+i+'.log' : 'startup.log');
  if (fs.existsSync(name(0)) && fs.statSync(name(0)).size + Buffer.byteLength(line) > 2*1024*1024) {
    fs.rmSync(name(4),{force:true});
    for(let i=3;i>=0;i--) if(fs.existsSync(name(i))) fs.renameSync(name(i),name(i+1));
  }
  fs.appendFileSync(name(0),line);
}
function prepare(app, data, log) {
  const root = path.join(__dirname,'..');
  const dir = path.join(process.resourcesPath,'platform_backend');
  const internal = path.join(dir,'_internal');
  const exe = app.isPackaged ? path.join(dir,'platform_backend.exe') :
    process.env.INVOICE_PYTHON || path.join(root,'.platform-venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  if(app.isPackaged) {
    const web = path.join(internal,'dist/web');
    try {
      const index = path.join(web,'index.html');
      const html = fs.readFileSync(index,'utf8');
      const assets = [...html.matchAll(/(?:src|href)="\.\/(assets\/[^"]+)"/g)].map(m=>path.join(web,m[1]));
      if(!assets.some(f=>f.endsWith('.js'))) throw failure('WEB');
      for(const file of [exe,index,...assets,...['python311.dll','vcruntime140.dll','base_library.zip'].map(n=>path.join(internal,n))]){
        const stat = fs.statSync(file);
        if(!stat.isFile() || !stat.size) throw failure('FILE');
        fs.accessSync(file,fs.constants.R_OK);
      }
    } catch(e) {
      if(e.kind) throw e;
      const long = e.code==='ENAMETOOLONG' || (e.code==='ENOENT' && dir.length+100>=260);
      throw failure(long?'PATH':e.code==='EACCES'||e.code==='EPERM'?'ACCESS':'FILE',systemCode(e));
    }
  }
  const db = path.join(data,'platform.sqlite3');
  try {
    fs.mkdirSync(data,{recursive:true});
    const probe = fs.mkdtempSync(path.join(data,'.startup-'));
    fs.rmdirSync(probe);
    if(fs.existsSync(db)) fs.closeSync(fs.openSync(db,'r+'));
  } catch(e) { throw failure(e.code==='ENAMETOOLONG'?'PATH':'DATA',systemCode(e)); }
  const token = randomBytes(32).toString('hex');
  const env = {...process.env};
  if(app.isPackaged) {
    for(const k of Object.keys(env)) {
      if(/^(PYTHON.*|VIRTUAL_ENV|INVOICE_(PYTHON|BENCHMARK|MODELS_DIR|GPU_RUNTIME_ROOT))$/i.test(k)) delete env[k];
    }
    try {
      const file = path.join(process.resourcesPath,'gpu-runtime.local.json');
      const gpu = process.env.INVOICE_GPU_RUNTIME_ROOT || (fs.existsSync(file) && JSON.parse(fs.readFileSync(file,'utf8')).root);
      if(gpu) {
        for(const f of ['.ocr-gpu-venv/Scripts/python.exe','order_date/gpu_worker.py']) fs.accessSync(path.join(gpu,f));
        env.INVOICE_GPU_RUNTIME_ROOT = path.resolve(gpu);
      }
    } catch { log('GPU_CONFIG_IGNORED'); }
  }
  Object.assign(env,{PYTHONUTF8:'1',INVOICE_MODE:'desktop',INVOICE_DESKTOP_TOKEN:token,
    INVOICE_DESKTOP_OWNER_PID:String(process.pid),INVOICE_DATA_ROOT:data,
    INVOICE_DATABASE_URL:'sqlite:///'+db.replaceAll('\\','/')});
  return {token,exe,env,cwd:app.isPackaged?dir:root};
}
function readPort(stdout) {
  let buffer='';
  return new Promise((resolve,reject)=>{
    function read(chunk) {
      buffer+=chunk.toString();
      if(buffer.length<=65536 && !buffer.includes('\n')) return;
      stdout.off('data',read);
      try {
        const port=JSON.parse(buffer.split('\n',1)[0]).port;
        if(buffer.length<=65536 && Number.isInteger(port) && port>0 && port<=65535) return resolve(port);
      } catch {}
      reject(failure('PROTOCOL'));
    }
    stdout.on('data',read);
  });
}
async function limit(work,ms,kind) {
  let timer;
  try {
    return await Promise.race([work,new Promise((_,reject)=>{timer=setTimeout(()=>reject(failure(kind)),ms);})]);
  } finally { clearTimeout(timer); }
}
async function healthy(base,signal) {
  while(!signal.aborted) {
    try {
      const r=await fetch(base+'/api/v1/health',{signal:AbortSignal.any([signal,AbortSignal.timeout(1500)])});
      await r.body?.cancel();
      if(r.ok) return;
    } catch {}
    await delay(150);
  }
  throw failure('HEALTH');
}

function launch({app,window,ipcMain,shell,clipboard,setConnection,readyAt,runtimeEnv={}}) {
  const data=path.resolve(process.env.INVOICE_DATA_ROOT||path.join(app.getPath('userData'),'runtime'));
  const folder=path.join(app.getPath('userData'),'startup-logs');
  const page=path.join(__dirname,'startup.html');
  const local=()=>!window.isDestroyed() && window.webContents.getURL()===pathToFileURL(page).href;
  let started=readyAt, child, closed, controller, connection, failed=false, closing=false, saved=true;
  const history=[];
  function log(label) {
    const line=[new Date().toISOString(),app.getVersion(),process.arch,Date.now()-started+'ms',label].join(' ')+'\n';
    history.push(line);
    if(history.length>60) history.shift();
    try { append(folder,line); } catch { saved=false; }
  }
  function show(stage,reason='') {
    if(local()) window.webContents.send('startup:state',{stage,reason,started});
  }
  async function stop(graceful) {
    controller?.abort();
    const old=child;
    if(!old) return;
    if(graceful && connection && old.exitCode===null) {
      try {
        await fetch(connection.base+'/api/v1/desktop/shutdown',{method:'POST',signal:AbortSignal.timeout(2000),
          headers:{Authorization:'Bearer '+connection.token}});
        await limit(closed,17000,'STOP');
      } catch {}
    }
    if(old.pid && old.exitCode===null && !old.signalCode) old.kill();
    await limit(closed,5000,'STOP');
    old.stdout.removeAllListeners('data');
    old.stderr.removeAllListeners('data');
    child=null;
    connection=null;
    setConnection(null);
  }
  async function run() {
    failed=false;
    started=Date.now();
    let stage='STOP';
    try {
      show('正在清理旧进程');
      await stop(false);
      if(closing) return;
      controller=new AbortController();
      stage='DATA';
      show('正在检查程序文件和数据目录');
      log('CHECK');
      const {exe,token,env,cwd}=prepare(app,data,log);
      Object.assign(env,runtimeEnv);
      stage='SPAWN';
      show('正在启动本地服务');
      log('SPAWN');
      const args=app.isPackaged?[]:['-u','-m','platform_app.cli'];
      child=spawn(exe,[...args,'serve','--port','0'],{cwd,env,windowsHide:true,stdio:['ignore','pipe','pipe']});
      let stderr='', code='';
      child.stderr.on('data',b=>{stderr=(stderr+b.toString()).slice(-4096);});
      child.on('error',e=>{code=systemCode(e);});
      closed=new Promise(resolve=>child.once('close',resolve));
      const died=closed.then(exit=>{
        throw code ? failure('SPAWN',code) : failure('EXIT',String(exit)+' '+summary(stderr));
      });
      const wait=(work,ms,kind)=>limit(Promise.race([work,died]),ms,kind);
      const port=await wait(readPort(child.stdout),90000,'PORT');
      stage='HEALTH';
      log('HEALTH');
      show('正在检查本地连接');
      const base='http://127.0.0.1:'+port;
      await wait(healthy(base,controller.signal),30000,'HEALTH');
      if(closing) return;
      stage='WEB';
      connection={base,token};
      setConnection(connection);
      log('WEB');
      show('正在加载工作台');
      await wait(window.loadURL(base),30000,'WEB');
      await wait(window.webContents.executeJavaScript(
        "new Promise(resolve=>{function check(){if(document.querySelector('#root > *')) resolve(true);else setTimeout(check,100)}check()})"
      ),15000,'WEB');
      log('READY');
    } catch(e) {
      if(closing) return;
      let kind=e.kind||stage;
      const detail=e.detail||systemCode(e);
      try { await stop(false); } catch { kind='STOP'; }
      if(closing) return;
      log([kind,detail].filter(Boolean).join(' '));
      if(!local()) {
        try { await window.loadFile(page); }
        catch { if(!closing) app.quit(); return; }
      }
      failed=true;
      show('工作台启动失败',kind+' '+detail+' · '+hints[kind]+(saved?'':' 日志无法写入，可复制诊断信息。'));
    }
  }
  ipcMain.handle('startup:action',async(event,action)=>{
    if(!local()||event.sender!==window.webContents||event.senderFrame!==window.webContents.mainFrame||!failed||closing) return '';
    if(action==='retry') { await run(); return ''; }
    if(action==='quit') app.quit();
    if(action==='copy') { clipboard.writeText(history.join('')); return '已复制脱敏启动记录'; }
    if(action==='logs') return (!saved || await shell.openPath(folder))?'无法打开日志目录，请复制诊断信息。':'';
    return '';
  });
  app.on('before-quit',event=>{
    if(closing) return;
    closing=true;
    event.preventDefault();
    stop(true).catch(()=>log('STOP')).finally(()=>app.quit());
  });
  return window.loadFile(page).then(()=>{window.show();log('VISIBLE');return run();});
}
module.exports={launch,append,summary,readPort,limit};
