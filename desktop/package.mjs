import {packager} from '@electron/packager';
import path from 'node:path';
import fs from 'node:fs/promises';
import {createHash} from 'node:crypto';
async function digest(file){return createHash('sha256').update(await fs.readFile(file)).digest('hex');}
const build = path.resolve('build');
await fs.mkdir(build,{recursive:true});
const stage=await fs.mkdtemp(path.join(build,'electron-stage-'));
await fs.cp('desktop',path.join(stage,'desktop'),{recursive:true,filter:file=>!['package.mjs','gpu-manager.cjs','gpu-download.cjs'].includes(path.basename(file))&&!file.endsWith('.d.mts')});

const original=JSON.parse(await fs.readFile('package.json','utf8'));
await fs.writeFile(path.join(stage,'package.json'),JSON.stringify({name:original.name,version:original.version,main:'desktop/main.cjs',author:'Invoice Tool',description:'Invoice Workbench'},null,2));
const backend = path.resolve(process.env.INVOICE_BACKEND_DIST || 'dist/platform_backend');
if (path.basename(backend)!=='platform_backend') throw new Error('Backend directory must be named platform_backend');
for (const file of ['platform_backend.exe','_internal/dist/web/index.html','_internal/onnxruntime/capi/DirectML.dll','_internal/cv2/cv2.pyd','_internal/pypdfium2_raw/pdfium.dll']) {
  await fs.access(path.join(backend,file));
}
const extraResource=[backend,path.resolve('THIRD_PARTY_NOTICES.md'),path.resolve('LICENSE')];
// Only the public verification key is staged. RC fixtures and releases use distinct keys.
const publicKey = process.env.INVOICE_UPDATE_PUBLIC_KEY;
if (!publicKey) throw Error('Set INVOICE_UPDATE_PUBLIC_KEY to an Ed25519 public PEM outside the app folder');
const {createPublicKey} = await import('node:crypto');
const pem = await fs.readFile(publicKey,'utf8');
if (!pem.startsWith('-----BEGIN PUBLIC KEY-----') || createPublicKey(pem).asymmetricKeyType !== 'ed25519')
  throw Error('Expected an Ed25519 public key');
await fs.writeFile(path.join(stage,'desktop','update-public.pem'),
  createPublicKey(pem).export({type:'spki',format:'pem'}));
const {execFileSync} = await import('node:child_process');
const helper = path.join(stage,'model-resource','Updater.exe');
await fs.mkdir(path.dirname(helper),{recursive:true});
execFileSync(path.join(process.env.SystemRoot,'Microsoft.NET','Framework64','v4.0.30319','csc.exe'),
  ['/nologo','/target:winexe','/optimize+','/r:System.Web.Extensions.dll','/out:'+helper,path.resolve('scripts/electron_updater.cs')],
  {stdio:'inherit',windowsHide:true});
extraResource.push(helper);
for(const name of await fs.readdir(backend,{recursive:true})){
  if(/^(?:libpaddle|nvcuda|cudart|cublas|cudnn|cufft|curand|cusolver|cusparse|nvrtc|onnxruntime_providers_cuda)/i.test(path.basename(name))){
    throw Error('Unexpected legacy runtime library: '+name);
  }
}
const modelFolder=path.resolve(process.env.INVOICE_EMBEDDED_MODELS||'build/directml-029/converted-paddle311');
const receipt=path.join(modelFolder,'conversion.json');
const verified=path.join(stage,'model-resource','ocr-models');
if(await digest(receipt)!==(await fs.readFile('models/onnx-receipt.txt','utf8')).trim()) throw Error('Invalid ONNX receipt');
const spec=JSON.parse(await fs.readFile(receipt,'utf8'));
if(spec.source_manifest!==await digest('models/manifest.json')) throw Error('Unexpected model manifest');
await fs.mkdir(verified,{recursive:true});
await fs.copyFile(receipt,path.join(verified,'conversion.json'));
for(const model of Object.values(spec.models)){
  const target=path.join(verified,model.name);
  await fs.mkdir(target);
  for(const [name,hash] of [['inference.onnx',model.sha256],['inference.yml',model.yaml_sha256]]){
    const file=path.join(modelFolder,model.name,name);
    if(await digest(file)!==hash)throw Error('ONNX model integrity failure');
    await fs.copyFile(file,path.join(target,name));
  }
}
await fs.copyFile(process.env.INVOICE_CALIBRATION||'build/directml-029/cases/02-order.jpg',path.join(verified,'calibration.jpg'));
extraResource.push(verified);
const locales = new Set(['en-US.pak','en-GB.pak','zh-CN.pak','zh-TW.pak']);
async function retainLocales({buildPath}) {
  const dir = path.join(buildPath,'locales');
  for (const name of locales) await fs.access(path.join(dir,name));
  for (const item of await fs.readdir(dir,{withFileTypes:true})) {
    if (item.isFile()&&item.name.endsWith('.pak')&&!locales.has(item.name)) await fs.unlink(path.join(dir,item.name));
  }
  for (const name of ['LICENSE','LICENSES.chromium.html','icudtl.dat','vk_swiftshader.dll','ffmpeg.dll']) {
    await fs.access(path.join(buildPath,name));
  }
}
const result=await packager({dir:stage,name:'InvoicePlatformSpike',platform:'win32',arch:'x64',out:process.env.INVOICE_PACKAGE_OUT||'dist/electron',
    overwrite:false,asar:true,afterExtract:[retainLocales],ignore: /^\/model-resource(?:\/|$)/,extraResource,electronVersion:original.devDependencies.electron,
    electronZipDir:process.env.INVOICE_ELECTRON_ZIP_DIR,
    download:{mirrorOptions:{mirror:process.env.ELECTRON_MIRROR||'https://github.com/electron/electron/releases/download/'}}});
console.log(result.join('\n'));
if(!result.length)throw new Error('Distribution already exists; set INVOICE_PACKAGE_OUT to a fresh output directory');
