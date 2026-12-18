import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash,generateKeyPairSync,sign} from 'node:crypto';
import updater from '../desktop/update-service.cjs';
import deltaModule from '../desktop/update-delta.cjs';

const {createUpdateService}=updater;
const {buildId}=deltaModule;
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const current='0.2.10',target='0.2.11';
const api='https://api.github.com/repos/BJFU-Forestry-Wolves/invoice-tool-dev/releases?per_page=100';
const base='https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev/releases/download/';
const release=(version,fields={})=>({tag_name:'electron-v'+version,draft:false,prerelease:false,...fields});
const jsonResponse=value=>new Response(JSON.stringify(value),{headers:{'content-type':'application/json'}});

async function until(action,predicate,timeout=4000){
 const end=Date.now()+timeout;
 let state;
 do{
  state=await action('getState');
  if(predicate(state))return state;
  await sleep(10);
 }while(Date.now()<end);
 assert.fail('Timed out waiting for update state: '+JSON.stringify(state));
}
function abortable(signal,onAbort=()=>{}){
 return new Promise((resolve,reject)=>{
  const abort=()=>{onAbort();reject(signal.reason||new DOMException('Aborted','AbortError'));};
  if(signal.aborted)abort();
  else signal.addEventListener('abort',abort,{once:true});
 });
}

async function fixture(t){
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-update-unit-'));
 const services=[];
 t.after(async()=>{
  for(const service of services)service.dispose();
  assert.equal(path.dirname(path.resolve(dir)),path.resolve(os.tmpdir()));
  assert.ok(path.basename(dir).startsWith('invoice-update-unit-'));
  await fs.rm(dir,{recursive:true,force:true});
 });
 const {privateKey,publicKey}=generateKeyPairSync('ed25519');
 const publicKeyPem=publicKey.export({type:'spki',format:'pem'});
 const bytes=Buffer.from(Array.from({length:512},(_,index)=>index%251));
 const oldBuild=hash(Buffer.from('synthetic baseline'));
 const seen=[],notifications=[],installed=[],opened=[];
 const f={dir,bytes,oldBuild,seen,notifications,installed,opened,releases:[release(target)],asset:null,badSignature:false};
 f.manifest=(version=target,from=current)=>{
  const files=[{path:'package.bin',size:8192,sha256:hash(Buffer.alloc(8192))}];
  const delta={fromVersion:from,fromBuild:oldBuild,name:'delta-'+from+'-to-'+version+'.bin',
   size:bytes.length,sha256:hash(bytes)};
  const value={schemaVersion:1,version,platform:'win32-x64',buildId:buildId(files),files,notes:'Synthetic '+version,
   fullSize:8192,deltas:[delta]};
  const raw=Buffer.from(JSON.stringify(value));
  return {value,raw,signature:sign(null,raw,privateKey),delta};
 };
 f.releaseData=f.manifest();
 f.fetch=async(url,options)=>{
  const href=String(url),headers=new Headers(options.headers);
  seen.push({href,range:headers.get('range'),signal:options.signal});
  assert.equal(options.method,'GET');
  assert.equal(options.redirect,'manual');
  if(href===api)return jsonResponse(f.releases);
  const prefix=base+'electron-v'+f.releaseData.value.version+'/';
  if(href===prefix+'update-manifest.json')return new Response(f.releaseData.raw);
  if(href===prefix+'update-manifest.sig')return new Response(f.badSignature?Buffer.alloc(64):f.releaseData.signature);
  if(href===prefix+f.releaseData.delta.name){
   if(f.asset)return f.asset(options,headers);
   return new Response(bytes,{headers:{'content-length':String(bytes.length)}});
  }
  assert.fail('Unexpected network request: '+href);
 };
 f.create=options=>{
  const service=createUpdateService({current,installed:true,dir,publicKey:publicKeyPem,buildId:async()=>oldBuild,
   fetchImpl:f.fetch,notify:state=>notifications.push(state),install:async request=>{installed.push(request);},
   openRelease:async version=>{opened.push(version);},delayMs:30,timeoutMs:1000,...options});
  services.push(service);
  return service;
 };
 f.persist=async data=>fs.writeFile(path.join(dir,'update-state.json'),JSON.stringify({schemaVersion:1,policy:'automatic',
  skippedVersion:null,lastCheckedAt:null,...data}));
 f.requests=()=>seen.filter(item=>item.href===api).length;
 f.deltaRequests=()=>seen.filter(item=>item.href.endsWith('.bin'));
 f.finalFile=()=>path.join(dir,f.releaseData.delta.name);
 f.partFile=()=>f.finalFile()+'.part';
 return f;
}

