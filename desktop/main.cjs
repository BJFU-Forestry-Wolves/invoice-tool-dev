const {app,BrowserWindow,ipcMain,dialog,shell,clipboard}=require('electron');
const path=require('node:path');
const fs=require('node:fs');
const {initializeAppearance,windowAppearance}=require('./appearance.cjs');
const {spawn}=require('node:child_process');
const {randomBytes,createHash}=require('node:crypto');
// A separate profile protects settings belonging to the legacy application.
const profile=process.env.INVOICE_BENCHMARK?app.commandLine.getSwitchValue('user-data-dir'):
  process.env.INVOICE_DATA_ROOT?path.join(app.getPath('appData'),'InvoicePlatformSpikeProfiles',createHash('sha256').update(path.resolve(process.env.INVOICE_DATA_ROOT)).digest('hex').slice(0,16)):null;
app.setPath('userData',profile||path.join(app.getPath('appData'),'InvoicePlatformSpike'));
if(!app.requestSingleInstanceLock())app.exit(0);
app.on('second-instance',()=>{const window=BrowserWindow.getAllWindows()[0];if(window){if(window.isMinimized())window.restore();window.focus();}});
let backend,connection,quitting=false;
const exportedResults=new Map();
async function startBackend(){
  const root=path.join(__dirname,'..');
  const python=process.env.INVOICE_PYTHON||(app.isPackaged?path.join(process.resourcesPath,'platform_backend','platform_backend.exe'):path.join(root,'.platform-venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'));
  let gpuRoot=process.env.INVOICE_GPU_RUNTIME_ROOT;
  if(!gpuRoot&&app.isPackaged){
    try{
      gpuRoot=JSON.parse(fs.readFileSync(path.join(process.resourcesPath,'gpu-runtime.local.json'),'utf8')).root;
    }catch(error){if(error.code!=='ENOENT')throw error;}
  }
  const token=randomBytes(32).toString('hex');
  const data=process.env.INVOICE_DATA_ROOT||path.join(app.getPath('userData'),'runtime');
  const args=app.isPackaged?['serve','--port','0']:['-u','-m','platform_app.cli','serve','--port','0'];
  backend=spawn(python,args,{cwd:app.isPackaged?path.dirname(python):root,windowsHide:true,
    env:{...process.env,PYTHONUTF8:'1',INVOICE_MODE:'desktop',INVOICE_DESKTOP_TOKEN:token,INVOICE_DESKTOP_OWNER_PID:String(process.pid),
      ...(gpuRoot?{INVOICE_GPU_RUNTIME_ROOT:path.resolve(gpuRoot)}:{}),
      INVOICE_DATA_ROOT:data,INVOICE_DATABASE_URL:'sqlite:///'+path.join(data,'platform.sqlite3').replaceAll('\\','/')},stdio:['ignore','pipe','pipe']});
  // Uvicorn access logs must be consumed, otherwise a full stderr pipe eventually
  // blocks the API. Domain failures have separate redacted diagnostic files.
  backend.stderr.resume();
  const port=await new Promise((resolve,reject)=>{
    let text='',started=false;const timer=setTimeout(()=>reject(new Error('Backend startup timeout')),30000);
    backend.once('error',e=>{clearTimeout(timer);reject(e);});
    backend.once('exit',()=>{clearTimeout(timer);reject(new Error('Backend exited before startup'));});
    backend.stdout.on('data',chunk=>{if(started)return;text+=chunk.toString();if(text.length>65536){clearTimeout(timer);reject(new Error('Invalid backend startup response'));return;}const end=text.indexOf('\n');if(end>=0){try{const parsed=JSON.parse(text.slice(0,end));if(!Number.isInteger(parsed.port)||parsed.port<1||parsed.port>65535)throw new Error();started=true;text='';clearTimeout(timer);resolve(parsed.port);}catch{clearTimeout(timer);reject(new Error('Invalid backend startup response'));}}});
  });
  const base=`http://127.0.0.1:${port}`;
  for(let i=0;i<100;i++){
    try{const response=await fetch(base+'/api/v1/health');if(response.ok)return {base,token};}catch{}
    await new Promise(r=>setTimeout(r,100));
  }
  throw new Error('Backend did not become ready');
}
app.whenReady().then(async()=>{
 try{
  await initializeAppearance();
  if(!process.env.INVOICE_BENCHMARK)connection=await startBackend();
  ipcMain.handle('connection',()=>connection||null);
  ipcMain.handle('choose-file',async()=>{
    const result=await dialog.showOpenDialog({properties:['openFile'],filters:[{name:'票据原件',extensions:['pdf','png','jpg','jpeg','bmp','tif','tiff']}]});
    return result.canceled?null:result.filePaths[0];
  });
  ipcMain.handle('source-action',async(_,wid,fid,action)=>{
    if(!connection||!['open','reveal','copy'].includes(action))throw new Error('Invalid action');
    const response=await fetch(`${connection.base}/api/v1/workspaces/${encodeURIComponent(wid)}/documents/${encodeURIComponent(fid)}/desktop-path`,{headers:{Authorization:'Bearer '+connection.token}});
    if(!response.ok)throw new Error('Original not available');
    const target=(await response.json()).path;
    if(action==='open'){const error=await shell.openPath(target);if(error)throw new Error(error);}
    if(action==='reveal')shell.showItemInFolder(target);
    if(action==='copy')clipboard.writeText(target);
  });
  ipcMain.handle('choose-input',async()=>{
    const result=await dialog.showOpenDialog({properties:['openDirectory']});
    return result.canceled?null:result.filePaths[0];
  });
  ipcMain.handle('choose-output',async()=>{
    const result=await dialog.showOpenDialog({properties:['openDirectory','createDirectory']});
    return result.canceled?null:result.filePaths[0];
  });
  const reviewWindows=new Map();
  const reviewsWorking=new Set();
  ipcMain.on('review-working',(event,working)=>{
    const sender=event.sender;
    if(typeof working!=='boolean'||![...reviewWindows.values()].some(review=>review.webContents===sender))return;
    if(working)reviewsWorking.add(sender.id);
    else reviewsWorking.delete(sender.id);
  });
  ipcMain.handle('open-review',async(event,wid,fid)=>{
    if(event.sender!==window.webContents||!connection||typeof wid!=='string'||typeof fid!=='string')throw new Error('无法打开核验窗口');
    const key=JSON.stringify([wid,fid]);
    const existing=reviewWindows.get(key);
    if(existing&&!existing.isDestroyed()){
      if(existing.isMinimized())existing.restore();
      existing.focus();
      return;
    }
    const review=new BrowserWindow({parent:window,width:1060,height:760,minWidth:540,minHeight:480,
      ...windowAppearance(),title:'OCR 核验',
      webPreferences:{preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true}});
    reviewWindows.set(key,review);
    const contentsId=review.webContents.id;
    review.on('close',event=>{if(!quitting&&reviewsWorking.has(contentsId))event.preventDefault();});
    review.once('closed',()=>{reviewWindows.delete(key);reviewsWorking.delete(contentsId);});
    review.webContents.setWindowOpenHandler(()=>({action:'deny'}));
    review.webContents.on('will-navigate',event=>event.preventDefault());
    review.webContents.on('will-prevent-unload',event=>{
      const choice=dialog.showMessageBoxSync(review,{type:'warning',message:'字段修改尚未保存',
        detail:'关闭核验窗口会放弃未保存的修改。',buttons:['继续核验','放弃并关闭'],defaultId:0,cancelId:0});
      if(choice===1)event.preventDefault();
    });
    try{
      await review.loadURL(connection.base+'/?'+new URLSearchParams({review:wid,file:fid}));
    }catch(error){
      if(!review.isDestroyed())review.destroy();
      throw error;
    }
  });
  ipcMain.handle('open-preview',async(_,wid,fid)=>{
    const check=await fetch(`${connection.base}/api/v1/workspaces/${encodeURIComponent(wid)}/documents/${encodeURIComponent(fid)}`,{headers:{Authorization:'Bearer '+connection.token}});
    if(!check.ok)throw new Error('无法查看此原件');
    const preview=new BrowserWindow({parent:window,width:1100,height:900,minWidth:500,minHeight:400,...windowAppearance(),title:'票据原件大图',
      webPreferences:{preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true}});
    preview.webContents.setWindowOpenHandler(()=>({action:'deny'}));preview.webContents.on('will-navigate',event=>event.preventDefault());
    await preview.loadURL(connection.base+'/?preview='+encodeURIComponent(wid)+'&file='+encodeURIComponent(fid));
  });
  ipcMain.handle('open-result',async(_,wid,name,output,action='folder')=>{
    if(!['folder','report'].includes(action))throw new Error('Invalid result action');
    const key=JSON.stringify([wid,name,output]);let result=exportedResults.get(key);
    if(!result){
    const response=await fetch(`${connection.base}/api/v1/workspaces/${encodeURIComponent(wid)}/desktop-export`,{
      method:'POST',headers:{Authorization:'Bearer '+connection.token,'Content-Type':'application/json'},body:JSON.stringify({name,path:output})});
    if(!response.ok)throw new Error('结果保存失败，请检查输出目录');
    result=await response.json();exportedResults.set(key,result);
    }
    const error=await shell.openPath(action==='report'&&result.report_path?result.report_path:result.path);if(error)throw new Error(error);return result.path;
  });
  const window=new BrowserWindow({width:1280,height:900,minWidth:820,minHeight:620,
    ...windowAppearance(),show:false,
    webPreferences:{preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true}});
  window.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  window.webContents.on('will-navigate',event=>event.preventDefault());
  window.once('ready-to-show',()=>window.show());
  if(connection)await window.loadURL(connection.base);
  else await window.loadFile(path.join(__dirname,'../dist/web/index.html'));
 }catch(error){dialog.showErrorBox('票据工作台启动失败',error.message);backend?.kill();app.quit();}
});
app.on('before-quit',event=>{
 if(!backend||quitting)return;
 event.preventDefault();quitting=true;
 (async()=>{
  try{await fetch(connection.base+'/api/v1/desktop/shutdown',{method:'POST',headers:{Authorization:'Bearer '+connection.token}});}catch{}
  await Promise.race([new Promise(resolve=>backend.once('exit',resolve)),new Promise(resolve=>setTimeout(resolve,17000))]);
  if(backend.exitCode===null)backend.kill();
  app.quit();
 })();
});
app.on('window-all-closed',()=>app.quit());
