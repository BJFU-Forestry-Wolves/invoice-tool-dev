// Compare the raw pages in two actual packaged backends using the same isolated synthetic inputs.
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {_electron as electron} from 'playwright';

const [before,after,out,prior]=process.argv.slice(2);
assert.ok(before&&after&&out,'usage: node validation/electron-ocr-light.mjs BASELINE CANDIDATE RESULT.json');
const parent=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-ocr-028-'));
const fixtures=path.join(parent,'synthetic');
function python(mode,file) {
 const result=spawnSync(path.resolve('.platform-venv/Scripts/python.exe'),['-B','validation/ocr-light-fixtures.py',mode,file],{encoding:'utf8',maxBuffer:16*1024*1024});
 if(result.status!==0)throw new Error(result.stderr||String(result.error));
 return JSON.parse(result.stdout);
}
const truth=python('create',fixtures);
const results={truth};
if(prior){
 const recorded=JSON.parse(await fs.readFile(prior,'utf8'));
 assert.deepEqual(recorded.truth,truth,'Baseline fixture bytes must match');
 results.baseline=recorded.baseline;
 assert.ok(results.baseline?.files,'Expected an actual completed baseline run');
}
await fs.writeFile(out,JSON.stringify(results,null,2));

function fields(payload){
 const indices=new Map(payload.documents.map(doc=>[doc.file_id,doc.file_hash]));
 return {
  documents:payload.documents.map(({file_hash,detected,overrides,kind,excluded,reviewed,active})=>
    ({file_hash,detected,overrides,kind,excluded,reviewed,active})).sort((a,b)=>a.file_hash.localeCompare(b.file_hash)),
  groups:(payload.groups??[]).map(g=>({
    files:(g.file_ids??g.document_ids??[]).map(id=>indices.get(id)).sort(),status:g.status,
    invoice:indices.get(g.invoice_id), orders:(g.order_ids??[]).map(id=>indices.get(id)).sort()
  })),
 };
}

async function exercise(exe,tag){
 const runtime=path.join(parent,tag);
 const env={...process.env,INVOICE_DATA_ROOT:runtime};
 for(const name of ['ELECTRON_RUN_AS_NODE','INVOICE_BENCHMARK','INVOICE_MODELS_DIR','INVOICE_GPU_RUNTIME_ROOT','INVOICE_GPU_TEST_SOURCE'])delete env[name];
 const started=performance.now();
 const app=await electron.launch({executablePath:path.resolve(exe),args:[],env});
 try {
  const window=await app.firstWindow();
  await window.getByRole('button',{name:'扫描识别',exact:true}).waitFor({timeout:90000});
  const local=await window.evaluate(()=>globalThis.desktop.connection());
  const startupMs=performance.now()-started;
  const call=async(route,opts={})=>{
   const response=await fetch(local.base+'/api/v1'+route,{...opts,headers:{Authorization:'Bearer '+local.token,...opts.headers}});
   if(!response.ok)throw new Error(await response.text());
   return response;
  };
  const post=async(route,value)=>(await call(route,{method:'POST',body:JSON.stringify(value),headers:{'Content-Type':'application/json'}})).json();
  const created=await post('/workspaces',{name:'合成精度对照'});
  const workspace='/workspaces/'+created.id;
  const upload=new FormData();upload.set('revision','0');
  for(const name of Object.keys(truth))upload.append('files',new Blob([await fs.readFile(path.join(fixtures,name))]),name);
  await call(workspace+'/files',{method:'POST',body:upload});
  async function task(operation,args){
   const revision=(await (await call(workspace)).json()).revision;
   const start=performance.now();
   const job=await post(workspace+'/tasks',{operation,revision,args,request_key:tag+'-'+operation+'-'+revision});
   const until=Date.now()+600000;
   while(Date.now()<until){
    const state=await (await call('/tasks/'+job.id)).json();
    if(!['queued','running'].includes(state.status)){
     assert.equal(state.status,'completed',JSON.stringify(state.error));
     return {elapsedMs:performance.now()-start,progress:state.progress,result:state.result};
    }
    await new Promise(r=>setTimeout(r,100));
   }
   throw new Error('Timed out: '+operation);
  }
  const models=(await (await call('/models')).json());
  assert.ok(models.ready);
  const scan=await task('scan',{device:'cpu',force:true});
  assert.equal(scan.progress.new_ocr,Object.keys(truth).length);
  const raw=python('cache',path.join(runtime,'workspaces',created.id,'cache.sqlite3'));
  const files=Object.fromEntries(Object.entries(truth).map(([name,item])=>[name,raw[item.sha256]??null]));
  const payload=await (await call(workspace+'/export-workspace')).json();
  const summaries=fields(payload);
  const cache=await task('scan',{device:'cpu',force:false});
  assert.equal(cache.progress.new_ocr,0);
  const output=await task('report',{device:'cpu'});
  const report=await call(workspace+'/downloads/'+output.result.download);
  const outputZip=path.join(parent,tag+'-report.zip');
  await fs.writeFile(outputZip,Buffer.from(await report.arrayBuffer()));
  const exports=python('export',outputZip);
  const marks=Object.fromEntries(Object.entries(truth).map(([name,item])=>{
   const text=files[name]?.pages.flatMap(page=>page.blocks.map(block=>block.text)).join('').replace(/[\s,]/g,'')??'';
   return [name,{pages:files[name]?.pages.length??0,missing:item.tokens.filter(token=>!text.includes(token))}];
  }));
  return {startupMs,scan,cache,exports,files,summaries,marks};
 } finally { await app.close(); }
}

results.baseline??=await exercise(before,'baseline');
await fs.writeFile(out,JSON.stringify(results,null,2));
results.candidate=await exercise(after,'candidate');
results.rawExact=JSON.stringify(results.baseline.files)===JSON.stringify(results.candidate.files);
results.businessExact=JSON.stringify(results.baseline.summaries)===JSON.stringify(results.candidate.summaries);
results.exportExact=JSON.stringify(results.baseline.exports)===JSON.stringify(results.candidate.exports);
results.truthEqual=JSON.stringify(results.baseline.marks)===JSON.stringify(results.candidate.marks);
await fs.writeFile(out,JSON.stringify(results,null,2));
assert.ok(results.rawExact&&results.businessExact&&results.exportExact&&results.truthEqual,'Packaged OCR outputs differ');
console.log(JSON.stringify({rawExact:results.rawExact,businessExact:results.businessExact,exportExact:results.exportExact,truthEqual:results.truthEqual,pages:Object.values(results.candidate.marks).reduce((n,row)=>n+row.pages,0)}));
