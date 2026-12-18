// Actual first-run download through the delivered interface; no model injection.
import {_electron as electron} from 'playwright';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import assert from 'node:assert/strict';
if(process.env.INVOICE_EMBEDDED_ACCEPTANCE==='1'){
 await import('./electron-embedded-acceptance.mjs');
}else{
const root=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-first-run-'));
const env={...process.env,INVOICE_DATA_ROOT:root};delete env.ELECTRON_RUN_AS_NODE;delete env.INVOICE_BENCHMARK;delete env.INVOICE_MODELS_DIR;
const options={args:process.env.INVOICE_PACKAGED_EXE?[]:['.'],env};
if(process.env.INVOICE_PACKAGED_EXE)options.executablePath=process.env.INVOICE_PACKAGED_EXE;
let app;
const connect=async()=>{app=await electron.launch(options);const page=await app.firstWindow();await page.getByRole('button',{name:'一键获取模型',exact:true}).waitFor();return page;};
try{
 let page=await connect();const errors=[];page.on('pageerror',e=>errors.push(e.message));
 assert.equal(await page.getByRole('button',{name:'扫描识别',exact:true}).isDisabled(),true);
 await page.getByRole('button',{name:'一键获取模型',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('.model-panel')?.textContent.includes('模型已就绪（校验通过）'),{},{timeout:240000});
 const config=await page.evaluate(()=>window.desktop.connection());
 const call=async(url,options={})=>{const r=await fetch(config.base+url,{...options,headers:{Authorization:'Bearer '+config.token,'Content-Type':'application/json',...options.headers}});assert.ok(r.ok,await r.clone().text());return r.json();};
 assert.equal((await call('/api/v1/workspaces')).length,0,'Model installation must not create a business workspace');
 const status=await call('/api/v1/models');assert.equal(status.ready,true);assert.equal(path.resolve(status.directory),path.join(root,'models'));
 await page.getByRole('button',{name:'＋ 新建工作区',exact:true}).click();
 await page.getByLabel('工作区名称',{exact:true}).fill('First run synthetic');
 await page.getByRole('button',{name:'创建工作区',exact:true}).click();
 const fixture=JSON.parse(await fs.readFile('validation-local/ocr-smoke.json','utf8'));assert.equal(fixture.synthetic,true);
 await page.locator('input[type=file][multiple]').first().setInputFiles(path.join(fixture.root,'input','synthetic-invoice.png'));
 await page.waitForFunction(()=>document.querySelector('input[aria-label="输入目录"]')!==null);
 await page.waitForTimeout(300);
 await page.getByRole('button',{name:'扫描识别',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('scan · running'),{},{timeout:30000});
 await page.evaluate(()=>{window.__frames=[];let last=0;const tick=now=>{if(last)window.__frames.push(now-last);last=now;window.__raf=requestAnimationFrame(tick);};window.__raf=requestAnimationFrame(tick);});
 await app.evaluate(async({BrowserWindow})=>{const window=BrowserWindow.getAllWindows()[0];for(let i=0;i<45;i++){window.setBounds({width:1100+i*4,height:820+i});await new Promise(resolve=>setTimeout(resolve,33));}window.maximize();await new Promise(resolve=>setTimeout(resolve,100));window.unmaximize();});
 const frames=await page.evaluate(()=>{cancelAnimationFrame(window.__raf);return window.__frames;});const frameP95=[...frames].sort((a,b)=>a-b)[Math.floor(frames.length*.95)];assert.ok(frameP95<40,`Renderer callback p95 ${frameP95}`);
 await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('scan · completed'),{},{timeout:90000});
 await page.locator('[data-row]').first().dblclick();
 await page.getByLabel('票面商品',{exact:true}).fill('打印纸');
 await page.getByRole('button',{name:'保存字段修正',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('edit · completed'),{},{timeout:30000});
 await page.getByRole('dialog').getByRole('button',{name:'关闭',exact:true}).click();
 await page.getByRole('button',{name:'确认所选',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('confirm · completed'),{},{timeout:30000});
 const output=path.join(root,'exports');await fs.mkdir(output);
 await app.evaluate(({dialog},destination)=>{dialog.showOpenDialog=async()=>({canceled:false,filePaths:[destination]});},output);
 await page.getByRole('button',{name:'自动关联并一键导出',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('.task-status')?.textContent.includes('organize · completed'),{},{timeout:30000});
 await page.screenshot({path:'validation-local/legacy-first-run.png',fullPage:true});
 assert.deepEqual(errors,[]);await app.close();app=null;
 page=await connect();await page.waitForFunction(()=>document.querySelector('.model-panel')?.textContent.includes('模型已就绪（校验通过）'),{},{timeout:30000});
 await fs.writeFile('validation-local/first-launch.json',JSON.stringify({passed:true,packaged:!!process.env.INVOICE_PACKAGED_EXE,downloadedWithoutModelInjection:true,restartReady:true,frameP95,root},null,2));
 console.log('First-run download, CPU OCR, edit, confirm, export and restart passed.');
}finally{await app?.close();}

}