test('no request before consent, repeated ready is one prompt and one automatic check',async t=>{
 const f=await fixture(t);
 const {action}=f.create();
 assert.equal((await action('getState')).policy,'undecided');
 assert.equal((await action('ready')).prompt,'consent');
 await action('ready');await sleep(90);
 assert.equal(f.seen.length,0);
 assert.equal(f.notifications.filter(state=>state.prompt==='consent').length,1);
 await action('dismiss');await action('ready');await sleep(60);
 assert.equal(f.seen.length,0);
 assert.equal((await action('getState')).prompt,null);
 await action('setPolicy','automatic');
 const state=await until(action,s=>s.phase==='available');
 assert.equal(state.version,target);
 assert.equal(state.prompt,'update');
 await action('ready');await action('ready');await sleep(100);
 assert.equal(f.requests(),1);
 assert.equal(f.seen.length,3);
});

test('persisted automatic policy delays exactly one check and never allows automatic traffic',async t=>{
 const f=await fixture(t);
 await f.persist({});
 const service=f.create({delayMs:150});
 await service.action('ready');await service.action('ready');
 assert.equal(f.seen.length,0);
 await until(service.action,state=>state.phase==='available');
 await service.action('ready');await sleep(200);
 assert.equal(f.requests(),1);
 service.dispose();
 const manual=f.create();
 await manual.action('setPolicy','never');
 await manual.action('ready');await sleep(100);
 assert.equal(f.requests(),1);
 const state=await manual.action('check');
 assert.equal(state.phase,'available');
 assert.equal(f.requests(),2);
 assert.equal(state.policy,'never');
});

test('only proper stable newer Electron release selected, equal/older return latest',async t=>{
 const f=await fixture(t);
 f.releases=[release('0.2.99',{draft:true}),release('0.2.98',{prerelease:true}),release('0.2.97-rc.2'),
  release('0.5.0',{tag_name:'v0.5.0'}),release('0.2.09'),release('0.2.9'),release(current),release(target)];
 const {action}=f.create();
 const available=await action('check');
 assert.equal(available.phase,'available');
 assert.equal(available.version,target);
 assert.equal(available.size,f.bytes.length);
 assert.equal(available.notes,'Synthetic '+target);
 assert.ok(f.seen.slice(1).every(item=>item.href.startsWith(base+'electron-v'+target+'/')));
 const count=f.seen.length;
 f.releases=[release(current),release('0.2.9'),release('0.2.99',{draft:true})];
 const latest=await action('check');
 assert.equal(latest.phase,'latest');
 assert.equal(f.seen.length,count+1);
 assert.equal(latest.prompt,null);
});

test('stable version of a release candidate is newer than its RC',async t=>{
 const f=await fixture(t);
 const rc=target+'-rc.2';
 f.releaseData=f.manifest(target,rc);
 const state=await f.create({current:rc}).action('check');
 assert.equal(state.phase,'available');
 assert.equal(state.version,target);
 assert.equal(state.size,f.bytes.length);
});

test('skipped version survives restart, manual check overrides skip, higher version prompts',async t=>{
 const f=await fixture(t);
 const initial=f.create();
 await initial.action('setPolicy','automatic');
 await initial.action('check');
 const skipped=await initial.action('skipVersion',target);
 assert.equal(skipped.skippedVersion,target);
 assert.equal(skipped.prompt,null);
 initial.dispose();
 f.seen.length=0;
 const service=f.create();
 await service.action('ready');
 const state=await until(service.action,s=>s.phase==='idle'&&f.requests()===1&&Boolean(s.lastCheckedAt));
 assert.equal(state.skippedVersion,target);
 assert.equal(f.seen.length,1,'automatic skip must not fetch manifest');
 const manual=await service.action('check');
 assert.equal(manual.phase,'available');
 assert.equal(manual.version,target);
 await service.action('dismiss');
 assert.equal((await service.action('getState')).prompt,null);
 service.dispose();
 f.releaseData=f.manifest('0.2.12');
 f.releases=[release('0.2.12')];
 const next=f.create();await next.action('ready');
 const update=await until(next.action,s=>s.phase==='available');
 assert.equal(update.version,'0.2.12');
 assert.equal(update.skippedVersion,target);
 assert.equal((await next.action('clearSkippedVersion')).skippedVersion,null);
});

