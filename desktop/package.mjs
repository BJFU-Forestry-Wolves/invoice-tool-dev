import {packager} from '@electron/packager';
import path from 'node:path';
import fs from 'node:fs/promises';
// Construct an allow-listed staging app. Never package the checkout, local files,
// virtual environment, models, source invoices, caches or development records.
const stage=path.resolve('build/electron-stage');
await fs.mkdir(stage,{recursive:true});
await fs.cp('desktop',path.join(stage,'desktop'),{recursive:true});
await fs.cp('dist/web',path.join(stage,'dist/web'),{recursive:true});
const original=JSON.parse(await fs.readFile('package.json','utf8'));
await fs.writeFile(path.join(stage,'package.json'),JSON.stringify({name:original.name,version:original.version,main:'desktop/main.cjs',author:'Invoice Tool',description:'Invoice platform migration validation'},null,2));
const result=await packager({dir:stage,name:'InvoicePlatformSpike',platform:'win32',arch:'x64',out:process.env.INVOICE_PACKAGE_OUT||'dist/electron',
    overwrite:false,asar:true,extraResource:['dist/platform_backend'],electronVersion:original.devDependencies.electron,
    download:{mirrorOptions:{mirror:process.env.ELECTRON_MIRROR||'https://github.com/electron/electron/releases/download/'}}});
console.log(result.join('\n'));
if(!result.length)throw new Error('Distribution already exists; set INVOICE_PACKAGE_OUT to a fresh output directory');
