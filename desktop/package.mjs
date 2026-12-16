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
await fs.cp('desktop',path.join(stage,'desktop'),{recursive:true});
await fs.writeFile(path.join(stage,'desktop','gpu-mirrors.json'),JSON.stringify(mirrors));
await fs.cp('dist/web',path.join(stage,'dist/web'),{recursive:true});
const original=JSON.parse(await fs.readFile('package.json','utf8'));
await fs.writeFile(path.join(stage,'package.json'),JSON.stringify({name:original.name,version:original.version,main:'desktop/main.cjs',author:'Invoice Tool',description:'Invoice Workbench'},null,2));
const extraResource=['dist/platform_backend'];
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
const result=await packager({dir:stage,name:'InvoicePlatformSpike',platform:'win32',arch:'x64',out:process.env.INVOICE_PACKAGE_OUT||'dist/electron',
    overwrite:false,asar:true,ignore: /^\/model-resource(?:\/|$)/,extraResource,electronVersion:original.devDependencies.electron,
    electronZipDir:process.env.INVOICE_ELECTRON_ZIP_DIR,
    download:{mirrorOptions:{mirror:process.env.ELECTRON_MIRROR||'https://github.com/electron/electron/releases/download/'}}});
console.log(result.join('\n'));
if(!result.length)throw new Error('Distribution already exists; set INVOICE_PACKAGE_OUT to a fresh output directory');
