// Exercise the actual startup controller with synthetic process events and a virtual window.
const assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const {PassThrough}=require('node:stream');
const {pathToFileURL}=require('node:url');
const path=require('node:path');
const fs=require('node:fs');
const os=require('node:os');
const cp=require('node:child_process');
const root=fs.mkdtempSync(path.join(os.tmpdir(),'startup-failures-'));
process.resourcesPath=root;
process.env.INVOICE_DATA_ROOT=path.join(root,'data');
fs.writeFileSync(path.join(root,'startup-logs'),'blocked');
const original=cp.spawn;
let scenario;
cp.spawn=()=>{
  const child=Object.assign(new EventEmitter(),{pid:1,stdout:new PassThrough(),stderr:new PassThrough(),
    exitCode:null,kill(){this.exitCode=1;this.emit('close',1);}});
  setImmediate(()=>{
    if(scenario==='SPAWN')child.emit('error',{code:'EACCES'});
    if(['EXIT','SPAWN'].includes(scenario)){
      child.stderr.write('PermissionError: secret-invoice-value');
      child.kill();
    }else if(scenario==='PROTOCOL')child.stdout.write('secret-invoice-value\n');
    else if(scenario!=='PORT')child.stdout.write('{"port":3210}\n');
  });
  return child;
};
const {launch}=require('../desktop/startup.cjs');
cp.spawn=original;
const timeout=global.setTimeout;
global.setTimeout=(fn,ms,...args)=>timeout(fn,ms===90000||ms===30000?100:ms,...args);
global.fetch=async()=>({ok:scenario!=='HEALTH'});
async function simulate(kind){
  scenario=kind;
  let url,state,action,report;
  const app=Object.assign(new EventEmitter(),{getPath:()=>root,getVersion:()=>'test'});
  const contents={mainFrame:{},getURL:()=>url,send:(_,s)=>{state=s;}};
  const window={webContents:contents,isDestroyed:()=>false,show(){},
    loadFile:async file=>{url=pathToFileURL(file).href;},
    loadURL:async()=>{url='http://127.0.0.1:3210';throw new Error('secret-invoice-value');}};
  await launch({app,window,readyAt:Date.now(),setConnection(){},ipcMain:{handle:(_,fn)=>{action=fn;}},
    clipboard:{writeText:s=>{report=s;}}});
  assert.ok(state.reason.startsWith(kind),state.reason);
  assert.match(state.reason,/日志无法写入/);
  await action({sender:contents,senderFrame:contents.mainFrame},'copy');
  assert.ok(report.includes(kind));
  assert.ok(!report.includes('secret-invoice-value')&&!report.includes(root));
  if(kind==='EXIT')assert.match(report,/EXIT 1 PermissionError/);
}
(async()=>{
  try {
    for(const s of ['SPAWN','EXIT','PROTOCOL','PORT','HEALTH','WEB'])await simulate(s);
    console.log('Simulated faults, memory diagnostics and redaction passed');
  }finally{
    fs.rmSync(root,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
