const {contextBridge,ipcRenderer}=require('electron');
function watchAppearance(callback) {
  const listener = (_, state) => callback(state);
  ipcRenderer.on('appearance:changed', listener);
  return () => ipcRenderer.removeListener('appearance:changed', listener);
}
function watchVlm(callback) {
  const listener = (_, status) => callback(status);
  ipcRenderer.on('vlm:changed', listener);
  return () => ipcRenderer.removeListener('vlm:changed', listener);
}
function watchUpdates(callback) {
  const listener = (_, state) => callback(state);
  ipcRenderer.on('updates:state', listener);
  return () => ipcRenderer.removeListener('updates:state', listener);
}
const vlm = {
  settings: () => ipcRenderer.invoke('vlm:settings'),
  save: value => ipcRenderer.invoke('vlm:save', value),
  clear: () => ipcRenderer.invoke('vlm:clear'),
  test: () => ipcRenderer.invoke('vlm:test'),
  status: () => ipcRenderer.invoke('vlm:status'),
  review: scope => ipcRenderer.invoke('vlm:review', scope),
  cancel: id => ipcRenderer.invoke('vlm:cancel', id),
  onChange: watchVlm,
};
const invokeUpdate = (action, arg) => ipcRenderer.invoke('updates:action', action, arg);
const updates = {
  getState: () => invokeUpdate('getState'),
  check: () => invokeUpdate('check'),
  setPolicy: policy => invokeUpdate('setPolicy', policy),
  skipVersion: version => invokeUpdate('skipVersion', version),
  clearSkippedVersion: () => invokeUpdate('clearSkippedVersion'),
  download: () => invokeUpdate('download'),
  cancel: () => invokeUpdate('cancel'),
  install: () => invokeUpdate('install'),
  dismiss: () => invokeUpdate('dismiss'),
  openRelease: () => invokeUpdate('openRelease'),
  ready: () => invokeUpdate('ready'),
  onChange: watchUpdates,
};
contextBridge.exposeInMainWorld('desktop',{vlm,updates,chooseInput:()=>ipcRenderer.invoke('choose-input'),openPreview:(wid,fid)=>ipcRenderer.invoke('open-preview',wid,fid),openReview:(wid,fid)=>ipcRenderer.invoke('open-review',wid,fid),setReviewWorking:working=>ipcRenderer.send('review-working',working),chooseOutput:()=>ipcRenderer.invoke('choose-output'),openResult:(wid,name,output,action)=>ipcRenderer.invoke('open-result',wid,name,output,action),chooseFile:()=>ipcRenderer.invoke('choose-file'),connection:()=>ipcRenderer.invoke('connection'),onThemeChange:watchAppearance,getTheme:()=>ipcRenderer.invoke('appearance:get'),setTheme:choice=>ipcRenderer.invoke('appearance:set',choice),
listThemes:()=>ipcRenderer.invoke('appearance:list'),validateTheme:theme=>ipcRenderer.invoke('appearance:validate',theme),
previewTheme:(theme,choice)=>ipcRenderer.invoke('appearance:preview',theme,choice),cancelThemePreview:()=>ipcRenderer.invoke('appearance:cancel-preview'),
saveTheme:(theme,id)=>ipcRenderer.invoke('appearance:save',theme,id),applyTheme:(id,choice)=>ipcRenderer.invoke('appearance:apply',id,choice),
deleteTheme:id=>ipcRenderer.invoke('appearance:delete',id),importTheme:source=>ipcRenderer.invoke('appearance:import',source),
exportTheme:theme=>ipcRenderer.invoke('appearance:export',theme),sourceAction:(wid,fid,action)=>ipcRenderer.invoke('source-action',wid,fid,action)});

if (location.protocol === 'file:' && location.pathname.endsWith('/startup.html')) {
  contextBridge.exposeInMainWorld('startup', {
    watch: callback => ipcRenderer.on('startup:state', (_, state) => callback(state)),
    action: action => ipcRenderer.invoke('startup:action', action),
  });
}
