// Actual packaged worker, synthetic invoice, isolated profile and local weights.
import {_electron as electron} from 'playwright';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {createReadStream} from 'node:fs';
import http from 'node:http';
import {Transform} from 'node:stream';
const gpu=process.env.INVOICE_EXPECT_GPU==='1';
const root=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-progress-'));
const models=process.env.INVOICE_TEST_MODELS ||
  path.join(JSON.parse(await fs.readFile('validation-local/first-launch.json','utf8')).root,'models');
const manifest=JSON.parse(await fs.readFile('models/manifest.json','utf8'));
for(const model of manifest.models){
  for (const [filename, expected] of [['inference.json',model.inference_json_sha256],['inference.pdiparams',model.parameters_sha256]]) {
    const data=await fs.readFile(path.join(models,model.name,filename));
    assert.equal(createHash('sha256').update(data).digest('hex'),expected,'Invalid model fixture');
  }
}
if(process.env.INVOICE_TEST_EMBEDDED_MODELS!=='1')await fs.cp(models,path.join(root,'models'),{recursive:true});
const fixture=path.join(root,'synthetic-invoice.png');
execFileSync(path.resolve('.platform-venv/Scripts/python.exe'),['-c',`
import os,sys
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
fonts=Path(os.environ['WINDIR'])/'Fonts'
font=ImageFont.truetype(str(next(p for p in (fonts/'msyh.ttc',fonts/'simhei.ttf',fonts/'simsun.ttc') if p.exists())),58)
image=Image.new('RGB',(1300,720),'white')
draw=ImageDraw.Draw(image)
for index,line in enumerate(('电子发票（合成测试）','发票号码 12345678901234567890','开票日期 2026年12月16日','商品名称 办公用品','价税合计（小写） ¥113.00')):
 draw.text((55,55+110*index),line,font=font,fill='black')
image.save(sys.argv[1])
`,fixture]);
const env={...process.env,INVOICE_DATA_ROOT:root};delete env.ELECTRON_RUN_AS_NODE;delete env.INVOICE_BENCHMARK;delete env.INVOICE_MODELS_DIR;
delete env.INVOICE_GPU_RUNTIME_ROOT;
if(process.env.INVOICE_GPU_RUNTIME_ROOT&&!process.env.INVOICE_TEST_MANAGED_GPU)env.INVOICE_GPU_RUNTIME_ROOT=process.env.INVOICE_GPU_RUNTIME_ROOT;
const parameters=process.env.INVOICE_TEST_COMPONENT_DIR;
let server,resumed=false,slowed=false;
if(parameters){
 server=http.createServer(async(req,res)=>{
  const name=req.url.slice(1);
  if(!/^(?:gpu-manifest\.json|gpu-[a-z0-9-]+\.part[0-9]{3})$/.test(name)){res.writeHead(404).end();return;}
  const file=path.join(parameters,name);
  const {size}=await fs.stat(file);
  const range=/^bytes=(\d+)-$/.exec(req.headers.range||'');
  const start=range?Number(range[1]):0;
  if(start>0)resumed=true;
  if(start>=size){res.writeHead(416).end();return;}
  if(range)res.setHeader('Content-Range',`bytes ${start}-${size-1}/${size}`);
  res.writeHead(range?206:200,{'Content-Length':size-start});
  const stream=createReadStream(file,{start,highWaterMark:512*1024});
  if(name.endsWith('.part000')&&!slowed){
   slowed=true;
   const slow=new Transform({transform(chunk,_,done){setTimeout(()=>done(null,chunk),40);}});
   res.once('close',()=>{stream.destroy();slow.destroy();});
   stream.pipe(slow).pipe(res);
  }else{
   res.once('close',()=>stream.destroy());stream.pipe(res);
  }
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 env.INVOICE_GPU_TEST_SOURCE='http://127.0.0.1:'+server.address().port+'/';
}
const app=await electron.launch({executablePath:process.env.INVOICE_PACKAGED_EXE,args:process.env.INVOICE_PACKAGED_EXE?[]:['.'],env});
let closed=false;
async function waitGpu(page, predicate, timeout){
 const deadline=Date.now()+timeout;
 let status;
 while(Date.now()<deadline){
  status=await page.evaluate(()=>window.desktop.gpu.status());
  if(predicate(status))return status;
  if(status.phase==='failed')throw new Error('GPU setup failed: '+status.error);
  await new Promise(resolve=>setTimeout(resolve,200));
 }
 throw new Error('GPU status timeout: '+status?.phase);
}
try{
 const page=await app.firstWindow();
 await page.getByRole('button',{name:'＋ 新建工作区',exact:true}).click();
 await page.getByLabel('工作区名称',{exact:true}).fill('Synthetic progress acceptance');
 await page.getByRole('button',{name:'创建工作区',exact:true}).click();
 await page.waitForFunction(()=>Boolean(document.querySelector('select[aria-label="当前工作区"]')?.value));
 const [upload]=await Promise.all([
  page.waitForResponse(response=>response.url().endsWith('/files')&&response.request().method()==='POST'),
  page.locator('input[type=file][multiple]').first().setInputFiles(fixture),
 ]);
 assert.ok(upload.ok(),`Synthetic upload failed: ${upload.status()}`);
 await page.getByRole('button',{name:'扫描识别',exact:true}).waitFor();
 const config=await page.evaluate(()=>window.desktop.connection());
 const call=async url=>{const r=await fetch(config.base+url,{headers:{Authorization:'Bearer '+config.token}});assert.ok(r.ok);return r.json();};
 const wid=(await call('/api/v1/workspaces'))[0].id;
 if(gpu){
  if(process.env.INVOICE_TEST_MANAGED_GPU){
   if(parameters)await waitGpu(page,status=>status.phase!=='detecting',30000);
   if(parameters){
    const getting=page.evaluate(()=>window.desktop.gpu.install());
    await waitGpu(page,status=>status.phase==='downloading'&&status.progress?.bytes>0,120000);
    await page.evaluate(()=>window.desktop.gpu.pause());
    assert.equal((await getting).phase,'paused');
    const installed=await page.evaluate(()=>window.desktop.gpu.install());
    assert.ok(installed.active,JSON.stringify({phase:installed.phase,error:installed.error}));
    assert.ok(resumed,'Expected a Range request after pausing the component');
   }
   await waitGpu(page,status=>Boolean(status.active),420000);
  }
  const models=await call('/api/v1/models');
  assert.equal(models.ready,true,'Missing verified model fixture');
  assert.equal(models.devices.find(d=>d.id==='gpu:0')?.available,true);
  if(!process.env.INVOICE_TEST_MANAGED_GPU)await page.getByLabel('识别设备',{exact:true}).selectOption('gpu:0');
  else assert.equal(await page.getByLabel('识别设备',{exact:true}).inputValue(),'auto');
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
 let cacheRescanMs;
 if(gpu){
  assert.match(logs,/NVIDIA /);
  const cacheStart=performance.now();
  await page.getByRole('button',{name:'扫描识别',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('缓存 1 / 新识别 0'));
  cacheRescanMs=Math.round(performance.now()-cacheStart);
 }else{
  assert.ok(logs.includes('正在进行 OCR 推理'));
  assert.ok(logs.includes('1/1'));
 }
 const noComponent=process.env.INVOICE_TEST_FORCED_GPU_UNAVAILABLE==='1';
 let unavailableResume;
 if(noComponent){
  assert.ok(!gpu&&!parameters,'Expected a standard package with no component installed');
  const endpoint='/api/v1/workspaces/'+wid;
  const baseline=await call(endpoint);
  const send=(url,method,body)=>fetch(config.base+url,{method,
   headers:{Authorization:'Bearer '+config.token,'Content-Type':'application/json'},body:JSON.stringify(body)});
  const preferences=await send('/api/v1/preferences','PUT',{workspace:wid,device:'gpu:0'});
  assert.equal(preferences.status,200);
  const started=await send(endpoint+'/tasks','POST',{revision:baseline.revision,operation:'scan',
   args:{device:'gpu:0',force:true},request_key:'synthetic-forced-unavailable'});
  assert.equal(started.status,202);
  unavailableResume=(await started.json()).id;
  await page.reload();
  const paused=page.locator('.task-status[data-task-result="paused"]');
  await paused.waitFor();
  const reason=await call('/api/v1/tasks/'+unavailableResume);
  assert.equal(reason.error.code,'GPU_MISSING');
  const dictionary=await send('/api/v1/dictionary','POST',{schema_version:1,version:'synthetic',entries:[],corrections:[]});
  assert.equal(dictionary.status,409);
  await page.getByRole('button',{name:'重试并继续',exact:true}).click();
  await paused.waitFor({state:'hidden'});
  await paused.waitFor();
  assert.equal((await call(endpoint)).busy,unavailableResume);
  await page.getByRole('button',{name:'取消识别',exact:true}).click();
  await page.locator('.task-status[data-task-result="cancelled"]').waitFor();
  assert.equal((await call(endpoint)).busy,null);
  assert.equal((await call(endpoint)).revision,baseline.revision);
  await page.getByLabel('识别设备',{exact:true}).selectOption('auto');
 }
 const recovery=process.env.INVOICE_TEST_GPU_TASK_RECOVERY==='1';
 let recoveredTask, cancelledTask, damagedSlotReplaced, workspacePreserved;
 if(recovery){
  assert.ok(gpu&&process.env.INVOICE_TEST_MANAGED_GPU&&!parameters,'Expected the offline packaged component');
  const gpuRoot=path.join(root,'desktop-components','runtimes','gpu');
  const activeFile=path.join(gpuRoot,'active.json');
  const activeSlot=async()=>JSON.parse(await fs.readFile(activeFile,'utf8')).slot;
  const damage=async()=>{
   const slot=await activeSlot();
   assert.match(slot,/^slot-[a-f0-9-]{36}$/);
   const installed=path.join(gpuRoot,slot,'app','order_date','gpu_worker.py');
   await fs.appendFile(installed,'\n# synthetic installed-file checksum fault\n');
   const state=await page.evaluate(()=>window.desktop.gpu.verify());
   assert.equal(state.phase,'failed');
   assert.equal(state.error,'GPU_DAMAGED');
   assert.equal(state.active,null);
   const models=await call('/api/v1/models');
   assert.equal(models.devices.find(device=>device.id==='gpu:0')?.available,false);
   return slot;
  };
  const taskState=status=>page.locator('.task-status[data-task-result="'+status+'"]').waitFor({timeout:120000});
  const pauseScan=async()=>{
   await page.getByRole('button',{name:'扫描识别',exact:true}).click();
   await taskState('paused');
   const id=(await call('/api/v1/workspaces/'+wid)).busy;
   assert.ok(id);
   const task=await call('/api/v1/tasks/'+id);
   assert.equal(task.error.code,'GPU_MISSING');
   assert.ok(task.progress.paused_until>Date.now()/1000);
   return id;
  };
  await page.getByLabel('识别设备',{exact:true}).selectOption('gpu:0');
  await page.getByRole('checkbox',{name:'强制重新 OCR',exact:true}).check();
  const damaged=await damage();
  recoveredTask=await pauseScan();
  const repaired=await page.evaluate(()=>window.desktop.gpu.install());
  assert.ok(repaired.offlineBundle&&repaired.active,JSON.stringify({phase:repaired.phase,error:repaired.error}));
  damagedSlotReplaced=(await activeSlot())!==damaged;
  assert.ok(damagedSlotReplaced);
  await page.getByRole('button',{name:'重试并继续',exact:true}).click();
  await taskState('completed');
  const recovered=await call('/api/v1/tasks/'+recoveredTask);
  assert.equal(recovered.status,'completed');
  assert.equal(recovered.progress.actual_device,'gpu:0');
  assert.equal(recovered.progress.gpu_fallback,undefined);
  const baseline=await call('/api/v1/workspaces/'+wid);
  const documents=await call('/api/v1/workspaces/'+wid+'/documents');
  await damage();
  cancelledTask=await pauseScan();
  await page.getByRole('button',{name:'取消识别',exact:true}).click();
  await taskState('cancelled');
  assert.equal((await call('/api/v1/tasks/'+cancelledTask)).error.code,'TASK_CANCELLED');
  const after=await call('/api/v1/workspaces/'+wid);
  assert.equal(after.busy,null);
  assert.equal(after.revision,baseline.revision);
  assert.deepEqual(await call('/api/v1/workspaces/'+wid+'/documents'),documents);
  workspacePreserved=true;
 }
 // Closing an active worker must record a recoverable interruption and release
 // the workspace, rather than describing a normal close as a native crash.
 await page.getByRole('checkbox',{name:'强制重新 OCR',exact:true}).check();
 await page.getByRole('button',{name:'扫描识别',exact:true}).click();
 await page.locator('.task-status[data-task-result="'+(recovery?'paused':'running')+'"]').waitFor();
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
 const reuse=process.env.INVOICE_TEST_REUSE_EXE;
 let movedRuntimeReuse;
 if(reuse){
  const active=path.join(root,'desktop-components','runtimes','gpu','active.json');
  const original=JSON.parse(await fs.readFile(active,'utf8')).slot;
  const otherEnv={...env};delete otherEnv.INVOICE_GPU_TEST_SOURCE;
  const restarted=await electron.launch({executablePath:reuse,args:[],env:otherEnv});
  try{
   const window=await restarted.firstWindow();
   await window.getByRole('button',{name:'扫描识别',exact:true}).waitFor();
   await waitGpu(window,status=>Boolean(status.active),90000);
   const reactivated=JSON.parse(await fs.readFile(active,'utf8')).slot;
   assert.equal(reactivated,original);
   movedRuntimeReuse=true;
  }finally{await restarted.close();}
 }
 const result={synthetic:true,root,interruptedJob,cacheRescanMs,movedRuntimeReuse,resumed:parameters?resumed:undefined,packaged:Boolean(process.env.INVOICE_PACKAGED_EXE),inferenceSamples:inference.length,heartbeats:new Set(inference.map(j=>j.progress.heartbeat_at)).size,completed:true,closeDuringForcedRescan:!recovery,closeDuringPausedTask:recovery,recoveredTask,cancelledTask,damagedSlotReplaced,workspacePreserved,unavailableResume,gpuDevice:gpu?samples.at(-1).progress.gpu_name:undefined,...closeResult};
 if(process.env.INVOICE_PACKAGED_EXE)await fs.writeFile(process.env.INVOICE_TEST_OCR_REPORT||(gpu?'validation-local/ocr-progress-gpu.json':'validation-local/ocr-progress.json'),JSON.stringify(result,null,2));
 console.log(JSON.stringify({...result,root:undefined}));
}finally{if(!closed)await app.close();if(server)await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}
