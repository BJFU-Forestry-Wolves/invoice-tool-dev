import assert from 'node:assert/strict';
import test from 'node:test';
import {generateKeyPairSync,createHash,sign} from 'node:crypto';
import {createServer} from 'node:http';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import downloader from '../desktop/gpu-download.cjs';
import manager from '../desktop/gpu-manager.cjs';

const asset=Buffer.alloc(256,13);
const sha=createHash('sha256').update(asset).digest('hex');
const part={name:'gpu-test.part000',bytes:asset.length,sha256:sha};
function release(){

 const pair=generateKeyPairSync('ed25519');
 const payload=Buffer.from(JSON.stringify({schema:1,version:'paddle-3.2.0-cu126-v1',arch:'win32-x64',
  protocol:1,cuda:12060,minimumCapability:75,minimumMemory:4*1024**3,archiveBytes:256,
  installedBytes:512,sha256:sha,indexSha256:sha,parts:[part]}));
 const envelope={payload:payload.toString('base64'),signature:sign(null,payload,pair.privateKey).toString('base64')};
 return {envelope,key:pair.publicKey};
}

test('signed manifest authenticates every part and compatibility requirement',()=>{
 const {envelope,key}=release();
 assert.equal(downloader.signedManifest(JSON.stringify(envelope),key).parts[0].name,part.name);
 envelope.signature=Buffer.alloc(64).toString('base64');
 assert.throws(()=>downloader.signedManifest(JSON.stringify(envelope),key),/GPU_SIGNATURE/);
});

test('mirror configuration is bounded and accepts only explicit HTTPS paths',()=>{
 const base='https://downloads.example.net/invoice';
 assert.deepEqual(downloader.trustedMirrors([base,base+'/',downloader.official]),[base+'/']);
 const authenticated=new URL(base); authenticated.username='synthetic';
 for(const value of ['http://downloads.example.net/', authenticated.href,
  'https://downloads.example.net:8443/', 'https://downloads.example.net/a?token=x',
  'https://downloads.example.net/a#part', 'https://downloads.example.net/a/../',
  'https://downloads.example.net/%2f', 'https://127.0.0.1/', 'https://some.localhost/']){
  assert.throws(()=>downloader.trustedMirrors([value]),/GPU_SOURCE/,value);
 }
 assert.throws(()=>downloader.trustedMirrors(Array.from({length:9},()=>base)),/GPU_SOURCE/);
});

test('official transport failure can use a signed mirror without widening redirects',async t=>{
 const {envelope,key}=release();
 const [mirror]=downloader.trustedMirrors(['https://downloads.example.net/invoice']);
 let mirrorMode='good';
 const seen=[];
 t.mock.method(globalThis,'fetch',async url=>{
  seen.push(url.href);
  if(url.hostname==='github.com')return new Response(null,{status:503});
  if(mirrorMode==='escaped')return new Response(null,{status:302,headers:{location:'https://downloads.example.net/other/gpu-manifest.json'}});
  if(mirrorMode==='cross-origin')return new Response(null,{status:302,headers:{location:'https://other.example.net/invoice/gpu-manifest.json'}});
  const signed=mirrorMode==='unsigned'?{...envelope,signature:Buffer.alloc(64).toString('base64')}:envelope;
  return new Response(JSON.stringify(signed));
 });
 const signal=new AbortController().signal;
 const sources=[downloader.official,mirror];
 const selected=await downloader.remoteRelease(sources,key,signal);
 assert.equal(selected.source,mirror);
 assert.equal(selected.manifest.parts[0].sha256,sha);
 assert.deepEqual(seen,sources.map(source=>source+'gpu-manifest.json'));
 mirrorMode='unsigned';
 await assert.rejects(downloader.remoteRelease(sources,key,signal),/GPU_SIGNATURE/);
 for(const mode of ['escaped','cross-origin']){
  seen.length=0;mirrorMode=mode;
  await assert.rejects(downloader.remoteRelease(sources,key,signal),/GPU_SOURCE/);
  assert.equal(seen.length,2,'redirect must be rejected before contacting its target');
 }
});

test('part failover still authenticates using the selected release manifest',async t=>{
 const [mirror]=downloader.trustedMirrors(['https://downloads.example.net/invoice']);
 const sources=[downloader.official,mirror];
 const seen=[];
 let corrupt=false;
 t.mock.method(globalThis,'fetch',async url=>{
  seen.push(url.href);
  if(url.hostname==='github.com')return new Response(null,{status:404});
  return new Response(corrupt?Buffer.alloc(asset.length):asset);
 });
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-mirror-'));
 const file=path.join(dir,part.name);
 const signal=new AbortController().signal;
 await downloader.downloadReleasePart(sources,part,file,signal,()=>{});
 assert.deepEqual(await fs.readFile(file),asset);
 assert.deepEqual(seen,sources.map(source=>source+part.name));
 await fs.unlink(file);
 seen.length=0;corrupt=true;
 await assert.rejects(downloader.downloadReleasePart([mirror,downloader.official],part,file,signal,()=>{}),/GPU_DIGEST/);
 assert.deepEqual(seen,[mirror+part.name]);
});

test('resume checks Content-Range and verifies the complete hash',async()=>{
 let expectedRange;
 const server=createServer((req,res)=>{
  expectedRange=req.headers.range;
  res.writeHead(206,{'Content-Range':'bytes 73-255/256'}).end(asset.subarray(73));
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-range-'));
 const file=path.join(dir,part.name);
 try {
  await fs.writeFile(file,asset.subarray(0,73));
  await downloader.downloadPart('http://127.0.0.1:'+server.address().port+'/',part,file,new AbortController().signal,()=>{});
  assert.equal(expectedRange,'bytes=73-');
  assert.deepEqual(await fs.readFile(file),asset);
 } finally { await new Promise(resolve=>server.close(resolve)); }
});

test('selection requires driver capability and prefers free memory or the chosen UUID',()=>{
 const devices=[{uuid:'GPU-11111111-1111-1111-1111-111111111111',free:4e9,memory:8e9,capability:89},
 {uuid:'GPU-22222222-2222-2222-2222-222222222222',free:7e9,memory:8e9,capability:86}];
 assert.equal(manager.compatible({cuda:11000,devices},null),null);
 assert.equal(manager.compatible({cuda:12060,devices},null),devices[1]);
 assert.equal(manager.compatible({cuda:12060,devices},null,devices[0].uuid),devices[0]);
});
