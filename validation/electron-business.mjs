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
 await page.getByLabel('工作区名称',{exact:true}).fill('Synthetic end-to-end');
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
  if(process.env.INVOICE_REVIEW_ACCEPTANCE==='1'){
  const folder=path.join(data,'synthetic-review-input');
  await fs.mkdir(folder);
  const pdf=(marker)=>{
   const objects=['<< /Type /Catalog /Pages 2 0 R >>','<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>',
    ...[3,4].map(()=> '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 400] /Contents 5 0 R >>'),
    '<< /Length 0 >>\nstream\nendstream'];
   let result='%PDF-1.4\n% '+marker+'\n';
   const offsets=objects.map((object,i)=>{const offset=result.length;result+=i+1+' 0 obj\n'+object+'\nendobj\n';return offset;});
   return result+'xref\n0 6\n0000000000 65535 f \n'+offsets.map(offset=>String(offset).padStart(10,'0')+' 00000 n \n').join('')+
    'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n'+result.length+'\n%%EOF\n';
  };
  const reviewSpace=await call('/api/v1/workspaces',{method:'POST',body:JSON.stringify({name:'Synthetic OCR review'})});
  const endpoint='/api/v1/workspaces/'+reviewSpace.id;
  const docs=[];
  for(const [id,kind,amount] of [['invoice-a','invoice','12.00'],['order-a','order','12.00'],['invoice-b','invoice','35.00'],['order-b','order','35.00']]){
   const bytes=pdf(id),file=id+'.pdf';
   await fs.writeFile(path.join(folder,file),bytes);
   docs.push({file_id:id,file_hash:createHash('sha256').update(bytes).digest('hex'),paths:[file],kind,active:true,reviewed:true,
    detected:kind==='invoice'?{invoice_number:id,invoice_amount:amount,invoice_date:'2026-11-23',items:['Synthetic item']}:
     {order_paid_amount:amount,purchase_time:'2026-11-21',time_candidates:[{time_type:'purchase',value:'2026-11-21',label:'下单时间',evidence:'下单时间',confidence:1,precision:'date',match_method:'exact'}],transaction_reference_time:'2026-11-22 10:00',transaction_time_type:'payment',items:['Synthetic item']}});
  }
  const imported=await call(endpoint+'/local-import',{method:'POST',body:JSON.stringify({revision:0,path:folder})});
  const payload=await call(endpoint+'/export-workspace');
  await call(endpoint+'/import-legacy',{method:'POST',body:JSON.stringify({revision:imported.revision,payload:{...payload,documents:docs}})});
  await page.reload();
  await page.getByLabel('当前工作区',{exact:true}).selectOption(reviewSpace.id);
  const row=id=>page.locator('[data-row]').filter({hasText:id+'.pdf'});
  const button=(target,name)=>target.getByRole('button',{name,exact:true});
  const status=label=>page.waitForFunction(label=>document.querySelector('.task-status')?.textContent.includes(label),label,{timeout:30000});
  const ungrouped=id=>row(id).getByText('未分组',{exact:true}).waitFor();
  await ungrouped('invoice-a');
  await row('invoice-a').click();
  assert.equal(application.windows().length,1);
  await row('order-a').getByRole('checkbox').check();
  await button(page,'建立业务组').click();
  await status('group · completed');
  const membership=row('invoice-a').getByText('业务组 1',{exact:true});
  await membership.waitFor();
  const groupId=await membership.getAttribute('title');
  assert.match(groupId,/^G-/);
  assert.equal(await row('order-a').getByText('业务组 1',{exact:true}).getAttribute('title'),groupId);
  await page.getByRole('button',{name:/^业务组审查/}).click();
  await page.getByRole('dialog').getByText(/^业务组 1 · 有效/).waitFor();
  await button(page.getByRole('dialog'),'关闭').click();
  await button(page,'自动确定关联').click();
  await status('associate · completed');
  await row('invoice-b').getByText('业务组 2',{exact:true}).waitFor();
  await row('order-b').getByText('业务组 2',{exact:true}).waitFor();
  await row('order-b').click();
  await button(page,'解除关联').click();
  await status('unlink · completed');
  await ungrouped('order-b');await ungrouped('invoice-b');

  const openReview=async action=>{
   const opened=application.waitForEvent('window');
   await action();
   const review=await opened;
   review.on('pageerror',error=>errors.push(error.message));
   await review.getByRole('heading',{name:'OCR 核验',exact:true}).waitFor();
   return review;
  };
  const dates=await openReview(()=>row('order-b').dblclick());
  await dates.getByLabel('日期来源',{exact:true}).selectOption('purchase');
  assert.equal(await dates.getByLabel('报销参考日期',{exact:true}).inputValue(),'2026-11-21');
  await button(dates,'保存字段修正').click();
  await dates.getByText('字段修正已保存',{exact:true}).waitFor();
  assert.equal((await call(endpoint+'/documents/order-b')).values.transaction_time_type,'purchase');
  await button(dates,'恢复自动选择').click();
  await button(dates,'保存字段修正').click();
  await dates.getByText('字段修正已保存',{exact:true}).waitFor();
  assert.equal((await call(endpoint+'/documents/order-b')).values.transaction_time_type,'payment');
  const dateClosed=dates.waitForEvent('close');
  await button(dates,'关闭').click();
  await dateClosed;
  const review=await openReview(()=>row('invoice-a').dblclick());
  await review.getByTitle('invoice-a.pdf').waitFor();
  const preview=review.getByAltText('票据原件预览');
  await preview.waitFor();
  await button(review,'下一页').click();
  await review.getByText('2/2',{exact:true}).waitFor();
  await review.getByLabel('选择证据',{exact:true}).selectOption({index:0});
  await button(review,'疑点区域').click();
  await review.getByRole('heading',{name:'识别问题'}).waitFor();
  await row('invoice-a').dblclick();
  assert.equal(application.windows().length,2);
  const amount=review.getByLabel('发票价税合计',{exact:true});
  await amount.fill('invalid amount');
  await button(review,'保存字段修正').click();
  await review.getByRole('alert').waitFor();
  assert.equal(await amount.inputValue(),'invalid amount');
  await application.evaluate(({dialog})=>{dialog.showMessageBoxSync=()=>0;});
  await button(review,'关闭').click();
  assert.ok(!review.isClosed());
  await amount.fill('13.00');
  await button(review,'保存字段修正').click();
  await review.getByText('字段修正已保存',{exact:true}).waitFor();
  await ungrouped('invoice-a');await ungrouped('order-a');
  await button(review,'确认核验').click();
  await review.getByText('核验已确认',{exact:true}).waitFor();
  await row('invoice-a').getByText('已确认',{exact:true}).waitFor();
  assert.equal((await call(endpoint+'/documents/invoice-a')).values.invoice_amount,'13.00');

  const current=await call(endpoint);
  const newer=await call(endpoint+'/tasks',{method:'POST',body:JSON.stringify({revision:current.revision,operation:'settings',args:{association_mode:'strict'},request_key:'review-conflict'})});
  for(let i=0;i<100;i++){
   const task=await call('/api/v1/tasks/'+newer.id);
   if(task.status==='completed')break;
   assert.ok(['queued','running'].includes(task.status),JSON.stringify(task));
   await new Promise(resolve=>setTimeout(resolve,100));
  }
  await amount.fill('14.00');
  await button(review,'保存字段修正').click();
  await review.getByText(/工作区已更新/).waitFor();
  assert.equal(await amount.inputValue(),'14.00');
  await application.evaluate(({dialog})=>{dialog.showMessageBoxSync=()=>1;});
  const closed=review.waitForEvent('close');
  await button(review,'关闭').click();
  await closed;

  const themed=await openReview(()=>button(page,'修改字段').click());
  const option=button(themed,'发票价税合计说明'),tooltip=themed.getByRole('tooltip');
  await option.hover();
  await themed.waitForTimeout(800);
  assert.equal(await tooltip.count(),0);
  await themed.getByRole('heading',{name:'识别问题'}).hover();
  await themed.waitForTimeout(1300);
  assert.equal(await tooltip.count(),0);
  await option.hover();
  await tooltip.waitFor({timeout:3500});
  await option.press('Escape');
  await tooltip.waitFor({state:'hidden'});
  await option.press('Tab');
  await themed.keyboard.press('Shift+Tab');
  await tooltip.waitFor();
  await themed.keyboard.press('Escape');
  await page.getByLabel('外观',{exact:true}).selectOption('dark');
  await themed.waitForFunction(()=>document.documentElement.dataset.theme==='dark');
  await application.evaluate(({BrowserWindow})=>{
   BrowserWindow.getAllWindows().find(w=>w.getParentWindow()).setSize(600,600);
  });
  await themed.waitForFunction(()=>getComputedStyle(document.querySelector('.ocr-review-grid')).gridTemplateColumns.split(' ').length===1);
  await page.getByLabel('外观',{exact:true}).selectOption('light');
  await themed.waitForFunction(()=>document.documentElement.dataset.theme==='light');
  await button(themed,'关闭').click();
  console.log('Synthetic group membership, native OCR review and option tooltips passed.');
 }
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
  await page.reload();await page.getByLabel('当前工作区',{exact:true}).selectOption(workspace.id);
  await page.locator('[data-row]').first().click();
  await page.getByAltText('票据原件预览').waitFor();
  const opened=application.waitForEvent('window');
  await page.getByRole('button',{name:'修改字段',exact:true}).click();
  const review=await opened;
  await review.getByLabel('票面商品',{exact:true}).fill('打印纸');
  await review.getByLabel('规范名称',{exact:true}).fill('打印纸');
  await review.getByRole('button',{name:'保存字段修正',exact:true}).click();
  await review.getByText('字段修正已保存',{exact:true}).waitFor({timeout:30000});
  await review.getByRole('button',{name:'确认核验',exact:true}).click();
  await review.getByText('核验已确认',{exact:true}).waitFor({timeout:30000});
  await review.getByRole('button',{name:'关闭',exact:true}).click();
  const output=path.join(data,'synthetic-exports');
  await fs.mkdir(output);
  await application.evaluate(({dialog,shell},destination)=>{
   dialog.showOpenDialog=async()=>({canceled:false,filePaths:[destination]});
   shell.openPath=async opened=>{global.__syntheticOpened=opened;return '';};
  },output);
  await page.getByRole('button',{name:'自动关联并一键导出',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('organize · completed'),{},{timeout:30000});
  await page.getByRole('button',{name:'保存并打开最新结果',exact:true}).click();
  let openedPath;
  for(let i=0;i<100;i++){
   openedPath=await application.evaluate(()=>global.__syntheticOpened);
   if(openedPath)break;
   await new Promise(resolve=>setTimeout(resolve,100));
  }
  assert.ok(openedPath,'Desktop output batch must be opened');
  const relative=path.relative(output,openedPath);
  assert.match(relative,/^invoice-(?:results|work)-[^/\\]+(?:[/\\]|$)/);
  assert.ok((await fs.stat(openedPath)).isDirectory());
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
 await page.getByLabel('选择CSV',{exact:true}).waitFor();
 assert.deepEqual(errors,[]);
 await fs.mkdir('validation-local',{recursive:true});await page.screenshot({path:'validation-local/live-desktop.png'});
 console.log(JSON.stringify({status:'passed',job:result.status,revision:saved.revision,pageErrors:errors,dataRoot:data}));
}finally{await application.close();}