test('malformed persisted configuration safely prompts without traffic',async t=>{
 const f=await fixture(t);
 const statePath=path.join(f.dir,'update-state.json');
 await fs.writeFile(statePath,'{"policy":"automatic",');
 const {action}=f.create();
 assert.equal((await action('ready')).prompt,'consent');
 assert.equal((await action('getState')).policy,'undecided');
 await sleep(75);
 assert.equal(f.seen.length,0);
 assert.equal(await fs.readFile(statePath,'utf8'),'{"policy":"automatic",');
 await action('setPolicy','never');
 assert.equal(JSON.parse(await fs.readFile(statePath,'utf8')).policy,'never');
});

test('default update-check timeout is eight seconds and aborts request', {timeout:11000},async t=>{
 const f=await fixture(t);
 let aborted=false;
 const service=f.create({timeoutMs:undefined,fetchImpl:(_url,{signal})=>abortable(signal,()=>{aborted=true;})});
 const start=Date.now();
 const state=await service.action('check');
 const elapsed=Date.now()-start;
 assert.ok(elapsed>=7500&&elapsed<10500,'default timeout elapsed '+elapsed);
 assert.equal(aborted,true);
 assert.equal(state.phase,'error');
 assert.match(state.error,/超时|timeout/i);
});

test('dispose cancels scheduled check and aborts in-flight traffic without state notifications',async t=>{
 const f=await fixture(t);
 await f.persist({});
 const delayed=f.create({delayMs:100});
 await delayed.action('ready');delayed.dispose();
 await sleep(160);
 assert.equal(f.seen.length,0);
 let signal,aborted=false;
 const service=f.create({fetchImpl:(_url,options)=>{
  signal=options.signal;
  return abortable(signal,()=>{aborted=true;});
 }});
 const checking=service.action('check');
 await until(service.action,s=>s.phase==='checking');
 const previous=f.notifications.length;
 service.dispose();
 await checking;
 assert.ok(signal.aborted);
 assert.equal(aborted,true);
 assert.equal(f.notifications.length,previous);
});

test('manifest signature failure or unsafe redirect cannot authorize delta download',async t=>{
 const f=await fixture(t);
 f.badSignature=true;
 const {action}=f.create();
 const available=await action('check');
 assert.equal(available.version,target);
 assert.equal(available.phase,'available');
 assert.equal(available.size,undefined);
 await action('download');
 assert.equal(f.deltaRequests().length,0);
 await action('openRelease');
 assert.deepEqual(f.opened,[target]);
 const urls=[];
 const blocked=f.create({fetchImpl:async url=>{
  urls.push(String(url));
  return new Response(null,{status:302,headers:{location:'https://not-github.example/update'}});
 }});
 assert.equal((await blocked.action('check')).phase,'error');
 assert.deepEqual(urls,[api]);
});

test('baseline mismatch declines delta before package request and offers full release',async t=>{
 const f=await fixture(t);
 const {action}=f.create({buildId:async()=>hash(Buffer.from('modified baseline'))});
 assert.equal((await action('check')).phase,'available');
 const state=await action('download');
 assert.equal(state.phase,'available');
 assert.equal(state.size,undefined);
 assert.match(state.error,/基线|baseline/i);
 assert.equal(f.deltaRequests().length,0);
 await action('openRelease');
 assert.deepEqual(f.opened,[target]);
});

