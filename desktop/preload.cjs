const {contextBridge,ipcRenderer}=require('electron');
function watchAppearance(callback) {
  const listener = (_, state) => callback(state);
  ipcRenderer.on('appearance:changed', listener);
  return () => ipcRenderer.removeListener('appearance:changed', listener);
}
contextBridge.exposeInMainWorld('desktop',{chooseInput:()=>ipcRenderer.invoke('choose-input'),openPreview:(wid,fid)=>ipcRenderer.invoke('open-preview',wid,fid),openReview:(wid,fid)=>ipcRenderer.invoke('open-review',wid,fid),setReviewWorking:working=>ipcRenderer.send('review-working',working),chooseOutput:()=>ipcRenderer.invoke('choose-output'),openResult:(wid,name,output,action)=>ipcRenderer.invoke('open-result',wid,name,output,action),chooseFile:()=>ipcRenderer.invoke('choose-file'),connection:()=>ipcRenderer.invoke('connection'),onThemeChange:watchAppearance,getTheme:()=>ipcRenderer.invoke('appearance:get'),setTheme:choice=>ipcRenderer.invoke('appearance:set',choice),sourceAction:(wid,fid,action)=>ipcRenderer.invoke('source-action',wid,fid,action)});

if (location.protocol === 'file:' && location.pathname.endsWith('/startup.html')) {
  contextBridge.exposeInMainWorld('startup', {
    watch: callback => ipcRenderer.on('startup:state', (_, state) => callback(state)),
    action: action => ipcRenderer.invoke('startup:action', action),
  });
}
