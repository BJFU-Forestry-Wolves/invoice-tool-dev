// Real packaged RC2 updater integration. All mutable artifacts live under one unique TEMP directory.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {createHash} from 'node:crypto';
import {createRequire} from 'node:module';
import {_electron as electron} from 'playwright';
import deltaModule from '../desktop/update-delta.cjs';

const require=createRequire(import.meta.url);
const asar=require('@electron/asar');
const {inventory,buildId,verifyManifest}=deltaModule;
const run=promisify(execFile);
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const args=process.argv.slice(2);
assert.ok(args.every(arg=>arg==='--installed'),'usage: node validation/update-packaged.mjs [--installed]');
const installed=args.includes('--installed');
const current='0.2.10',next='0.2.11';
const signingKey=process.env.INVOICE_TEST_UPDATE_KEY;
assert.ok(signingKey,'INVOICE_TEST_UPDATE_KEY must hold the path of the dedicated test signing key');
const packaged=path.resolve(process.env.INVOICE_UPDATE_APP_DIR||'dist/electron-0.2.10-rc2/app/InvoicePlatformSpike-win32-x64');
assert.ok((await fs.stat(packaged)).isDirectory(),'RC2 packaged app does not exist');
const tmp=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-rc2-update-'));
assert.equal(path.dirname(path.resolve(tmp)),path.resolve(os.tmpdir()));
const source=path.join(tmp,'source-app'),target=path.join(tmp,'target-app');
const extraction=path.join(tmp,'target-asar'),release=path.join(tmp,'release'),data=path.join(tmp,'runtime');
const exe=path.join(source,'InvoicePlatformSpike.exe');
const reportFile=path.join(tmp,'report.json');
const result={synthetic:true,installed,tmp,source,target,stages:{}};
let app;
async function checkpoint(name,value){
 result.stages[name]=value;
 await fs.writeFile(reportFile,JSON.stringify(result,null,2));
 console.log(name+' '+JSON.stringify(value));
}
async function getTransaction(){
 const names=await fs.readdir(tmp,{withFileTypes:true});
 const matches=names.filter(item=>item.isDirectory()&&/^\.invoice-update-[0-9a-f]{32}$/.test(item.name));
 assert.ok(matches.length<=1,'Expected at most one updater transaction');
 return matches[0]&&path.join(tmp,matches[0].name);
}
async function waitForResult(){
 const end=Date.now()+210000;
 let transaction;
 while(Date.now()<end){
  transaction=await getTransaction();
  if(transaction){
   const terminal=await fs.readFile(path.join(transaction,'result.txt'),'utf8').catch(error=>{
    if(error.code!=='ENOENT')throw error;
    return null;
   });
   if(terminal!==null){
    const state=JSON.parse(await fs.readFile(path.join(transaction,'state.json'),'utf8'));
    return {transaction,terminal:terminal.trim(),state};
   }
  }
  await sleep(250);
 }
 const state=transaction?await fs.readFile(path.join(transaction,'state.json'),'utf8').catch(()=>null):null;
 throw Error('Updater did not produce a terminal result: '+JSON.stringify({transaction,state}));
}
async function waitForChildExit(pid){
 if(!Number.isSafeInteger(pid)||pid<=0)return;
 const end=Date.now()+30000;
 while(Date.now()<end){
  try{process.kill(pid,0);}
  catch(error){if(error.code==='ESRCH')return;throw error;}
  await sleep(250);
 }
 throw Error('Synthetic updated application did not exit after successful handoff');
}
async function stopOwnedRollbackProcess(){
 // A failed transaction may relaunch the test's old EXE. Stop only the exact
 // temporary executable path, never a process selected by its name alone.
 const script="Get-CimInstance Win32_Process -Filter \"Name='InvoicePlatformSpike.exe'\" | Where-Object { $_.ExecutablePath -and [IO.Path]::GetFullPath($_.ExecutablePath) -eq $env:INVOICE_OWNED_TEST_EXE } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }";
 await run('powershell.exe',['-NoProfile','-NonInteractive','-Command',script],{
  windowsHide:true,timeout:20000,env:{...process.env,INVOICE_OWNED_TEST_EXE:exe}
 });
}
async function waitForState(page,predicate,timeout=120000){
 const end=Date.now()+timeout;
 let state;
 while(Date.now()<end){
  state=await page.evaluate(()=>window.desktop.updates.getState());
  if(predicate(state))return state;
  if(state.phase==='error')throw Error('Update service error: '+String(state.error));
  await sleep(150);
 }
 throw Error('Timed out waiting for update service state: '+JSON.stringify(state));
}
try{
 await fs.cp(packaged,source,{recursive:true,force:false,errorOnExist:true});
 await fs.cp(packaged,target,{recursive:true,force:false,errorOnExist:true});
 const marker='.invoice-electron-install',uninstaller='卸载工作台.exe';
 let installHashes=null;
 if(installed){
  // This is a simulated install, not a registered Windows installation.
  await fs.writeFile(path.join(source,marker),'InvoicePlatformWorkbench',{flag:'wx'});
  const isolatedUninstaller=process.env.INVOICE_TEST_UNINSTALLER;
  if(isolatedUninstaller)await fs.copyFile(isolatedUninstaller,path.join(source,uninstaller));
  else await fs.writeFile(path.join(source,uninstaller),'Synthetic uninstall payload, never executed',{flag:'wx'});
  installHashes=Object.fromEntries(await Promise.all([marker,uninstaller].map(async name=>[
   name,hash(await fs.readFile(path.join(source,name)))
  ])));
 }
 const asarFile=path.join(target,'resources','app.asar');
 asar.extractAll(asarFile,extraction);
 const packageFile=path.join(extraction,'package.json');
 const pkg=JSON.parse(await fs.readFile(packageFile,'utf8'));
 assert.equal(pkg.version,current);
 pkg.version=next;
 await fs.writeFile(packageFile,JSON.stringify(pkg,null,2)+'\n');
 const mainFile=path.resolve(extraction,pkg.main);
 assert.ok(mainFile.startsWith(path.resolve(extraction)+path.sep),'Invalid packaged main path');
 // This only changes the temporary 0.2.11 target. The old RC2 remains byte-for-byte
 // intact, and the new process exits after the native updater writes its success.
 await fs.appendFile(mainFile,[
  '',
  ';(() => {',
  "  const updateNonce=app.commandLine.getSwitchValue('invoice-update-ready');",
  '  if(!/^[0-9a-f]{32}$/.test(updateNonce))return;',
  "  const updateFs=require('node:fs');",
  "  const updateResult=require('node:path').join(require('node:path').dirname(process.execPath),'..','.invoice-update-'+updateNonce,'result.txt');",
  '  const updateDeadline=Date.now()+180000;',
  '  const updateTimer=setInterval(()=>{',
  "    let terminal='';try{terminal=updateFs.readFileSync(updateResult,'utf8').trim();}catch{}",
  "    if(terminal==='ok'||terminal.startsWith('error:')||Date.now()>updateDeadline){clearInterval(updateTimer);app.quit();}",
  '  },200);',
  '})();',
  ''
 ].join('\n'));
 const repacked=path.join(tmp,'target-app.asar');
 await asar.createPackage(extraction,repacked);
 await fs.copyFile(repacked,asarFile);
 const before=await inventory(source),expected=await inventory(target);
 const beforeBuild=buildId(before),expectedBuild=buildId(expected);
 assert.notEqual(beforeBuild,expectedBuild);
 await checkpoint('fixtures',{beforeBuild,expectedBuild,oldFiles:before.length,newFiles:expected.length,installHashes});
 // The signing key path is passed only to the dedicated builder. It is never read
 // by this test, included in report data, or printed on builder failure.
 try{
  await run(process.execPath,['scripts/build_update.mjs','build','--version',next,'--app-dir',target,
   '--old',current+'='+source,'--private-key',signingKey,'--out-dir',release,'--notes','Synthetic RC2 upgrade'],
   {cwd:process.cwd(),windowsHide:true,timeout:900000,maxBuffer:4*1024*1024});
 }catch(error){throw Error('Local test release builder failed (exit '+String(error.code??'unknown')+')');}
 const raw=await fs.readFile(path.join(release,'update-manifest.json'));
 const signature=await fs.readFile(path.join(release,'update-manifest.sig'));
 const publicKey=asar.extractFile(path.join(source,'resources','app.asar'),'desktop/update-public.pem');
 const manifest=verifyManifest(raw,signature,publicKey);
 assert.equal(manifest.version,next);
 assert.equal(manifest.buildId,expectedBuild);
 assert.deepEqual(manifest.files,expected);
 const delta=manifest.deltas.find(item=>item.fromVersion===current);
 assert.ok(delta&&delta.fromBuild===beforeBuild);
 assert.equal(delta.sha256,hash(await fs.readFile(path.join(release,delta.name))));
 assert.ok(delta.size<=manifest.fullSize*.7);
 await checkpoint('release',{version:manifest.version,deltaSize:delta.size,fullSize:manifest.fullSize,deltaSha256:delta.sha256});
 const env={...process.env,INVOICE_DATA_ROOT:data};
 for(const key of Object.keys(env))
  if(/^(PYTHON|VIRTUAL_ENV|CONDA|CUDA|ELECTRON_|INVOICE_(?!DATA_ROOT))/i.test(key))delete env[key];
 env.Path=env.PATH=process.env.SystemRoot+'\\System32;'+process.env.SystemRoot;
 app=await electron.launch({executablePath:exe,args:[],env,cwd:tmp});
 const page=await app.firstWindow();
 await page.waitForFunction(()=>document.querySelector('.model-panel')?.textContent.includes('模型已就绪（校验通过）'),null,{timeout:90000});
 // Native localhost backend calls continue through the original fetch. Every
 // nonlocal request is intercepted; only the three fixed local release assets
 // and synthetic GitHub releases response are allowed.
 await app.evaluate((_electron,fixture)=>{
  const fileSystem=process.getBuiltinModule('node:fs/promises');
  const paths=process.getBuiltinModule('node:path');
  const originalFetch=globalThis.fetch;
  const list='https://api.github.com/repos/BJFU-Forestry-Wolves/invoice-tool-dev/releases?per_page=100';
  const prefix='https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/electron-v'+fixture.next+'/';
  const files=new Map([
   [prefix+'update-manifest.json','update-manifest.json'],
   [prefix+'update-manifest.sig','update-manifest.sig'],
   [prefix+fixture.deltaName,fixture.deltaName]
  ]);
  globalThis.__updateTestRequests=[];
  globalThis.fetch=async (input,options={})=>{
   const href=typeof input==='string'?input:(input.url||input.href);
   const url=new URL(href);
   if(url.protocol==='http:'&&['127.0.0.1','localhost','[::1]'].includes(url.hostname))return originalFetch(input,options);
   if(options.signal?.aborted)throw options.signal.reason;
   globalThis.__updateTestRequests.push(url.href);
   if(url.href===list)return new Response(JSON.stringify([{tag_name:'electron-v'+fixture.next,draft:false,prerelease:false}]),{
    headers:{'content-type':'application/json'}
   });
   const filename=files.get(url.href);
   if(!filename)throw Error('Unexpected network request rejected in synthetic updater test');
   const bytes=await fileSystem.readFile(paths.join(fixture.release,filename));
   const range=new Headers(options.headers).get('range');
   if(range){
    const match=/^bytes=(\d+)-$/.exec(range);
    if(!match||Number(match[1])>=bytes.length)return new Response(null,{status:416});
    const offset=Number(match[1]);
    return new Response(bytes.subarray(offset),{status:206,headers:{
     'content-range':'bytes '+offset+'-'+(bytes.length-1)+'/'+bytes.length,'content-length':String(bytes.length-offset)
    }});
   }
   return new Response(bytes,{headers:{'content-length':String(bytes.length)}});
  };
 },{next,release,deltaName:delta.name});
 const initial=await page.evaluate(()=>window.desktop.updates.getState());
 assert.equal(initial.current,current);
 assert.equal(initial.installed,installed);
 assert.equal(initial.policy,'undecided');
 assert.deepEqual(await app.evaluate(()=>globalThis.__updateTestRequests),[]);
 const checked=await page.evaluate(()=>window.desktop.updates.check());
 assert.equal(checked.phase,'available',JSON.stringify(checked));
 assert.equal(checked.version,next);
 assert.equal(checked.size,delta.size);
 const download=await page.evaluate(()=>window.desktop.updates.download());
 assert.ok(['downloading','ready'].includes(download.phase),JSON.stringify(download));
 const ready=await waitForState(page,state=>state.phase==='ready');
 assert.equal(ready.received,delta.size);
 const requests=await app.evaluate(()=>globalThis.__updateTestRequests);
 assert.equal(requests.length,4);
 await checkpoint('download',{allRequestsMocked:true,requestCount:requests.length,received:ready.received,ready:ready.phase});
 // The install IPC may return just before the old application closes, or the
 // renderer may disappear before a reply. The native terminal result is the
 // authoritative success condition.
 const closed=app.waitForEvent('close',{timeout:210000});
 closed.catch(()=>{});
 const install=page.evaluate(()=>window.desktop.updates.install()).catch(error=>({rendererClosed:String(error.message)}));
 const outcome=await Promise.race([closed.then(()=>({closed:true})),install]);
 if(outcome.phase==='error')throw Error('Install rejected: '+String(outcome.error));
 await closed;
 app=null;
 const terminal=await waitForResult();
 assert.equal(terminal.terminal,'ok',JSON.stringify(terminal.state));
 assert.equal(terminal.state.phase,'completed');
 assert.equal(terminal.state.outcome,'ok');
 assert.equal(terminal.state.version,next);
 assert.equal(terminal.state.installed,installed);
 // No matching real Windows registry entry is created by this synthetic test.
 assert.equal(terminal.state.registryUpdated,false);
 await waitForChildExit(terminal.state.childPid);
 const finalFiles=await inventory(source),backupFiles=await inventory(path.join(terminal.transaction,'backup'));
 assert.deepEqual(finalFiles,expected,'Updated root inventory must match the signed target exactly');
 assert.deepEqual(backupFiles,before,'Backup inventory must match the original packaged root exactly');
 assert.equal(buildId(finalFiles),manifest.buildId);
 if(installed){
  for(const [name,digest] of Object.entries(installHashes)){
   assert.equal(hash(await fs.readFile(path.join(source,name))),digest);
   assert.equal(hash(await fs.readFile(path.join(terminal.transaction,'backup',name))),digest);
  }
 }
 await checkpoint('installed',{transaction:terminal.transaction,state:terminal.state,
  targetBuild:buildId(finalFiles),backupBuild:buildId(backupFiles),
  targetFiles:finalFiles.length,backupFiles:backupFiles.length,installFilesPreserved:installed});
 result.passed=true;
 await fs.writeFile(reportFile,JSON.stringify(result,null,2));
 console.log('Real packaged synthetic update passed: '+reportFile);
}catch(error){
 result.error=String(error?.stack||error);
 await fs.writeFile(reportFile,JSON.stringify(result,null,2));
 console.log('Real packaged synthetic update failed: '+reportFile);
 throw error;
}finally{
 if(app)await app.close().catch(()=>{});
 if(!result.passed)await stopOwnedRollbackProcess().catch(()=>{});
}
