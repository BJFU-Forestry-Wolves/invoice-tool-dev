import {useEffect,useLayoutEffect,useRef,useState} from 'react';
import {json,request,watchTask} from '../api';
import {arrays,errorText,fields} from './useWorkbench';
import {Evidence,FieldEditor,type Draft} from './FieldEditor';
import {Preview} from './Preview';
import {HelpTip} from './HelpTip';

import {ReferenceEditor} from './ReferenceEditor';
import {ReviewVlm,useReviewVlm} from './ReviewVlm';

type DocumentDetail={
 detected:Record<string,unknown>;completion_enabled?:boolean;
 id:string;name:string;kind:string;revision:number;busy:string|null;reviewed:boolean;
 values:Record<string,unknown>;overrides?:Record<string,unknown>;issues:string[];anchors:any[];
};
type ReviewPreference={full_source_check:boolean};
type ReviewTask={id:string;status:string;error?:unknown};
const reviewPreferencePath='/api/v1/preferences/review';

type Props={wid:string;fid:string;onClose:()=>void;onWorkspaceChange?:(wid:string)=>Promise<unknown>;native?:boolean};

function draftFrom(detail:DocumentDetail):Draft{
 const values=Object.fromEntries(Object.keys(fields).map(key=>{
  const value=detail.values[key];
  return [key,Array.isArray(value)?value.join('\n'):String(value??'')];
 }));
 return {...values,restore_reference:"",kind:detail.kind,transaction_time_type:String(detail.values.transaction_time_type??'')};
}

