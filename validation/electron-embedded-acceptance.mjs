// Actual 0.2.9 embedded-model desktop acceptance using fresh synthetic inputs.
import {_electron as electron} from 'playwright';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {createHash} from 'node:crypto';

assert.ok(process.env.INVOICE_PACKAGED_EXE,'INVOICE_PACKAGED_EXE must identify the delivered EXE');
const root=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-embedded-'));
const runtime=path.join(root,'runtime'), fixtures=path.join(root,'synthetic'), input=path.join(root,'input'), output=path.join(root,'exports');
const exe=path.resolve(process.env.INVOICE_PACKAGED_EXE);
const reopenExe=path.resolve(process.env.INVOICE_REOPEN_EXE||exe);
const python=path.resolve('.platform-venv/Scripts/python.exe');
const generated=spawnSync(python,['-B','validation/ocr-light-fixtures.py','acceptance',fixtures],{encoding:'utf8'});
assert.equal(generated.status,0,generated.stderr||String(generated.error));
const truth=JSON.parse(generated.stdout);
const names=['01-发票.png','02-order.jpg','10-multi-page.pdf'];
await fs.mkdir(input);await fs.mkdir(output);
for(const name of names)await fs.copyFile(path.join(fixtures,name),path.join(input,name));
const env={...process.env,INVOICE_DATA_ROOT:runtime};
for(const key of Object.keys(env))if(/^(PYTHON|VIRTUAL_ENV|CONDA|CUDA|ELECTRON_|INVOICE_(?!DATA_ROOT))/i.test(key))delete env[key];
env.Path=env.PATH=process.env.SystemRoot+'\\System32;'+process.env.SystemRoot;
const result={synthetic:true,root,exe,reopenExe,stages:{},pageErrors:[]};
const report=process.env.INVOICE_ACCEPTANCE_REPORT||path.join(root,'acceptance.json');
await fs.mkdir(path.dirname(path.resolve(report)),{recursive:true});
async function checkpoint(stage,value){
 result.stages[stage]=value;
 await fs.writeFile(report,JSON.stringify(result,null,2));
 console.log(stage+' '+JSON.stringify(value));
}
const button=(page,name)=>page.getByRole('button',{name,exact:true});
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
let app,page,config,workspace;
const call=async(route,options={})=>{
 const response=await fetch(config.base+'/api/v1'+route,{...options,headers:{Authorization:'Bearer '+config.token,...options.headers}});
 assert.ok(response.ok,await response.clone().text());
 return response;
};
const get=async route=>(await call(route)).json();
const ready=target=>target.waitForFunction(()=>document.querySelector('.model-panel')?.textContent.includes('模型已就绪（校验通过）'),null,{timeout:90000});
async function launch(executable=exe){
 app=await electron.launch({executablePath:executable,args:[],env,cwd:root});
 app.on('window',window=>window.on('pageerror',e=>result.pageErrors.push(e.message)));
 page=await app.firstWindow();
 page.on('pageerror',e=>result.pageErrors.push(e.message));
 await ready(page);
 config=await page.evaluate(()=>window.desktop.connection());
}
async function task(label,operation){
 const route='/api/v1/workspaces/'+workspace+'/tasks';
 const responsePromise=page.waitForResponse(r=>r.url().endsWith(route)&&r.request().method()==='POST'&&r.request().postDataJSON().operation===operation);
 await button(page,label).click();
 const response=await responsePromise;
 assert.ok(response.ok(),await response.text());
 const task=await response.json();
 let state;
 const until=Date.now()+600000;
 while(Date.now()<until){
  state=await get('/tasks/'+task.id);
  if(!['queued','running','paused','cancelling'].includes(state.status))break;
  await new Promise(resolve=>setTimeout(resolve,200));
 }
 assert.equal(state?.status,'completed',JSON.stringify(state?.error));
 await page.waitForFunction(op=>document.querySelector('.task-status')?.textContent.includes(op+' · completed'),operation,{timeout:30000});
 await page.waitForFunction(()=>!Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='扫描识别')?.disabled);
 return state;
}
const endpoint=()=>'/workspaces/'+workspace;
const documents=async()=>(await get(endpoint()+'/documents')).items;
const detail=async id=>get(endpoint()+'/documents/'+id);
async function originalHashes(){
 const hashes={};
 const entries=await documents();
 assert.equal(entries.length,names.length);
 for(const name of names){
  const entry=entries.find(doc=>doc.name===name);
  assert.ok(entry,'Missing original: '+name);
  const source=hash(await fs.readFile(path.join(input,name)));
  const original=await call(endpoint()+'/documents/'+entry.id+'/original');
  const workspaceCopy=hash(Buffer.from(await original.arrayBuffer()));
  assert.equal(source,truth[name].sha256);
  assert.equal(workspaceCopy,truth[name].sha256);
  hashes[name]={source,workspaceCopy};
 }
 return hashes;
}
async function workbookCells(exported,filename){
 assert.ok(exported.result.download);
 const zip=path.join(root,filename);
 const zipResponse=await call(endpoint()+'/downloads/'+exported.result.download);
 await fs.writeFile(zip,Buffer.from(await zipResponse.arrayBuffer()));
 const inspected=spawnSync(python,['-B','validation/ocr-light-fixtures.py','export',zip],{encoding:'utf8'});
 assert.equal(inspected.status,0,inspected.stderr);
 const cells=JSON.parse(inspected.stdout);
 assert.ok(Object.keys(cells).length>0);
 return cells;
}
const row=name=>page.locator('[data-row]').filter({has:page.getByTitle(name,{exact:true})});
async function review(name){
 const opened=app.waitForEvent('window');
 await row(name).dblclick();
 const window=await opened;
 await window.getByRole('heading',{name:'OCR 核验',exact:true}).waitFor();
 await window.getByAltText('票据原件预览').waitFor();
 return window;
}
async function closeReview(window){
 const closing=window.waitForEvent('close');
 await button(window,'关闭').click();
 await closing;
}
try{
 await launch();
 assert.equal((await get('/workspaces')).length,0);
 const models=await get('/models');
 assert.equal(models.embedded,true);
 assert.equal(models.ready,true);
 assert.equal(await button(page,'一键获取模型').count(),0);
 await button(page,'重新校验模型').click();
 await ready(page);
 await checkpoint('firstLaunch',{embedded:true,ready:true,modelDirectory:models.directory,emptyWorkspace:true});
 await button(page,'＋ 新建工作区').click();
 await page.getByLabel('工作区名称',{exact:true}).fill('0.2.9 合成验收');
 await button(page,'创建工作区').click();
 await page.waitForFunction(()=>Boolean(document.querySelector('select[aria-label=\"当前工作区\"]')?.value));
 workspace=(await get('/workspaces'))[0].id;
 await page.getByLabel('当前工作区',{exact:true}).selectOption(workspace);
 // Drive the actual native-picker UI path while supplying an isolated deterministic directory.
 await app.evaluate(({dialog},directory)=>{dialog.showOpenDialog=async()=>({canceled:false,filePaths:[directory]});},input);
 await button(page,'导入文件夹').click();
 await page.waitForFunction(expected=>document.querySelector('input[aria-label="输入目录"]')?.value===expected,input);
 await page.getByLabel('识别设备',{exact:true}).selectOption('cpu');
 await page.getByLabel('强制重新 OCR',{exact:true}).uncheck();
 const scan=await task('扫描识别','scan');
 assert.equal(scan.progress.new_ocr,names.length);
 const entries=await documents();
 assert.equal(entries.length,names.length);
 const invoice=entries.find(doc=>doc.name===names[0]),order=entries.find(doc=>doc.name===names[1]),pdf=entries.find(doc=>doc.name===names[2]);
 assert.ok(invoice&&order&&pdf);
 assert.equal(invoice.kind,'invoice');
 const invoiceDetail=await detail(invoice.id);
 assert.equal(String(invoiceDetail.values.invoice_number),truth[names[0]].tokens[0]);
 assert.equal(String(invoiceDetail.values.invoice_amount),'123.45');
 await checkpoint('firstScan',{newOCR:scan.progress.new_ocr,documents:entries.map(doc=>({name:doc.name,kind:doc.kind})),invoiceAmount:invoiceDetail.values.invoice_amount});
 // Multi-page PDF: real OCR anchors, rendered image dimensions and page navigation.
 const pdfDetail=await detail(pdf.id);
 const pdfReview=await review(names[2]);
 await pdfReview.getByText('1/3',{exact:true}).waitFor();
 await button(pdfReview,'下一页').click();
 await pdfReview.getByText('2/3',{exact:true}).waitFor();
 await button(pdfReview,'下一页').click();
 await pdfReview.getByText('3/3',{exact:true}).waitFor();
 const anchorIndex=pdfDetail.anchors.findIndex(a=>a.bbox&&a.page_size);
 assert.ok(anchorIndex>=0,'PDF has no usable OCR anchor');
 const anchor=pdfDetail.anchors[anchorIndex];
 await pdfReview.getByLabel('选择证据',{exact:true}).selectOption(String(anchorIndex));
 await pdfReview.getByText(String(anchor.page_index+1)+'/3',{exact:true}).waitFor();
 const image=pdfReview.getByAltText('票据原件预览');
 const size=async()=>image.evaluate(async img=>{await img.decode();return [img.naturalWidth,img.naturalHeight];});
 await image.waitFor();
 const full=await size();
 assert.ok(full.every(n=>n>0));
 await button(pdfReview,'疑点区域').click();
 await pdfReview.waitForFunction(previous=>{
  const img=document.querySelector('img[alt="票据原件预览"]');
  return img?.naturalWidth>0&&img?.naturalHeight>0&&(img.naturalWidth!==previous[0]||img.naturalHeight!==previous[1]);
 },full,{timeout:30000});
 const cropped=await size();
 assert.ok(cropped[0]<full[0]||cropped[1]<full[1],'Evidence must crop the actual PDF page');
 await closeReview(pdfReview);
 await checkpoint('pdfLocation',{page:anchor.page_index+1,bbox:anchor.bbox,pageSize:anchor.page_size,full,cropped});
 // Real reviewer edits, confirmation, and manual values preserved through all OCR modes.
 const invoiceReview=await review(names[0]);
 const save=async window=>{
  await button(window,'保存字段修正').click();
  await window.getByText('字段修正已保存',{exact:true}).waitFor({timeout:30000});
 };
 const amount=invoiceReview.getByLabel('发票价税合计',{exact:true});
 await amount.fill('');
 await save(invoiceReview);
 assert.equal((await detail(invoice.id)).values.invoice_amount,null);
 assert.equal((await detail(invoice.id)).overrides.invoice_amount,null);
 await amount.fill('123.45');
 await save(invoiceReview);
 assert.equal((await detail(invoice.id)).values.invoice_amount,'123.45');
 await invoiceReview.getByLabel('票面商品',{exact:true}).fill('合成验收人工商品');
 await button(invoiceReview,'保存字段修正').click();
 await invoiceReview.getByText('字段修正已保存',{exact:true}).waitFor({timeout:30000});
 await button(invoiceReview,'确认核验').click();
 await invoiceReview.getByText('核验已确认',{exact:true}).waitFor({timeout:30000});
 await closeReview(invoiceReview);
 const orderBefore=await detail(order.id);
 assert.equal(orderBefore.kind,'order');
 assert.ok(String(orderBefore.values.transaction_reference_time).startsWith('2026-12-15'));
 const orderReview=await review(names[1]);
 await orderReview.getByLabel('报销参考日期',{exact:true}).fill('');
 await save(orderReview);
 assert.equal((await detail(order.id)).values.transaction_reference_time,null);
 assert.equal((await detail(order.id)).overrides.transaction_reference_time,null);
 await button(orderReview,'恢复自动选择').click();
 await save(orderReview);
 const orderRestored=await detail(order.id);
 assert.equal(orderRestored.values.transaction_reference_time,orderBefore.values.transaction_reference_time);
 assert.equal(orderRestored.values.transaction_time_type,orderBefore.values.transaction_time_type);
 assert.equal('transaction_reference_time' in orderRestored.overrides,false);
 // Keep this independently cleared amount through cached, forced and cache-recovery scans.
 assert.equal(orderRestored.values.order_paid_amount,'178.69');
 await orderReview.getByLabel('订单实付款',{exact:true}).fill('');
 await save(orderReview);
 const assertClearedOrderAmount=async()=>{
  const current=await detail(order.id);
  assert.equal(current.values.order_paid_amount,null);
  assert.ok(Object.hasOwn(current.overrides,'order_paid_amount'));
  assert.equal(current.overrides.order_paid_amount,null);
 };
 await assertClearedOrderAmount();
 await closeReview(orderReview);
 await checkpoint('manualClearRestore',{invoiceAmount:'123.45',orderDateRestored:orderRestored.values.transaction_reference_time});
 const edited=await detail(invoice.id);
 assert.deepEqual(edited.values.items,['合成验收人工商品']);
 assert.equal(edited.reviewed,true);
 const cache=await task('扫描识别','scan');
 assert.equal(cache.progress.new_ocr,0);
 await assertClearedOrderAmount();
 assert.deepEqual((await detail(invoice.id)).values.items,edited.values.items);
 await page.getByLabel('强制重新 OCR',{exact:true}).check();
 const forced=await task('扫描识别','scan');
 assert.equal(forced.progress.new_ocr,names.length);
 await assertClearedOrderAmount();
 assert.deepEqual((await detail(invoice.id)).values.items,edited.values.items);
 await button(page,'清除 OCR 缓存').waitFor();
 await task('清除 OCR 缓存','clear_cache');
 assert.deepEqual((await detail(invoice.id)).overrides,edited.overrides);
 await assertClearedOrderAmount();
 await page.getByLabel('强制重新 OCR',{exact:true}).uncheck();
 const recovered=await task('扫描识别','scan');
 assert.equal(recovered.progress.new_ocr,names.length);
 await assertClearedOrderAmount();
 assert.deepEqual((await detail(invoice.id)).values.items,edited.values.items);
 const orderAmountReview=await review(names[1]);
 await orderAmountReview.getByLabel('订单实付款',{exact:true}).fill(orderRestored.values.order_paid_amount);
 await save(orderAmountReview);
 assert.equal((await detail(order.id)).values.order_paid_amount,orderRestored.values.order_paid_amount);
 await closeReview(orderAmountReview);
 await checkpoint('rescan',{cacheOCR:cache.progress.new_ocr,forcedOCR:forced.progress.new_ocr,recoveredOCR:recovered.progress.new_ocr,
  manualItemsPreserved:true,explicitClearedAmountPreserved:true,clearedAmountRestored:orderRestored.values.order_paid_amount});
 // Exclusion and recovery are explicit business actions.
 await row(names[0]).click();
 await task('排除/恢复','exclude');
 assert.equal((await documents()).find(doc=>doc.id===invoice.id).excluded,true);
 await task('排除/恢复','exclude');
 assert.equal((await documents()).find(doc=>doc.id===invoice.id).excluded,false);
 await app.evaluate(({dialog,shell},directory)=>{dialog.showOpenDialog=async()=>({canceled:false,filePaths:[directory]});shell.openPath=async opened=>{global.__embeddedOpened=opened;return '';};},output);
 const exported=await task('自动关联并一键导出','organize');
 assert.ok(exported.result.download);
 await button(page,'保存并打开最新结果').click();
 let openedPath;
 for(let i=0;i<100;i++){
  openedPath=await app.evaluate(()=>global.__embeddedOpened);
  if(openedPath)break;
  await new Promise(resolve=>setTimeout(resolve,100));
 }
 assert.ok(openedPath,'Export batch must open');
 assert.ok(path.relative(output,openedPath).startsWith('invoice-'));
 const cellsBefore=await workbookCells(exported,'report.zip');
 const hashesBefore=await originalHashes();
 await checkpoint('export',{openedPath,excelFiles:Object.keys(cellsBefore),originalsUnchanged:true,hashes:hashesBefore});
 await app.close();app=null;
 // A different packaged EXE reopens the exact same isolated data root and workspace.
 await launch(reopenExe);
 assert.equal((await get('/models')).embedded,true);
 assert.equal((await get('/models')).ready,true);
 assert.equal((await documents()).length,names.length);
 await page.getByLabel('当前工作区',{exact:true}).selectOption(workspace);
 await row(names[0]).waitFor();
 const reopenedInvoice=await detail(invoice.id);
 assert.deepEqual(reopenedInvoice.values.items,edited.values.items);
 assert.equal(reopenedInvoice.values.invoice_amount,'123.45');
 assert.equal(reopenedInvoice.overrides.invoice_amount,edited.overrides.invoice_amount);
 assert.equal((await detail(order.id)).values.order_paid_amount,orderRestored.values.order_paid_amount);
 assert.deepEqual(await originalHashes(),hashesBefore);
 await app.evaluate(({dialog},directory)=>{dialog.showOpenDialog=async()=>({canceled:false,filePaths:[directory]});},output);
 const reexported=await task('自动关联并一键导出','organize');
 const cellsAfter=await workbookCells(reexported,'report-reopened.zip');
 assert.deepEqual(cellsAfter,cellsBefore,'Reopened workspace must produce identical workbook cell values');
 assert.deepEqual(await originalHashes(),hashesBefore);
 assert.deepEqual(result.pageErrors,[]);
 await checkpoint('restart',{reopenExe,modelReady:true,workspaceRetained:true,manualItemsRetained:true,
  invoiceAmount:reopenedInvoice.values.invoice_amount,workbookCellsIdentical:true,originalHashesIdentical:true,
  excelFiles:Object.keys(cellsAfter)});
 result.passed=true;
 await fs.writeFile(report,JSON.stringify(result,null,2));
 console.log('Embedded first launch acceptance passed: '+report);
}catch(error){
 result.error=String(error?.stack||error);
 await fs.writeFile(report,JSON.stringify(result,null,2));
 throw error;
}finally{await app?.close();}