test('cancelled partial download resumes byte-for-byte via Range; verified package installs once',async t=>{
 const f=await fixture(t);
 const split=73;
 f.asset=(options,headers)=>{
  if(!headers.has('range')){
   const stream=new ReadableStream({start(controller){
    controller.enqueue(f.bytes.subarray(0,split));
    options.signal.addEventListener('abort',()=>controller.error(options.signal.reason||new DOMException('Aborted','AbortError')),{once:true});
   }});
   return new Response(stream,{headers:{'content-length':String(f.bytes.length)}});
  }
  assert.equal(headers.get('range'),'bytes='+split+'-');
  return new Response(f.bytes.subarray(split),{status:206,headers:{
   'content-range':'bytes '+split+'-'+(f.bytes.length-1)+'/'+f.bytes.length,
   'content-length':String(f.bytes.length-split)}});
 };
 const {action}=f.create();
 assert.equal((await action('check')).size,f.bytes.length);
 await action('download');
 await until(action,s=>s.phase==='downloading'&&s.received===split);
 const paused=await action('cancel');
 assert.equal(paused.phase,'paused');
 assert.deepEqual(await fs.readFile(f.partFile()),f.bytes.subarray(0,split));
 await action('download');
 const ready=await until(action,s=>s.phase==='ready');
 assert.equal(ready.received,f.bytes.length);
 assert.deepEqual(await fs.readFile(f.finalFile()),f.bytes);
 assert.deepEqual(f.deltaRequests().map(req=>req.range),[null,'bytes='+split+'-']);
 assert.equal(f.installed.length,0);
 await action('install');await action('install');
 assert.equal(f.installed.length,1);
 assert.deepEqual(await fs.readFile(f.installed[0].file),f.bytes);
 assert.deepEqual(f.installed[0].manifest,f.releaseData.value);
 assert.deepEqual(f.installed[0].signature,f.releaseData.signature);
});

test('bad download digest and later verified-file tampering are rejected before install',async t=>{
 const f=await fixture(t);
 f.asset=()=>new Response(Buffer.alloc(f.bytes.length,0x11));
 const {action}=f.create();
 await action('check');await action('download');
 const bad=await until(action,s=>s.phase==='error');
 assert.match(bad.error,/哈希|校验|hash/i);
 await assert.rejects(fs.stat(f.finalFile()),error=>error.code==='ENOENT');
 await assert.rejects(fs.stat(f.partFile()),error=>error.code==='ENOENT');
 await action('install');assert.equal(f.installed.length,0);
 f.asset=null;
 await action('download');await until(action,s=>s.phase==='ready');
 const tampered=Buffer.from(f.bytes);tampered[0]^=1;
 await fs.writeFile(f.finalFile(),tampered);
 const refused=await action('install');
 assert.equal(refused.phase,'error');
 assert.match(refused.error,/校验|hash/i);
 assert.equal(f.installed.length,0);
 await assert.rejects(fs.stat(f.finalFile()),error=>error.code==='ENOENT');
});

test('closing a partial download retains its data; a fresh service rejects bad Content-Range and restarts safely',async t=>{
 const f=await fixture(t);
 const split=91;
 let attempts=0;
 f.asset=(options,headers)=>{
  attempts++;
  if(attempts===1){
   const stream=new ReadableStream({start(controller){
    controller.enqueue(f.bytes.subarray(0,split));
    options.signal.addEventListener('abort',()=>controller.error(options.signal.reason||new DOMException('Aborted','AbortError')),{once:true});
   }});
   return new Response(stream,{headers:{'content-length':String(f.bytes.length)}});
  }
  if(attempts===2){
   assert.equal(headers.get('range'),'bytes='+split+'-');
   const badStart=split+1;
   return new Response(f.bytes.subarray(badStart),{status:206,headers:{
    'content-range':'bytes '+badStart+'-'+(f.bytes.length-1)+'/'+f.bytes.length,
    'content-length':String(f.bytes.length-badStart)}});
  }
  assert.equal(attempts,3);
  assert.equal(headers.get('range'),null);
  return new Response(f.bytes,{headers:{'content-length':String(f.bytes.length)}});
 };
 const first=f.create();
 await first.action('check');await first.action('download');
 await until(first.action,s=>s.phase==='downloading'&&s.received===split);
 const initialRequest=f.deltaRequests()[0];
 first.dispose();
 assert.ok(initialRequest.signal.aborted);
 assert.deepEqual(await fs.readFile(f.partFile()),f.bytes.subarray(0,split));
 // Closing a real app also closes its file handles; let the disposed stream unwind.
 await sleep(30);
 const resumed=f.create();
 await resumed.action('check');await resumed.action('download');
 const ready=await until(resumed.action,s=>s.phase==='ready');
 assert.equal(ready.received,f.bytes.length);
 assert.deepEqual(await fs.readFile(f.finalFile()),f.bytes);
 assert.deepEqual(f.deltaRequests().map(req=>req.range),[null,'bytes='+split+'-',null]);
});
