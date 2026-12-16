import {packager} from '@electron/packager';
import path from 'node:path';
import fs from 'node:fs/promises';
import {createRequire} from 'node:module';

const require = createRequire(import.meta.url);
const {digest,signedManifest,trustedMirrors} = require('./gpu-download.cjs');
const mirrorConfig = process.env.INVOICE_GPU_MIRRORS?.trim();
const mirrors = trustedMirrors(mirrorConfig ? mirrorConfig.split(';').map(value=>value.trim()) : []);
const build = path.resolve('build');
await fs.mkdir(build,{recursive:true});
const stage=await fs.mkdtemp(path.join(build,'electron-stage-'));
await fs.cp('desktop',path.join(stage,'desktop'),{recursive:true,filter:file=>path.basename(file)!=='package.mjs'&&!file.endsWith('.d.mts')});
await fs.writeFile(path.join(stage,'desktop','gpu-mirrors.json'),JSON.stringify(mirrors));
const original=JSON.parse(await fs.readFile('package.json','utf8'));
await fs.writeFile(path.join(stage,'package.json'),JSON.stringify({name:original.name,version:original.version,main:'desktop/main.cjs',author:'Invoice Tool',description:'Invoice Workbench'},null,2));
const backend = path.resolve(process.env.INVOICE_BACKEND_DIST || 'dist/platform_backend');
if (path.basename(backend)!=='platform_backend') throw new Error('Backend directory must be named platform_backend');
for (const file of ['platform_backend.exe','_internal/dist/web/index.html','_internal/paddle/base/libpaddle.pyd',
                    '_internal/paddle/libs/phi.dll','_internal/cv2/cv2.pyd','_internal/pypdfium2_raw/pdfium.dll']) {
  await fs.access(path.join(backend,file));
}
const extraResource=[backend];
const modelFolder=process.env.INVOICE_EMBEDDED_MODELS;
const channel=process.env.INVOICE_GPU_CHANNEL;
const offline=process.env.INVOICE_OFFLINE_GPU;
if (process.env.INVOICE_REQUIRE_MODELS==='1' && !modelFolder) throw new Error('Verified CPU model folder required');
if (modelFolder) {
  if (path.basename(modelFolder)!=='cpu-models') throw new Error('Model resource folder must be named cpu-models');
  const {models}=JSON.parse(await fs.readFile('models/manifest.json','utf8'));
  for (const model of models) {
    const folder=path.join(modelFolder,model.name);
    await fs.access(path.join(folder,'inference.yml'));
    if (await digest(path.join(folder,'inference.json'))!==model.inference_json_sha256 ||
        await digest(path.join(folder,'inference.pdiparams'))!==model.parameters_sha256) throw new Error('Model SHA-256 mismatch');
  }
  const verified=path.join(stage,'model-resource','cpu-models');
  for (const model of models) {
    const target=path.join(verified,model.name);
    await fs.mkdir(target,{recursive:true});
    for (const file of ['inference.json','inference.pdiparams','inference.yml']) {
      await fs.copyFile(path.join(modelFolder,model.name,file),path.join(target,file));
    }
  }
  extraResource.push(verified);
}
if (mirrors.length && !channel) throw new Error('Mirrors require a GPU channel public key');
if (channel) {
  if (path.basename(channel)!=='gpu-channel') throw new Error('GPU trust directory must be named gpu-channel');
  await fs.access(path.join(channel,'public.pem'));
  extraResource.push(channel);
}
if (offline) {
  if (!channel || !modelFolder || path.basename(offline)!=='offline-gpu') throw new Error('Offline pack requires GPU trust and CPU models');
  const manifest=signedManifest(await fs.readFile(path.join(offline,'gpu-manifest.json'),'utf8'),await fs.readFile(path.join(channel,'public.pem')));
  for (const part of manifest.parts) {
    const file=path.join(offline,part.name);
    if ((await fs.stat(file)).size!==part.bytes || await digest(file)!==part.sha256) throw new Error('Offline GPU archive part mismatch');
  }
  extraResource.push(offline);
}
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
