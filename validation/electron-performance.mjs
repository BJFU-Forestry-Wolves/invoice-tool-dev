import { _electron as electron } from 'playwright';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';
const profile=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-electron-test-'));
const env={...process.env,INVOICE_BENCHMARK:'1'};delete env.ELECTRON_RUN_AS_NODE;
const application=await electron.launch({args:['.',`--user-data-dir=${profile}`],env});
const results=[];
const percentile=(values,p)=>[...values].sort((a,b)=>a-b)[Math.min(values.length-1,Math.floor(values.length*p))]??0;
try{
 const page=await application.firstWindow();await page.waitForSelector('[data-row]');
 for(const count of ['0','1000','10000']){
  await page.getByLabel('测试数据').selectOption(count);
  await page.waitForTimeout(250);
  await page.evaluate(()=>window.benchmark.reset());
  const duration=await application.evaluate(async({BrowserWindow})=>{
   const window=BrowserWindow.getAllWindows()[0];const start=performance.now();
   for(let i=0;i<60;i++){window.setBounds({width:1100+(i%30)*9,height:760+(i%20)*5});await new Promise(r=>setTimeout(r,33));}
   window.maximize();await new Promise(r=>setTimeout(r,100));window.unmaximize();return performance.now()-start;
  });
  if(count!=='0'){
   for(let i=0;i<12;i++)await page.locator('[data-row]').nth(i%4).click();
   await page.locator('.viewport').evaluate(node=>{node.scrollTop=20000});
   await page.waitForTimeout(100);
   assert.ok(await page.locator('[data-row]').count()<60,'virtual list rendered too many rows');
   await page.getByRole('button',{name:'模拟识别',exact:true}).click();
   await application.evaluate(async({BrowserWindow})=>{const w=BrowserWindow.getAllWindows()[0];for(let i=0;i<20;i++){w.setBounds({width:1200+i*3,height:850+i});await new Promise(r=>setTimeout(r,33));}});
  }
  await page.waitForTimeout(100);
  const sample=await page.evaluate(()=>({frames:window.benchmark.frames,interactions:window.benchmark.interactions}));
  const result={count:+count,durationMs:duration,frameP95:percentile(sample.frames,.95),maxFrame:Math.max(...sample.frames),clickP95:percentile(sample.interactions,.95),samples:sample.frames.length};
  results.push(result);
  assert.ok(result.samples>30,'not enough frames to evaluate');
  assert.ok(result.frameP95<40,`frame p95 over budget: ${JSON.stringify(result)}`);
  assert.ok(result.clickP95<100,'interaction p95 over budget');
 }
 const separator=page.getByRole('separator');const box=await separator.boundingBox();
 await page.mouse.move(box.x+3,box.y+30);await page.mouse.down();await page.mouse.move(box.x-100,box.y+30,{steps:20});await page.mouse.up();
 const metrics=await application.evaluate(({app})=>app.getAppMetrics().map(p=>({type:p.type,cpu:p.cpu.percentCPUUsage,memory:p.memory})));
 await fs.mkdir('validation-local',{recursive:true});
 await fs.writeFile('validation-local/electron-performance.json',JSON.stringify({created:new Date().toISOString(),platform:process.platform,results,metrics,limitations:'Programmatic window resize and renderer timing; manual drag and real OCR not accepted.'},null,2));
 await page.screenshot({path:'validation-local/electron-preview.png'});
 console.log(JSON.stringify({results,metrics},null,2));
}finally{await application.close();}
