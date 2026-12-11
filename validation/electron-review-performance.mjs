import {_electron as electron} from 'playwright';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';

const data=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-review-performance-'));
const env={...process.env,INVOICE_DATA_ROOT:data};
delete env.ELECTRON_RUN_AS_NODE;
const executablePath=process.env.INVOICE_PACKAGED_EXE;
assert.ok(executablePath,'Set INVOICE_PACKAGED_EXE to the build being measured.');
const launch=()=>electron.launch({args:[],executablePath,env});
const choice='每次确认时校验整个工作区';
const samples=20;

function pdf(marker,length){
 const stream='%'+ ' '.repeat(length-2)+'\n';
 const objects=[
  '<< /Type /Catalog /Pages 2 0 R >>','<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
  '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 400] /Contents 4 0 R >>',
  '<< /Length '+stream.length+' >>\nstream\n'+stream+'endstream',
 ];
 let result='%PDF-1.4\n% '+marker+'\n';
 const offsets=objects.map((object,i)=>{const offset=result.length;result+=i+1+' 0 obj\n'+object+'\nendobj\n';return offset;});
 return result+'xref\n0 5\n0000000000 65535 f \n'+offsets.map(offset=>String(offset).padStart(10,'0')+' 00000 n \n').join('')+
  'trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n'+result.length+'\n%%EOF\n';
}

async function connect(app){
 const page=await app.firstWindow();
 const selector=page.getByLabel('当前工作区',{exact:true});
 await selector.waitFor();
 const {base,token}=await page.evaluate(()=>window.desktop.connection());
 const call=async (url,options={})=>{
  const response=await fetch(base+url,{...options,headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'}});
  assert.ok(response.ok,url+' '+await response.clone().text());
  return response.json();
 };
 return {page,selector,call};
}

async function openReview(app,page,index){
 const name='synthetic-'+String(index).padStart(3,'0')+'.pdf';
 await page.getByLabel('搜索附件',{exact:true}).fill(name);
 const opened=app.waitForEvent('window');
 await page.locator('[data-row]').filter({hasText:name}).dblclick();
 const review=await opened;
 await review.getByTitle(name).waitFor();
 await review.getByAltText('票据原件预览').waitFor();
 return review;
}

async function confirm(review,fullCheck){
 const button=review.getByRole('button',{name:'确认核验',exact:true});
 const request=review.waitForRequest(r=>r.url().endsWith('/confirm-review'));
 await button.evaluate(element=>{
  element.addEventListener('click',()=>{
   const started=performance.now();
   const observer=new MutationObserver(()=>{
    const visible=[...document.querySelectorAll('[role="status"]')].some(status=>status.textContent==='核验已确认');
    if(visible){window.reviewElapsed=performance.now()-started;observer.disconnect();}
   });
   observer.observe(document.body,{childList:true,subtree:true,characterData:true});
  },{once:true});
 });
 let polls=0;
 review.on('request',r=>{if(r.url().endsWith('/events'))polls++;});
 await button.click();
 assert.equal((await request).postDataJSON().full_source_check,fullCheck);
 await review.waitForFunction(()=>Number.isFinite(window.reviewElapsed));
 assert.equal(polls,0,'Normal confirmation should not poll the task stream.');
 return review.evaluate(()=>window.reviewElapsed);
}

const summarize=times=>{
 const sorted=[...times].sort((a,b)=>a-b);
 const at=p=>Math.round(sorted[Math.ceil(p*sorted.length)-1]);
 return {runs:times.length,p50Ms:at(.5),p95Ms:at(.95),maxMs:at(1)};
};
const closeReview=async review=>{
 const closed=review.waitForEvent('close');
 await review.getByRole('button',{name:'关闭',exact:true}).click();
 await closed;
};

let app=await launch();
const report=[];
try{
 let {page,selector,call}=await connect(app);
 let large;
 for(const [count,fileSize] of [[3,128],[80,2*1024*1024]]){
  const folder=path.join(data,'input-'+count);
  await fs.mkdir(folder);
  const {id}=await call('/api/v1/workspaces',{method:'POST',body:JSON.stringify({name:'Synthetic review '+count})});
  const endpoint='/api/v1/workspaces/'+id;
  const documents=[];
  for(let i=0;i<count;i++){
   const name='synthetic-'+String(i).padStart(3,'0')+'.pdf';
   const bytes=pdf(i,fileSize);
   await fs.writeFile(path.join(folder,name),bytes);
   documents.push({file_id:'DOC-'+i,file_hash:createHash('sha256').update(bytes).digest('hex'),paths:[name],active:true,
    kind:'invoice',detected:{invoice_number:'SYN-'+i,invoice_amount:'12.00',invoice_date:'2026-11-23'}});
  }
  const imported=await call(endpoint+'/local-import',{method:'POST',body:JSON.stringify({revision:0,path:folder})});
  const empty=await call(endpoint+'/export-workspace');
  let revision=imported.revision;
  const timings=[];
  for(let i=0;i<samples;i++){
   const index=i%count;
   if(index===0){
    await call(endpoint+'/import-legacy',{method:'POST',body:JSON.stringify({revision,payload:{...empty,documents}})});
    await page.reload();
    await selector.selectOption(id);
   }
   const review=await openReview(app,page,index);
   assert.equal(await review.getByRole('checkbox',{name:choice,exact:true}).isChecked(),false);
   timings.push(await confirm(review,false));
   await page.locator('[data-row]').getByText('已确认',{exact:true}).waitFor();
   await closeReview(review);
   revision=(await call(endpoint)).revision;
  }
  const result={files:count,...summarize(timings)};
  report.push(result);
  console.log(JSON.stringify(result));
  if(count===80)large={id,endpoint};
 }

 const review=await openReview(app,page,samples);
 await review.getByRole('checkbox',{name:choice,exact:true}).check();
 await review.waitForFunction(label=>[...document.querySelectorAll('label')].find(e=>e.textContent===label)?.querySelector('input')?.disabled===false,choice);
 await closeReview(review);
 await app.close();
 app=await launch();
 ({page,selector,call}=await connect(app));
 assert.equal((await call('/api/v1/preferences/review')).full_source_check,true);
 await selector.selectOption(large.id);
 const fullTimes=[];
 for(let i=samples;i<samples+3;i++){
  const current=await openReview(app,page,i);
  const checkbox=current.getByRole('checkbox',{name:choice,exact:true});
  await current.waitForFunction(label=>[...document.querySelectorAll('label')].find(e=>e.textContent===label)?.querySelector('input')?.checked===true,choice);
  assert.equal(await checkbox.isChecked(),true);
  fullTimes.push(await confirm(current,true));
  await closeReview(current);
 }
 console.log(JSON.stringify({fullCheck:true,files:80,...summarize(fullTimes),preferenceSurvivedRestart:true}));
 for(const row of report)assert.ok(row.p95Ms<=400,JSON.stringify(row));
}finally{
 await app.close();
}
