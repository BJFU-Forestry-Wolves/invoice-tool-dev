// Actual packaged worker, synthetic invoice, isolated profile and local weights.
import {_electron as electron} from 'playwright';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
const gpu=process.env.INVOICE_EXPECT_GPU==='1';
const root=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-progress-'));
const models=process.env.INVOICE_TEST_MODELS ||
  path.join(JSON.parse(await fs.readFile('validation-local/first-launch.json','utf8')).root,'models');
const manifest=JSON.parse(await fs.readFile('models/manifest.json','utf8'));
for(const model of manifest.models){
  const entries=await fs.readdir(path.join(models,model.name),{withFileTypes:true});
  const files=entries.filter(e=>e.isFile());
  const sizes=await Promise.all(files.map(async e=>(await fs.stat(path.join(models,model.name,e.name))).size));
  assert.equal(sizes.reduce((sum,n)=>sum+n,0),model.bytes,'Incomplete model fixture. Set INVOICE_TEST_MODELS to verified weights.');
}
await fs.cp(models,path.join(root,'models'),{recursive:true});
const fixture=JSON.parse(await fs.readFile('validation-local/ocr-smoke.json','utf8'));
assert.equal(fixture.synthetic,true);
const env={...process.env,INVOICE_DATA_ROOT:root};delete env.ELECTRON_RUN_AS_NODE;delete env.INVOICE_BENCHMARK;delete env.INVOICE_MODELS_DIR;
const app=await electron.launch({executablePath:process.env.INVOICE_PACKAGED_EXE,args:process.env.INVOICE_PACKAGED_EXE?[]:['.'],env});
let closed=false;
try{
 const page=await app.firstWindow();
 await page.getByRole('button',{name:'＋ 新建工作区',exact:true}).click();
 await page.getByLabel('工作区名称',{exact:true}).fill('Synthetic progress acceptance');
 await page.getByRole('button',{name:'创建工作区',exact:true}).click();
 await page.waitForFunction(()=>Boolean(document.querySelector('select[aria-label="当前工作区"]')?.value));
 const [upload]=await Promise.all([
  page.waitForResponse(response=>response.url().endsWith('/files')&&response.request().method()==='POST'),
  page.locator('input[type=file][multiple]').first().setInputFiles(path.join(fixture.root,'input','synthetic-invoice.png')),
 ]);
 assert.ok(upload.ok(),`Synthetic upload failed: ${upload.status()}`);
 await page.getByRole('button',{name:'扫描识别',exact:true}).waitFor();
 const config=await page.evaluate(()=>window.desktop.connection());
 const call=async url=>{const r=await fetch(config.base+url,{headers:{Authorization:'Bearer '+config.token}});assert.ok(r.ok);return r.json();};
 const wid=(await call('/api/v1/workspaces'))[0].id;
 if(gpu){
  const models=await call('/api/v1/models');
  assert.equal(models.ready,true,'Missing verified model fixture');
  assert.equal(models.devices.find(d=>d.id==='gpu:0')?.available,true);
  await page.getByLabel('识别设备',{exact:true}).selectOption('gpu:0');
 }
 await page.getByRole('button',{name:'扫描识别',exact:true}).click();
 const deadline=Date.now()+90000;let jid;const samples=[];
 while(Date.now()<deadline){
  const workspace=await call('/api/v1/workspaces/'+wid);jid=jid||workspace.busy;
  if(jid){const job=await call('/api/v1/tasks/'+jid);samples.push(job);if(!['queued','running'].includes(job.status)){assert.equal(job.status,'completed',JSON.stringify(job.error));break;}}
  await new Promise(r=>setTimeout(r,150));
 }
 assert.equal(samples.at(-1)?.status,'completed');
 const inference=samples.filter(j=>j.progress.stage==='ocr_inference');
 if(gpu){
  const progress=samples.at(-1).progress;
  assert.equal(progress.actual_device,'gpu:0');
  assert.match(progress.gpu_name,/^NVIDIA /);
  assert.equal(progress.new_ocr,1);
  assert.equal(progress.ocr_failures,0);
  assert.equal(progress.gpu_fallback,undefined);
 }else{
  assert.ok(inference.length>1,'Inference must be announced before page completion');
  assert.ok(inference.some(j=>j.progress.actual_device==='cpu'));
  assert.ok(inference.some(j=>j.progress.files_total===1));
  assert.ok(new Set(inference.map(j=>j.progress.heartbeat_at)).size>1,'Heartbeat must advance during native inference');
 }
 await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('scan · completed'));
 const logs=await page.getByLabel('处理日志').textContent();
 if(gpu){
  assert.match(logs,/NVIDIA /);
  await page.getByRole('button',{name:'扫描识别',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('缓存 1 / 新识别 0'));
 }else{
  assert.ok(logs.includes('正在进行 OCR 推理'));
  assert.ok(logs.includes('1/1'));
 }
 // Closing an active worker must record a recoverable interruption and release
 // the workspace, rather than describing a normal close as a native crash.
 await page.getByRole('checkbox',{name:'强制重新 OCR',exact:true}).check();
 await page.getByRole('button',{name:'扫描识别',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('scan · running'));
 const interruptedJob=(await call('/api/v1/workspaces/'+wid)).busy;
 await app.close();closed=true;
 const closeResult=JSON.parse(execFileSync(path.resolve('.platform-venv/Scripts/python.exe'),['-c',`
import sys,sqlite3,json
from pathlib import Path
with sqlite3.connect((Path(sys.argv[1])/'platform.sqlite3').as_uri()+'?mode=ro',uri=True) as c:
 r=c.execute('select status,error from platform_jobs where id=?',(sys.argv[2],)).fetchone()
 busy=c.execute('select busy from platform_workspaces').fetchone()[0]
 print(json.dumps({'closeStatus':r[0],'closeCode':json.loads(r[1])['code'] if r[1] else None,'workspaceUnlocked':busy is None}))
`,root,interruptedJob],{encoding:'utf8'}));
 assert.equal(closeResult.closeStatus,'interrupted');assert.equal(closeResult.closeCode,'TASK_CLOSED');assert.equal(closeResult.workspaceUnlocked,true);
 const result={synthetic:true,root,interruptedJob,packaged:Boolean(process.env.INVOICE_PACKAGED_EXE),inferenceSamples:inference.length,heartbeats:new Set(inference.map(j=>j.progress.heartbeat_at)).size,completed:true,closeDuringForcedRescan:true,gpuDevice:gpu?samples.at(-1).progress.gpu_name:undefined,...closeResult};
 if(process.env.INVOICE_PACKAGED_EXE)await fs.writeFile(gpu?'validation-local/ocr-progress-gpu.json':'validation-local/ocr-progress.json',JSON.stringify(result,null,2));
 console.log(JSON.stringify({...result,root:undefined}));
}finally{if(!closed)await app.close();}