export function ReviewPanel({wid,fid,onClose,onWorkspaceChange,native=false}:Props){
 const endpoint='/api/v1/workspaces/'+encodeURIComponent(wid);
 const documentPath=endpoint+'/documents/'+encodeURIComponent(fid);
 const [detail,setDetail]=useState<DocumentDetail|null>(null);
 const [focus,setFocus]=useState<{index:number}>();
 const [draft,setDraft]=useState<Draft>({});
 const [vlmPage,setVlmPage]=useState(0);
 const vlm=useReviewVlm(native);
 const changeDraft=(next:Draft)=>{vlm.reset();setDraft(next);};
 const changeVlmPage=(page:number)=>{if(page!==vlmPage){vlm.reset();setVlmPage(page);}};
 useLayoutEffect(()=>{vlm.reset();setVlmPage(0);},[documentPath]);
 const [error,setError]=useState(''),[notice,setNotice]=useState('');
 const [working,setWorking]=useState(false),[conflict,setConflict]=useState(false);
 const [fullSourceCheck,setFullSourceCheck]=useState(false);
 const [savingPreference,setSavingPreference]=useState(native);
 const preferenceChange=useRef(false);
 const confirmKey=useRef<{revision:number;fullSourceCheck:boolean;key:string}|null>(null);
 const pending=useRef(false);
 const controller=useRef<AbortController|null>(null);
 const baseline=detail?draftFrom(detail):{};
 const changed=Object.keys(baseline).filter(key=>draft[key]!==baseline[key]);
 const dirty=changed.length>0;
 const load=async(signal?:AbortSignal)=>{
  const next=await request<DocumentDetail>(documentPath,{signal});
  vlm.reset();
  setDetail(next);
  setDraft(draftFrom(next));
  setConflict(false);
 };
 useEffect(()=>{
  const initial=new AbortController();
  load(initial.signal).catch(e=>{if(!initial.signal.aborted)setError(e.message);});
  return()=>{initial.abort();controller.current?.abort();};
 },[documentPath]);
 useEffect(()=>{
  if(!native)return;
  let active=true;
  const apply=(value:ReviewPreference)=>{if(active&&!preferenceChange.current)setFullSourceCheck(value.full_source_check);};
  const channel=new BroadcastChannel('invoice-review-preferences');
  channel.onmessage=event=>apply(event.data);
  request<ReviewPreference>(reviewPreferencePath).then(apply)
   .catch(e=>{if(active)setError(e.message);}).finally(()=>{if(active)setSavingPreference(false);});
  return()=>{active=false;channel.close();};
 },[native]);
 const changeScope=async(checked:boolean)=>{
  if(preferenceChange.current||pending.current)return;
  const previous=fullSourceCheck;
  preferenceChange.current=true;
  setFullSourceCheck(checked);setSavingPreference(true);setError('');
  try{
   const value=await request<ReviewPreference>(reviewPreferencePath,{method:'PUT',body:json({full_source_check:checked})});
   const channel=new BroadcastChannel('invoice-review-preferences');
   channel.postMessage(value);channel.close();
  }catch(e){
   setFullSourceCheck(previous);setError((e as Error).message);
  }finally{
   preferenceChange.current=false;setSavingPreference(false);
  }
 };

 useEffect(()=>{
  if(!native||!dirty)return;
  const prevent=(event:BeforeUnloadEvent)=>event.preventDefault();
  window.addEventListener('beforeunload',prevent);
  return()=>window.removeEventListener('beforeunload',prevent);
 },[native,dirty]);
 const close=()=>{
  if(pending.current)return;
  if(native){onClose();return;}
  if(!working&&(!dirty||window.confirm('放弃未保存的字段修改并关闭？')))onClose();
 };
 useEffect(()=>{
  const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'&&!event.defaultPrevented)close();};
  window.addEventListener('keydown',escape);
  return()=>window.removeEventListener('keydown',escape);
 },[working,dirty,native,onClose]);

 const publish=async()=>{
  if(onWorkspaceChange){await onWorkspaceChange(wid);return;}
  const channel=new BroadcastChannel('invoice-review-'+wid);
  channel.postMessage(null);
  channel.close();
 };
 const submit=async(operation:'edit'|'confirm')=>{
  if(!detail||pending.current||preferenceChange.current||conflict||(operation==='edit'?!dirty:dirty||detail.reviewed))return;
  vlm.reset();
  pending.current=true;
  if(native)window.desktop?.setReviewWorking(true);
  setWorking(true);setError('');setNotice('');
  const abort=new AbortController();
  controller.current=abort;
  let saved=false,taskError='';
  const fastConfirm=native&&operation==='confirm';
  try{
   if(fastConfirm){
    const previous=confirmKey.current;
    const key=previous?.revision===detail.revision&&previous.fullSourceCheck===fullSourceCheck?previous.key:crypto.randomUUID();
    confirmKey.current={revision:detail.revision,fullSourceCheck,key};
    const task=await request<ReviewTask>(documentPath+'/confirm-review',{method:'POST',signal:abort.signal,body:json({
     revision:detail.revision,full_source_check:fullSourceCheck,request_key:key,
    })});
    if(task.status==='running'){
     await watchTask(task.id,async result=>{
      if(result.status==='completed')saved=true;
      else if(!['queued','running'].includes(result.status))taskError=errorText(result.error);
     },abort.signal);
    }else{
     saved=task.status==='completed';
     if(!saved)taskError=errorText(task.error);
    }
    if(abort.signal.aborted)return;
    confirmKey.current=null;
    if(!saved)throw new Error(taskError||'无法读取核验任务结果。');
    setNotice('核验已确认');
    await load(abort.signal);
    return;
   }
   const current=await request<DocumentDetail>(documentPath,{signal:abort.signal});
   if(current.revision!==detail.revision){setConflict(true);throw new Error('工作区已更新。请检查草稿后重新加载附件。');}
   if(current.busy)throw new Error('工作区正在处理其他任务，请稍后重试。');
   const changes:Record<string,unknown>=Object.fromEntries(changed.map(key=>[
    key,arrays.includes(key)?draft[key].split('\n').filter(Boolean):draft[key]
   ]));
   if(draft.restore_reference){
    delete changes.transaction_reference_time;
    delete changes.transaction_time_type;
    changes.restore_reference=true;
   }else if('transaction_reference_time' in changes||'transaction_time_type' in changes){
    changes.transaction_reference_time=draft.transaction_reference_time;
    changes.transaction_time_type=draft.transaction_time_type;
   }
   const task=await request(endpoint+'/tasks',{method:'POST',signal:abort.signal,body:json({
    operation,revision:detail.revision,request_key:crypto.randomUUID(),
    args:{file_ids:[fid],...(operation==='edit'?{changes}:{})}
   })});
   void publish().catch(e=>setError(e.message));
   await watchTask(task.id,async result=>{
    if(result.status==='completed')saved=true;
    else if(!['queued','running'].includes(result.status))taskError=errorText(result.error);
   },abort.signal);
   if(abort.signal.aborted)return;
   if(!saved)throw new Error(taskError||'无法读取核验任务结果。');
   setNotice(operation==='edit'?'字段修正已保存':'核验已确认');
   await load(abort.signal);
  }catch(e){
   if(abort.signal.aborted)return;
   const current=await request<DocumentDetail>(documentPath,{signal:abort.signal}).catch(()=>null);
   if(fastConfirm&&confirmKey.current&&current?.reviewed&&current.revision!==detail.revision){
    confirmKey.current=null;
    setDetail(current);
    setDraft(draftFrom(current));
    setNotice('核验已确认');
   }else{
    if(current&&current.revision!==detail.revision)setConflict(true);
    const message=(e as Error).message;
    setError(saved?'操作已保存，刷新失败：'+message:
     message==='Workspace has an unfinished task'?'工作区正在处理其他任务，请稍后重试。':
     message==='Workspace changed; reload before modifying'?'工作区已更新。请重新加载附件。':message);
   }
  }finally{
   if(native)window.desktop?.setReviewWorking(false);
   if(!abort.signal.aborted){pending.current=false;setWorking(false);void publish().catch(e=>setError(e.message));}
  }
 };
 const reload=async()=>{
  if(dirty&&!window.confirm('重新加载会放弃当前未保存的字段修改。继续？'))return;
  setError('');setNotice('');setWorking(true);
  try{await load();}catch(e){setError((e as Error).message);}finally{setWorking(false);}
 };
 return <>
  <header className="command-bar preview-command"><h2>OCR 核验</h2>{detail&&<span className="review-file" title={detail.name}>{detail.name}</span>}<span className="spacer"/><button disabled={working} onClick={close}>关闭</button></header>
  {error&&<p role="alert" className="error">{error}</p>}
  {detail?<div className="ocr-review-grid"><section className="ocr-review-original" aria-label="原件"><Preview wid={wid} fid={fid} detail={detail} focus={focus} onPageChange={changeVlmPage}/></section>
   <section className="ocr-review-fields" aria-label="核验与修正">
    <h3>识别问题</h3>
    {detail.issues.length?<ul>{detail.issues.map((issue,i)=><li key={i}>{issue}</li>)}</ul>:<p>未发现识别问题。请对照原件核验。</p>}
    <details><summary>字段与证据</summary><Evidence anchors={detail.anchors}/></details>
    {(draft.kind==='order'||draft.kind==='mixed')&&<>
      <ReviewVlm vlm={vlm} draft={draft} setDraft={setDraft} page={vlmPage} revision={detail.revision}
        detected={detail.detected||{}} overrides={detail.overrides||{}} disabled={working||conflict||Boolean(detail.busy)}/>
      <ReferenceEditor draft={draft} setDraft={changeDraft} disabled={working}
      detected={detail.detected||{}} values={detail.values} completion={detail.completion_enabled!==false}
      locate={text=>setFocus({index:Math.max(0,detail.anchors.findIndex(a=>a.message===text||a.sources?.some((s:any)=>s.evidence===text)))})}/></>}
    <FieldEditor draft={draft} setDraft={changeDraft} disabled={working}/>
    <div className="row"><button className="primary" disabled={working||conflict||!dirty} onClick={()=>void submit('edit')}>保存字段修正</button>
    <button disabled={working||savingPreference||conflict||dirty||detail.reviewed} onClick={()=>void submit('confirm')}>确认核验</button>
    {native&&<><label><input type="checkbox" checked={fullSourceCheck} disabled={working||savingPreference} onChange={e=>void changeScope(e.target.checked)}/>每次确认时校验整个工作区</label>
    <HelpTip label="每次确认时校验整个工作区">关闭时只检查当前附件的原件。开启时检查工作区内所有有效原件，用时取决于文件大小。</HelpTip></>}
    {conflict&&<button disabled={working} onClick={()=>void reload()}>重新加载附件</button>}</div>
    <p role="status">{working?'正在处理核验任务…':notice||(detail.reviewed?'已确认':'待核对')}</p>
   </section></div>:error?<button onClick={()=>void reload()}>重新加载附件</button>:<p role="status">正在加载原件与识别结果…</p>}
 </>;
}

export function ReviewWindow(){
 const params=new URLSearchParams(location.search),wid=params.get('review'),fid=params.get('file');
 return <main className="workbench review-window">
  {wid&&fid?<ReviewPanel wid={wid} fid={fid} native onClose={()=>window.close()}/>:<p className="error">缺少要核验的附件</p>}
 </main>;
}
