import fs from 'node:fs/promises';
import {createReadStream, createWriteStream} from 'node:fs';
import {generateKeyPairSync, createPublicKey, sign} from 'node:crypto';
import {pipeline} from 'node:stream/promises';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {createRequire} from 'node:module';

const require = createRequire(import.meta.url);
const {digest, signedManifest} = require('../desktop/gpu-download.cjs');
const [command, keyFile, first, second] = process.argv.slice(2);
if (command === 'keygen') {
  const pair = generateKeyPairSync('ed25519');
  await fs.writeFile(keyFile,pair.privateKey.export({type:'pkcs8',format:'pem'}),{flag:'wx',mode:0o600});
} else if (command === 'package' && second) {
  const root=path.resolve(first), output=path.resolve(second);
  await fs.mkdir(output);
  const archive=path.join(output,'runtime.zip');
  const python=path.resolve('.platform-venv/Scripts/python.exe');
  const info=JSON.parse(execFileSync(python,['-c',
`import sys,zipfile,hashlib,json
from pathlib import Path
root,output=map(Path,sys.argv[1:])
index={}
for file in sorted(root.rglob('*')):
 if file.is_file() and file.name!='runtime-files.json':
  with file.open('rb') as stream: sha=hashlib.file_digest(stream,'sha256').hexdigest()
  index[file.relative_to(root).as_posix()]={'bytes':file.stat().st_size,'sha256':sha}
(root/'runtime-files.json').write_text(json.dumps(index,separators=(',',':')),encoding='utf8')
with zipfile.ZipFile(output,'x',zipfile.ZIP_DEFLATED,compresslevel=1) as archive:
 for file in sorted(root.rglob('*')):
  if file.is_file(): archive.write(file,file.relative_to(root).as_posix())
 print(json.dumps({'installedBytes':sum(item.file_size for item in archive.infolist())}))
`,root,archive],{encoding:'utf8'}));
  const archiveBytes=(await fs.stat(archive)).size;
  const chunkSize=1024**3;
  const parts=[];
  for (let start=0;start<archiveBytes;start+=chunkSize) {
    const end=Math.min(start+chunkSize,archiveBytes)-1;
    const name='gpu-paddle-cu126-v1.part'+String(parts.length).padStart(3,'0');
    const target=path.join(output,name);
    await pipeline(createReadStream(archive,{start,end}),createWriteStream(target,{flags:'wx'}));
    parts.push({name,bytes:end-start+1,sha256:await digest(target)});
  }
  const payload=Buffer.from(JSON.stringify({
    schema:1,version:'paddle-3.2.0-cu126-v1',arch:'win32-x64',protocol:1,cuda:12060,
    minimumCapability:75,minimumMemory:4*1024**3,archiveBytes,installedBytes:info.installedBytes,
    sha256:await digest(archive),indexSha256:await digest(path.join(root,'runtime-files.json')),parts,
  }));
  const privateKey=await fs.readFile(keyFile);
  const publicKey=createPublicKey(privateKey).export({type:'spki',format:'pem'});
  const envelope=JSON.stringify({payload:payload.toString('base64'),signature:sign(null,payload,privateKey).toString('base64')});
  signedManifest(envelope,publicKey);
  await fs.writeFile(path.join(output,'gpu-manifest.json'),envelope,{flag:'wx'});
  await fs.writeFile(path.join(output,'public.pem'),publicKey,{flag:'wx'});
  await fs.unlink(archive);
  console.log(JSON.stringify({archiveBytes,installedBytes:info.installedBytes,parts:parts.length}));
} else {
  throw new Error('Usage: keygen <private.pem> | package <private.pem> <runtime folder> <new output folder>');
}
