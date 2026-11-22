import {_electron as electron} from 'playwright';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
const data=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-business-'));
const env={...process.env,INVOICE_DATA_ROOT:data};delete env.ELECTRON_RUN_AS_NODE;delete env.INVOICE_BENCHMARK;
const application=await electron.launch({args:process.env.INVOICE_PACKAGED_EXE?[]:['.'],
 ...(process.env.INVOICE_PACKAGED_EXE?{executablePath:process.env.INVOICE_PACKAGED_EXE}:{}),env});
try{
 const page=await application.firstWindow();
 const errors=[];page.on('pageerror',error=>errors.push(error.message));
 await page.waitForSelector('text=新建工作区');
 const config=await page.evaluate(()=>window.desktop.connection());
 const call=async(url,options={})=>{
  const response=await fetch(config.base+url,{...options,headers:{Authorization:'Bearer '+config.token,'Content-Type':'application/json',...options.headers}});
  assert.ok(response.ok,await response.clone().text());return response.json();
 };
 await page.getByRole('button',{name:'＋ 新建工作区',exact:true}).click();
 await page.getByLabel('工作区名称').fill('Synthetic end-to-end');
 await page.getByRole('button',{name:'创建工作区',exact:true}).click();
 await page.waitForFunction(()=>!!document.querySelector('select[aria-label="当前工作区"]')?.value);
 const workspace=(await call('/api/v1/workspaces'))[0];
 await page.getByRole('button',{name:'扫描识别',exact:true}).waitFor();
 // Real separate Python task process; no mocked scheduler or fake domain result.
 const job=await call(`/api/v1/workspaces/${workspace.id}/tasks`,{method:'POST',body:JSON.stringify({revision:0,operation:'settings',args:{association_mode:'strict'},request_key:'business-e2e'})});
 let result;for(let i=0;i<100;i++){
  result=await call('/api/v1/tasks/'+job.id);
  if(!['queued','running'].includes(result.status))break;
  await new Promise(r=>setTimeout(r,100));
 }
 assert.equal(result.status,'completed',JSON.stringify(result));
 const saved=await call(`/api/v1/workspaces/${workspace.id}`);
 assert.equal(saved.association_settings.mode,'strict');assert.ok(saved.revision>0);
 const exported=await call(`/api/v1/workspaces/${workspace.id}/export-workspace`);
 assert.equal(exported.input_root,'input');
 if(process.env.INVOICE_SYNTHETIC_ACCEPTANCE==='1'){
  const fixture=JSON.parse(await fs.readFile('validation-local/ocr-smoke.json','utf8'));
  assert.equal(fixture.synthetic,true);
  const legacyPath=path.join(fixture.root,'output','复核工作区.json');
  const originalBytes=await fs.readFile(legacyPath);
  const legacy=JSON.parse(originalBytes.toString('utf8'));
  const source=path.join(fixture.root,'input','synthetic-invoice.png');
  const hash=buffer=>createHash('sha256').update(buffer).digest('hex');
  const before=hash(await fs.readFile(source));
  let revision=saved.revision;
  revision=(await call(`/api/v1/workspaces/${workspace.id}/local-import`,{method:'POST',body:JSON.stringify({revision,path:legacy.input_root})})).revision;
  await call(`/api/v1/workspaces/${workspace.id}/import-legacy`,{method:'POST',body:JSON.stringify({revision,payload:legacy})});
  await page.reload();await page.getByLabel('当前工作区').selectOption(workspace.id);
  await page.locator('[data-row]').first().click();
  await page.getByAltText('票据原件预览').waitFor();
  await page.getByRole('button',{name:'修改字段',exact:true}).click();
  await page.getByLabel('票面商品',{exact:true}).fill('打印纸');
  await page.getByLabel('规范名称',{exact:true}).fill('打印纸');
  await page.getByRole('button',{name:'保存字段修正',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('edit · completed'),{},{timeout:30000});
  await page.getByRole('dialog').getByRole('button',{name:'关闭',exact:true}).click();
  await page.getByRole('button',{name:'确认所选',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('confirm · completed'),{},{timeout:30000});
  await application.evaluate(({dialog,shell},destination)=>{dialog.showOpenDialog=async()=>({canceled:false,filePaths:[destination]});shell.openPath=async()=>'';},data);
  await page.getByRole('button',{name:'自动关联并一键导出',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('organize · completed'),{},{timeout:30000});
  await application.evaluate(({dialog,shell},destination)=>{dialog.showOpenDialog=async()=>({canceled:false,filePaths:[destination]});shell.openPath=async()=>'';},data);
  await page.getByRole('button',{name:'保存并打开最新结果',exact:true}).click();
  let artifacts=[];for(let i=0;i<100;i++){artifacts=(await fs.readdir(data)).filter(name=>name.startsWith('invoice-results-')||name.startsWith('invoice-work-'));if(artifacts.length)break;await new Promise(r=>setTimeout(r,100));}
  assert.ok(artifacts.length,'Desktop output batch must be saved');
  assert.equal(hash(await fs.readFile(source)),before);
  assert.equal(hash(await fs.readFile(legacyPath)),hash(originalBytes));
  await page.screenshot({path:'validation-local/live-invoice-acceptance.png'});
  if(process.env.INVOICE_ACCEPTANCE_MODELS){
   await fs.cp(process.env.INVOICE_ACCEPTANCE_MODELS,path.join(data,'models'),{recursive:true,force:false,errorOnExist:true});
   const current=await call(`/api/v1/workspaces/${workspace.id}`);
   const scanning=await call(`/api/v1/workspaces/${workspace.id}/tasks`,{method:'POST',body:JSON.stringify({revision:current.revision,operation:'scan',args:{device:'cpu',force:true},request_key:'synthetic-cpu-concurrency'})});
   await page.evaluate(()=>{window.__cpuFrames=[];window.__cpuLast=0;window.__cpuTick=now=>{if(window.__cpuLast)window.__cpuFrames.push(now-window.__cpuLast);window.__cpuLast=now;window.__cpuRAF=requestAnimationFrame(window.__cpuTick);};window.__cpuRAF=requestAnimationFrame(window.__cpuTick);});
   await application.evaluate(async({BrowserWindow})=>{const w=BrowserWindow.getAllWindows()[0];for(let i=0;i<45;i++){w.setBounds({width:1100+i*5,height:820+i});await new Promise(r=>setTimeout(r,33));}});
   const frames=await page.evaluate(()=>{cancelAnimationFrame(window.__cpuRAF);return window.__cpuFrames;});
   const p95=[...frames].sort((a,b)=>a-b)[Math.floor(frames.length*.95)];
   assert.ok(p95<40,`CPU concurrency frame p95 ${p95}`);
   let done;for(let i=0;i<900;i++){done=await call('/api/v1/tasks/'+scanning.id);if(!['queued','running'].includes(done.status))break;await new Promise(r=>setTimeout(r,100));}
   assert.equal(done.status,'completed',JSON.stringify(done));
   const documents=await call(`/api/v1/workspaces/${workspace.id}/documents`);
   assert.deepEqual(documents.items[0].values.items,['打印纸']);
   await fs.writeFile('validation-local/cpu-concurrency.json',JSON.stringify({frameP95:p95,samples:frames.length,status:done.status,manualItemsPreserved:true,synthetic:true},null,2));
  }
 }
 await page.getByRole('button',{name:'表格关联整理',exact:true}).click();
 await page.getByLabel('选择CSV').waitFor();
 assert.deepEqual(errors,[]);
 await fs.mkdir('validation-local',{recursive:true});await page.screenshot({path:'validation-local/live-desktop.png'});
 console.log(JSON.stringify({status:'passed',job:result.status,revision:saved.revision,pageErrors:errors,dataRoot:data}));
}finally{await application.close();}
