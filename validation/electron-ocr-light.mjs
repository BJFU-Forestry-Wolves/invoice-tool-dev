// Compare the raw pages in two actual packaged backends using the same isolated synthetic inputs.
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {_electron as electron} from 'playwright';


const candidateDevice=process.env.INVOICE_OCR_CANDIDATE_DEVICE??'cpu';
const configuredTolerance=process.env.INVOICE_OCR_CONFIDENCE_TOLERANCE;
assert.ok(configuredTolerance===undefined||Number(configuredTolerance)===1e-5,
 'INVOICE_OCR_CONFIDENCE_TOLERANCE must be unset (strict) or 1e-5');
const tolerance=configuredTolerance===undefined?0:1e-5;

// Compare only finite numbers under the exact key "confidence" with tolerance.
// Missing fields, types, array ordering, geometry and every other value must match.
function compareTree(before,after,limit){
 const comparison={exact:JSON.stringify(before)===JSON.stringify(after),withinTolerance:true,
  maxConfidenceDifference:0,confidenceDifferences:0,mismatchCount:0,mismatchPaths:[]};
 function mismatch(location){
  comparison.withinTolerance=false;
  comparison.mismatchCount++;
  if(comparison.mismatchPaths.length<10)comparison.mismatchPaths.push(location.join('.')||'(root)');
 }
 function visit(left,right,location){
  const key=location.at(-1);
  if(key==='confidence'&&Number.isFinite(left)&&Number.isFinite(right)){
   const difference=Math.abs(left-right);
   comparison.maxConfidenceDifference=Math.max(comparison.maxConfidenceDifference,difference);
   if(difference>0)comparison.confidenceDifferences++;
   if(difference>limit)mismatch(location);
   return;
  }
  if(Object.is(left,right))return;
  if(!left||!right||typeof left!=='object'||typeof right!=='object'||Array.isArray(left)!==Array.isArray(right)){
   mismatch(location);
   return;
  }
  const leftKeys=Object.keys(left),rightKeys=Object.keys(right);
  if(JSON.stringify(leftKeys)!==JSON.stringify(rightKeys))mismatch(location);
  for(const name of leftKeys)if(Object.hasOwn(right,name))visit(left[name],right[name],[...location,name]);
 }
 visit(before,after,[]);
 return comparison;
}

function pageCoverage(run,truth){
 const files=run.files??{};
 const names=Object.keys(truth);
 const expectedPages=names.reduce((count,name)=>count+truth[name].pages,0);
 const pages=names.reduce((count,name)=>count+(files[name]?.pages?.length??0),0);
 const invalidFiles=names.filter(name=>{
  const file=files[name];
  const expected=truth[name].pages;
  return file?.status!=='OCR_SUCCEEDED'||!Array.isArray(file.pages)||file.pages.length!==expected||
   file.pages.some((page,index)=>page.page_index!==index||!Array.isArray(page.blocks)||!page.blocks.length||
    page.blocks.some(block=>!Number.isFinite(block.confidence)||typeof block.text!=='string'||typeof block.normalized_text!=='string'||!Array.isArray(block.polygon)))||
   run.marks?.[name]?.pages!==expected;
 });
 const complete=expectedPages===12&&pages===expectedPages&&invalidFiles.length===0&&Object.keys(files).length===names.length;
 return {expectedPages,pages,complete,invalidFiles};
}

function historicalPdfTarget(run){
 const page=run.files?.['10-multi-page.pdf']?.pages?.[0];
 const block=page?.blocks?.[3];
 if(!block)return null;
 const text=String(block.text).replace(/\s/g,'');
 return {pageIndex:page.page_index,blockNumber:4,recognizedText:block.text,polygon:block.polygon,
  pageSize:page.page_size,containsTargetRow:['办公用品','合计金额','123.45'].every(token=>text.includes(token))};
}

function compareResults(results,limit){
 const {baseline,candidate,truth}=results;
 const missingSections=[];
 for(const [label,run] of Object.entries({baseline,candidate})){
  for(const key of ['files','summaries','exports','marks']){
   if(!run?.[key]||typeof run[key]!=='object')missingSections.push(label+'.'+key);
  }
  if(!Array.isArray(run?.summaries?.documents)||!Array.isArray(run?.summaries?.groups))missingSections.push(label+'.summaries');
  if(!Object.keys(run?.exports??{}).length)missingSections.push(label+'.exports');
 }
 if(missingSections.length)return {accepted:false,missingSections};
 const raw=compareTree(baseline.files,candidate.files,limit);
 const business=compareTree(baseline.summaries,candidate.summaries,limit);
 const exportExact=JSON.stringify(baseline.exports)===JSON.stringify(candidate.exports);
 const truthEqual=JSON.stringify(baseline.marks)===JSON.stringify(candidate.marks);
 const coverage={baseline:pageCoverage(baseline,truth),candidate:pageCoverage(candidate,truth)};
 const pdfTarget={baseline:historicalPdfTarget(baseline),candidate:historicalPdfTarget(candidate)};
 const maxConfidenceDifference=Math.max(raw.maxConfidenceDifference,business.maxConfidenceDifference);
 const numericComparison=limit===0?raw.exact&&business.exact:raw.withinTolerance&&business.withinTolerance;
 const accepted=numericComparison&&exportExact&&truthEqual&&coverage.baseline.complete&&coverage.candidate.complete;
 return {rawExact:raw.exact,businessExact:business.exact,exportExact,truthEqual,
  confidenceTolerance:limit,maxConfidenceDifference,rawComparison:raw,businessComparison:business,
  pageCoverage:coverage,historicalPdfTarget:pdfTarget,accepted};
}

