const {app,BrowserWindow,ipcMain,dialog,shell,clipboard}=require('electron');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
if(app.isPackaged) delete process.env.INVOICE_BENCHMARK;
const {initializeAppearance,windowAppearance}=require('./appearance.cjs');
const {launch}=require('./startup.cjs');
const {setupVlm}=require('./vlm.cjs');
const {createGpuManager}=require('./gpu-manager.cjs');
const {createHash}=require('node:crypto');
// A separate profile protects settings belonging to the legacy application.
const profile=process.env.INVOICE_BENCHMARK?app.commandLine.getSwitchValue('user-data-dir'):
  process.env.INVOICE_DATA_ROOT?path.join(app.getPath('appData'),'InvoicePlatformSpikeProfiles',createHash('sha256').update(path.resolve(process.env.INVOICE_DATA_ROOT)).digest('hex').slice(0,16)):null;
app.setPath('userData',profile||path.join(app.getPath('appData'),'InvoicePlatformSpike'));
if(!app.requestSingleInstanceLock())app.exit(0);
app.on('second-instance',()=>{const window=BrowserWindow.getAllWindows()[0];if(window){if(window.isMinimized())window.restore();window.focus();}});
let connection,quitting=false;
const exportedResults=new Map();
app.whenReady().then(async()=>{
 try{
  const readyAt=Date.now();
  const startupUrl = pathToFileURL(path.join(__dirname, 'startup.html')).href;
  const isTrusted = (event, allowStartup = false) => {
    const frame = event.senderFrame;
    if (!frame || frame !== event.sender.mainFrame) return false;
    if (allowStartup && frame.url === startupUrl) return true;
    if (!connection) return false;
    const url = new URL(frame.url);
    return url.origin === connection.base && url.pathname === '/';
  };
  await initializeAppearance(isTrusted);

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
  await setupVlm({
    folder: app.getPath('userData'),
    getConnection: () => connection,
    isMain: event => isTrusted(event) && event.sender === window.webContents,
    reviewScope: event => {
      if (!isTrusted(event) || reviewsWorking.has(event.sender.id)) return null;
      for (const [key, review] of reviewWindows) {
        if (review.isDestroyed() || review.webContents !== event.sender) continue;
        const [wid, fid] = JSON.parse(key);
        const url = new URL(event.senderFrame.url);
        if (url.searchParams.get('review') === wid && url.searchParams.get('file') === fid) return {wid, fid};
      }
      return null;
    },
  });
  if(process.env.INVOICE_BENCHMARK){
    const web=app.isPackaged?path.join(process.resourcesPath,'platform_backend/_internal/dist/web'):path.join(__dirname,'../dist/web');
    await window.loadFile(path.join(web,'index.html'));
    window.show();
  }else{
    const resources=app.isPackaged ? process.resourcesPath : path.join(__dirname,'../build/gpu-local-resources');
    const componentRoot=process.env.INVOICE_DATA_ROOT ? path.join(process.env.INVOICE_DATA_ROOT,'desktop-components') :
      path.join(process.env.LOCALAPPDATA || app.getPath('appData'),'InvoiceAttachmentTool');
    const gpu=createGpuManager({app,root:componentRoot,resources,dialog,shell,window,ipcMain,
      isMain:event=>isTrusted(event) && event.sender===window.webContents});
    app.on('before-quit',gpu.stop);
    await launch({readyAt,app,window,ipcMain,shell,clipboard,runtimeEnv:gpu.env,setConnection:value=>{connection=value;}});
    if(connection){
      const preferences=await fetch(connection.base+'/api/v1/preferences',{
        signal:AbortSignal.timeout(3000),headers:{Authorization:'Bearer '+connection.token},
      }).then(response=>response.json()).catch(()=>({}));
      void gpu.start(preferences.device || 'auto');
    }
  }
 }catch{
   dialog.showErrorBox('票据工作台启动失败','无法打开本地窗口，请检查程序完整性与用户目录权限。');
   app.quit();
 }
});
app.on('before-quit',()=>{quitting=true;});
app.on('window-all-closed',()=>app.quit());
