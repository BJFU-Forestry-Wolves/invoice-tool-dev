// Run only against a disposable copy. All data and failure injections stay outside the checkout.
import {_electron} from 'playwright';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import startup from '../desktop/startup.cjs';
const root=await fs.mkdtemp(path.join(os.tmpdir(),'票据 025 '));
const src=process.env.INVOICE_PACKAGED_EXE;
const dir=path.join(root,'程序 文件');
const exe=path.join(dir,path.basename(src));
const backend=path.join(dir,'resources/platform_backend/platform_backend.exe');
const data=path.join(root,'数据 测试');
const env={...process.env,INVOICE_DATA_ROOT:data};
for(const k of Object.keys(env)) if(/^(PYTHON|VIRTUAL_ENV|ELECTRON_|INVOICE_(?!DATA_ROOT))/.test(k)) delete env[k];
env.Path=env.PATH=process.env.SystemRoot+'\\System32;'+process.env.SystemRoot;
let app,w;
async function open(file=exe,extra={}) {
  const start=Date.now();
  app=await _electron.launch({executablePath:file,args:[],env:{...env,...extra},cwd:root});
  w=await app.firstWindow();
  if(file===exe) {
    await w.locator('#stage').waitFor();
    console.log('launch to startup page ms',Date.now()-start);
  }
  return start;
}
async function ready() {
  await w.locator('#root > *').first().waitFor({timeout:75000});
  await w.waitForFunction(()=>document.querySelector('select[aria-label="当前工作区"]')!==null);
  const {base,token}=await w.evaluate(()=>window.desktop.connection());
  return async (route,body)=>{
    const r=await fetch(base+'/api/v1/'+route,{method:body?'POST':'GET',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify(body)});
    assert.ok(r.ok,String(r.status));return r.json();
  };
}
async function close(){await app.close();app=null;}
try {
  for(let i=0;i<7;i++) startup.append(root,'x'.repeat(1500000));
  assert.equal((await fs.readdir(root)).filter(f=>f.endsWith('.log')).length,5);
  assert.equal(startup.summary('private token PermissionError C:/private'),'PermissionError');
  await assert.rejects(startup.limit(new Promise(()=>{}),5,'PORT'),{kind:'PORT'});
  await fs.cp(path.dirname(src),dir,{recursive:true});
  let id,job;
  if(process.env.INVOICE_PREVIOUS_EXE){
    await open(process.env.INVOICE_PREVIOUS_EXE);
    const old=await ready();
    id=(await old('workspaces',{name:'Synthetic upgrade'})).id;
    job=(await old('workspaces/'+id+'/tasks',{revision:0,operation:'settings',args:{association_mode:'strict'},request_key:'upgrade'})).id;
    for(let n=0;n<100;n++){
      if((await old('tasks/'+job)).status==='completed')break;
      await new Promise(r=>setTimeout(r,200));
    }
    assert.equal((await old('tasks/'+job)).status,'completed');
    await close();
  }
  const start=await open();
  const call=await ready();
  console.log('workbench ms',Date.now()-start);
  if(id){
    const current=await call('workspaces/'+id);
    assert.equal(current.name,'Synthetic upgrade');
    assert.equal(current.association_settings.mode,'strict');
    assert.equal((await call('tasks/'+job)).status,'completed');
    console.log('upgrade passed');
  }
  await promisify(execFile)(exe,[],{env,cwd:root,windowsHide:true,timeout:12000});
  assert.equal(app.windows().length,1);
  await close();
  await fs.writeFile(path.join(root,'blocked'),'file');
  await open(exe,{INVOICE_DATA_ROOT:path.join(root,'blocked')});
  await w.locator('#reason').filter({hasText:'DATA'}).waitFor();
  await close();
  await fs.rename(backend,backend+'.off');
  await open(exe,{INVOICE_PYTHON:'missing',INVOICE_BENCHMARK:'1',INVOICE_GPU_RUNTIME_ROOT:path.join(root,'missing')});
  await w.locator('#reason').filter({hasText:'FILE'}).waitFor();
  await fs.writeFile(backend,'');
  await w.locator('#retry').click();
  await w.locator('#reason').filter({hasText:'FILE'}).waitFor();
  await fs.rm(backend);
  await fs.rename(backend+'.off',backend);
  if(process.env.INVOICE_SLOW_TEST==='1'){
    // Delay delivery of the first response from the real backend for this process only.
    await app.evaluate(()=>{
      const proto=process.getBuiltinModule('child_process').ChildProcess.prototype;
      const previous=proto.spawn;
      proto.spawn=function(options){
        const result=previous.call(this,options);
        if(options.file.endsWith('platform_backend.exe')){
          proto.spawn=previous;
          const emit=this.stdout.emit.bind(this.stdout);
          this.stdout.emit=function(event,...args){
            if(event!=='data')return emit(event,...args);
            setTimeout(()=>emit(event,...args),45000);
            return true;
          };
        }
        return result;
      };
    });
  }
  const retry=Date.now();
  await w.locator('#retry').click();
  await ready();
  console.log('retry ms',Date.now()-retry);
  if(process.env.INVOICE_SLOW_TEST==='1')assert.ok(Date.now()-retry>=45000);
  await close();
  await open();
  await w.locator('#stage').filter({hasText:'正在启动本地服务'}).waitFor();
  await close();
  await fs.rename(backend,backend+'.closed');
  console.log('startup checks passed');
} finally {
  if(app)await close();
  await fs.rm(root,{recursive:true,force:true,maxRetries:10,retryDelay:250});
}