function selfTest(){
 const original={pages:[{blocks:[{confidence:.95,text:'合成数据',polygon:[[1,2],[3,4]]}]}]};
 const modify=change=>{const copy=structuredClone(original);change(copy.pages[0].blocks[0]);return copy;};
 const slightlyDifferent=modify(block=>{block.confidence+=5e-6;});
 assert.equal(compareTree(original,slightlyDifferent,0).withinTolerance,false);
 const tolerated=compareTree(original,slightlyDifferent,1e-5);
 assert.equal(tolerated.exact,false);
 assert.equal(tolerated.withinTolerance,true);
 assert.ok(Math.abs(tolerated.maxConfidenceDifference-5e-6)<1e-12);
 for(const different of [
  modify(block=>{block.confidence+=2e-5;}),
  modify(block=>{delete block.confidence;}),
  modify(block=>{block.confidence=String(block.confidence);}),
  modify(block=>{block.confidence=null;}),
  modify(block=>{block.text='不同';}),
  modify(block=>{block.polygon[0][0]+=.000001;}),
  modify(block=>{block.additional=true;}),
  {pages:[{blocks:[]}]},
 ])assert.equal(compareTree(original,different,1e-5).withinTolerance,false);
 const missingFixture={files:{},marks:{}};
 assert.equal(pageCoverage(missingFixture,{'synthetic.pdf':{pages:12}}).complete,false);
 assert.equal(compareResults({baseline:{},candidate:{},truth:{}},1e-5).accepted,false);
 console.log('Offline strict, confidence tolerance, missing fields, types, geometry and coverage checks passed.');
}

if(process.argv[2]==='--self-test'){
 selfTest();
}else if(process.argv[2]==='--compare-recorded'){
 const recordedPaths=process.argv.slice(3);
 assert.ok(recordedPaths.length,'usage: node validation/electron-ocr-light.mjs --compare-recorded RESULT.json ...');
 let accepted=true;
 for(const recordedPath of recordedPaths){
  const recorded=JSON.parse(await fs.readFile(recordedPath,'utf8'));
  const comparison=compareResults(recorded,tolerance);
  accepted&&=comparison.accepted;
  console.log(JSON.stringify({recordedPath,...comparison}));
 }
 assert.ok(accepted,'One or more recorded OCR comparisons differ');
}else{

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

async function exercise(exe,tag,device='cpu'){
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
  assert.ok(models.devices?.some(item=>item.id===device&&item.available),'Requested device unavailable: '+device);
  const scan=await task('scan',{device,force:true});
  assert.equal(scan.progress.new_ocr,Object.keys(truth).length);
  const raw=python('cache',path.join(runtime,'workspaces',created.id,'cache.sqlite3'));
  const files=Object.fromEntries(Object.entries(truth).map(([name,item])=>[name,raw[item.sha256]??null]));
  const payload=await (await call(workspace+'/export-workspace')).json();
  const summaries=fields(payload);
  const cache=await task('scan',{device,force:false});
  assert.equal(cache.progress.new_ocr,0);
  const output=await task('report',{device});
  const report=await call(workspace+'/downloads/'+output.result.download);
  const outputZip=path.join(parent,tag+'-report.zip');
  await fs.writeFile(outputZip,Buffer.from(await report.arrayBuffer()));
  const exports=python('export',outputZip);
  const marks=Object.fromEntries(Object.entries(truth).map(([name,item])=>{
   const text=files[name]?.pages.flatMap(page=>page.blocks.map(block=>block.text)).join('').replace(/[\s,]/g,'')??'';
   return [name,{pages:files[name]?.pages.length??0,missing:item.tokens.filter(token=>!text.includes(token))}];
  }));
  return {startupMs,requestedDevice:device,scan,cache,exports,files,summaries,marks};
 } finally { await app.close(); }
}

results.baseline??=await exercise(before,'baseline');
await fs.writeFile(out,JSON.stringify(results,null,2));
results.candidate=await exercise(after,'candidate',candidateDevice);
Object.assign(results,compareResults(results,tolerance));
await fs.writeFile(out,JSON.stringify(results,null,2));
assert.ok(results.accepted,'Packaged OCR outputs differ');
console.log(JSON.stringify({rawExact:results.rawExact,businessExact:results.businessExact,exportExact:results.exportExact,
 truthEqual:results.truthEqual,confidenceTolerance:results.confidenceTolerance,maxConfidenceDifference:results.maxConfidenceDifference,
 rawComparison:results.rawComparison,businessComparison:results.businessComparison,pageCoverage:results.pageCoverage,
 pages:results.pageCoverage.candidate.pages,accepted:results.accepted}));
}
