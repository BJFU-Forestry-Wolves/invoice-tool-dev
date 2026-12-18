import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash,generateKeyPairSync,randomBytes,sign} from 'node:crypto';
import {gzipSync,gunzipSync} from 'node:zlib';
import deltaModule from '../desktop/update-delta.cjs';

const {BLOCK_SIZE,inventory,buildId,makeDelta,rebuild,verifyManifest}=deltaModule;
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');

async function fixture(t){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-delta-unit-'));
 t.after(async()=>{
  assert.equal(path.dirname(path.resolve(root)),path.resolve(os.tmpdir()));
  assert.ok(path.basename(root).startsWith('invoice-delta-unit-'));
  await fs.rm(root,{recursive:true,force:true});
 });
 const oldRoot=path.join(root,'old'),newRoot=path.join(root,'new'),stage=path.join(root,'stage');
 await fs.mkdir(oldRoot);await fs.mkdir(newRoot);await fs.mkdir(stage);
 const write=async(dir,name,bytes)=>{
  const file=path.join(dir,name);
  await fs.mkdir(path.dirname(file),{recursive:true});
  await fs.writeFile(file,bytes);
 };
 const original=randomBytes(3*BLOCK_SIZE+17);
 const changed=Buffer.from(original);
 randomBytes(BLOCK_SIZE).copy(changed,BLOCK_SIZE);
 await write(oldRoot,'resources/model.bin',original);
 await write(oldRoot,'assets/old-name.bin',randomBytes(BLOCK_SIZE+3));
 await write(oldRoot,'obsolete.txt','remove me');
 await write(oldRoot,'.invoice-electron-install','old metadata');
 await write(oldRoot,'卸载工作台.exe','old uninstaller');
 await write(newRoot,'resources/model.bin',changed);
 await write(newRoot,'assets/新名称.bin',await fs.readFile(path.join(oldRoot,'assets/old-name.bin')));
 await write(newRoot,'assets/empty.bin',Buffer.alloc(0));
 await write(newRoot,'readme.txt','new release');
 await write(newRoot,'.invoice-electron-install','new metadata');
 await write(newRoot,'卸载工作台.exe','new uninstaller');
 const oldFiles=await inventory(oldRoot),files=await inventory(newRoot);
 const version='0.2.11',fromVersion='0.2.10';
 const name='delta-'+fromVersion+'-to-'+version+'.bin',deltaFile=path.join(root,name);
 const delta={fromVersion,name,...await makeDelta(oldRoot,newRoot,deltaFile)};
 const manifest={schemaVersion:1,version,platform:'win32-x64',buildId:buildId(files),files,
  notes:'synthetic release',fullSize:files.reduce((sum,file)=>sum+file.size,0),deltas:[delta]};
 const {privateKey,publicKey}=generateKeyPairSync('ed25519');
 const publicKeyPem=publicKey.export({type:'spki',format:'pem'});
 const signed=value=>{
  const raw=Buffer.from(JSON.stringify(value));
  return {raw,signature:sign(null,raw,privateKey)};
 };
 const authenticated=value=>{const {raw,signature}=signed(value);return verifyManifest(raw,signature,publicKeyPem);};
 return {root,oldRoot,newRoot,stage,oldFiles,files,deltaFile,delta,manifest,signed,authenticated,publicKeyPem,write};
}

test('inventory, matching blocks, moved files, empty files and deletion reconstruct exactly',async t=>{
 const f=await fixture(t);
 assert.deepEqual(f.oldFiles.map(x=>x.path),['assets/old-name.bin','obsolete.txt','resources/model.bin']);
 assert.deepEqual(f.files.map(x=>x.path),['assets/empty.bin','assets/新名称.bin','readme.txt','resources/model.bin']);
 assert.equal(f.delta.fromBuild,buildId(f.oldFiles));
 const bytes=await fs.readFile(f.deltaFile);
 assert.equal(f.delta.sha256,hash(bytes));
 assert.equal(f.delta.size,bytes.length);
 assert.ok(bytes.length<f.manifest.fullSize/2,'unchanged incompressible blocks should be reused');
 const rebuilt=await rebuild(f.oldRoot,f.stage,f.deltaFile,f.authenticated(f.manifest),f.delta);
 assert.equal(rebuilt.buildId,f.manifest.buildId);
 assert.deepEqual(rebuilt.files,f.files);
 assert.deepEqual(await inventory(f.stage),await inventory(f.newRoot));
 assert.deepEqual(await inventory(f.oldRoot),f.oldFiles,'baseline must remain byte-identical');
 for(const file of f.files)assert.deepEqual(await fs.readFile(path.join(f.stage,file.path)),await fs.readFile(path.join(f.newRoot,file.path)));
 await assert.rejects(fs.stat(path.join(f.stage,'obsolete.txt')),error=>error.code==='ENOENT');
});

test('signed manifests reject altered bytes, signatures, keys and unsafe signed metadata',async t=>{
 const f=await fixture(t);
 const {raw,signature}=f.signed(f.manifest);
 assert.deepEqual(verifyManifest(raw,signature,f.publicKeyPem),f.manifest);
 const altered=Buffer.from(raw);altered[10]^=1;
 assert.throws(()=>verifyManifest(altered,signature,f.publicKeyPem));
 assert.throws(()=>verifyManifest(raw,Buffer.alloc(64),f.publicKeyPem));
 assert.throws(()=>verifyManifest(raw,Buffer.alloc(63),f.publicKeyPem));
 const wrongKey=generateKeyPairSync('ed25519').publicKey.export({type:'spki',format:'pem'});
 assert.throws(()=>verifyManifest(raw,signature,wrongKey));
 const invalid=change=>{const value=structuredClone(f.manifest);change(value);return value;};
 for(const change of [
  value=>{value.platform='linux-x64';},
  value=>{value.buildId='0'.repeat(64);},
  value=>{value.deltas[0].name='../escape.bin';},
  value=>{value.deltas.push({...value.deltas[0]});},
  value=>{value.files.reverse();value.buildId=buildId(value.files);},
 ])assert.throws(()=>f.authenticated(invalid(change)));
 for(const unsafe of ['../escape','/absolute','C:/escape','dir\\escape','dir//bad','dir/../bad','dir/file:stream','CON.txt','folder. /file','NUL','dir/a.','dir/a ']){
  const value=invalid(manifest=>{manifest.files[0].path=unsafe;manifest.files.sort((a,b)=>a.path<b.path?-1:a.path>b.path?1:0);manifest.buildId=buildId(manifest.files);});
  assert.throws(()=>f.authenticated(value),undefined,unsafe);
 }
 for(const paths of [['A.txt','a.txt'],['a','a/b']]){
  const value=invalid(manifest=>{
   manifest.files=paths.map(name=>({path:name,size:0,sha256:hash(Buffer.alloc(0))}));
   manifest.buildId=buildId(manifest.files);
  });
  assert.throws(()=>f.authenticated(value));
 }
});

test('rebuild rejects modified baseline, tampered package, nonempty and overlapping staging',async t=>{
 const f=await fixture(t);
 const manifest=f.authenticated(f.manifest);
 const untouched=await fs.readFile(f.deltaFile);
 const damaged=Buffer.from(untouched);damaged[damaged.length-1]^=1;
 await fs.writeFile(f.deltaFile,damaged);
 await assert.rejects(rebuild(f.oldRoot,f.stage,f.deltaFile,manifest,f.delta),/SHA-256/);
 assert.deepEqual(await fs.readdir(f.stage),[]);
 await fs.writeFile(f.deltaFile,untouched);
 await fs.writeFile(path.join(f.oldRoot,'foreign.txt'),'unexpected');
 await assert.rejects(rebuild(f.oldRoot,f.stage,f.deltaFile,manifest,f.delta),/Baseline verification/);
 await fs.unlink(path.join(f.oldRoot,'foreign.txt'));
 await fs.writeFile(path.join(f.stage,'sentinel.txt'),'keep');
 await assert.rejects(rebuild(f.oldRoot,f.stage,f.deltaFile,manifest,f.delta),/not empty/);
 assert.equal(await fs.readFile(path.join(f.stage,'sentinel.txt'),'utf8'),'keep');
 await assert.rejects(rebuild(f.oldRoot,f.oldRoot,f.deltaFile,manifest,f.delta),/non-overlapping/);
 assert.deepEqual(await inventory(f.oldRoot),f.oldFiles);
});

test('authenticated malformed delta stream is rejected and partial stage cleaned',async t=>{
 const f=await fixture(t);
 const bytes=await fs.readFile(f.deltaFile);
 const records=gunzipSync(bytes.subarray(82));
 records[records.length-1]=0x7f;
 const malformed=Buffer.concat([bytes.subarray(0,82),gzipSync(records)]);
 await fs.writeFile(f.deltaFile,malformed);
 const delta={...f.delta,size:malformed.length,sha256:hash(malformed)};
 const manifest=f.authenticated({...f.manifest,deltas:[delta]});
 await assert.rejects(rebuild(f.oldRoot,f.stage,f.deltaFile,manifest,delta));
 assert.deepEqual(await fs.readdir(f.stage),[]);
 assert.deepEqual(await inventory(f.oldRoot),f.oldFiles);
});

test('inventory and staging reject directory junctions without changing targets',async t=>{
 const f=await fixture(t);
 const outside=path.join(f.root,'outside');
 await fs.mkdir(outside);
 await fs.writeFile(path.join(outside,'sentinel.txt'),'protected target');
 const link=path.join(f.oldRoot,'junction');
 await fs.symlink(outside,link,process.platform==='win32'?'junction':'dir');
 await assert.rejects(inventory(f.oldRoot),/symlink|reparse/i);
 await fs.unlink(link);
 const stageLink=path.join(f.root,'linked-stage');
 await fs.symlink(outside,stageLink,process.platform==='win32'?'junction':'dir');
 await assert.rejects(rebuild(f.oldRoot,stageLink,f.deltaFile,f.authenticated(f.manifest),f.delta),/real directory/);
 assert.equal(await fs.readFile(path.join(outside,'sentinel.txt'),'utf8'),'protected target');
});
