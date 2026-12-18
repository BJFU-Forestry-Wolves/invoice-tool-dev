import {useState,useEffect,useRef} from 'react';
import {progressText} from './taskProgress';
import {request,json,download,watchTask,taskIsActive,setCSRF} from '../api';
import {platform} from '../platform';

export const fields:Record<string,string>={invoice_amount:'发票价税合计',order_paid_amount:'订单实付款',invoice_number:'发票号码',invoice_date:'发票日期',transaction_reference_time:'报销参考日期',merchant:'商家',seller:'销售方',items:'票面商品',normalized_items:'规范名称',order_numbers:'订单号'};
export const kinds:Record<string,string>={order:'订单截图',invoice:'发票',mixed:'混合文档',unknown:'未知'};
export const arrays=['items','normalized_items','order_numbers'];
export const errorText=(error:any)=>typeof error==='string'?error:`${error?.message||'操作失败'}${error?.diagnostic_id?'（诊断 '+error.diagnostic_id+'）':''}`;

export function useWorkbench(){
 const [ready,setReady]=useState(false),[user,setUser]=useState<any>(null);
 const [tab,setTab]=useState('standalone'),[spaces,setSpaces]=useState<any[]>([]),[ws,setWs]=useState<any>(null);
 const [rows,setRows]=useState<any[]>([]),[total,setTotal]=useState(0),[offset,setOffset]=useState(0),[query,setQuery]=useState(''),[filter,setFilter]=useState({kind:'all',state:'all'});
 const [selected,setSelected]=useState<string[]>([]),[detail,setDetail]=useState<any>(null);
 const [error,setError]=useState(''),[message,setMessage]=useState(''),[job,setJob]=useState<any>(null),[logs,setLogs]=useState<string[]>([]);
 const [models,setModels]=useState<any>(null),[modelJob,setModelJob]=useState<any>(null),[source,setSource]=useState('auto'),[modelChecking,setModelChecking]=useState(false);
 const [device,setDevice]=useState('auto'),[force,setForce]=useState(false),[onlyChanged,setOnlyChanged]=useState(true);
 const [csv,setCsv]=useState(''),[csvTemplate,setCsvTemplate]=useState(''),[dryRun,setDryRun]=useState(true),[csvTasks,setCsvTasks]=useState({organize:true,order_date:false,payment_info:false});
 const [inputPath,setInputPath]=useState(''),[outputPath,setOutputPath]=useState(''),[lastResult,setLastResult]=useState<any>(null);
 const [dialog,setDialog]=useState(''),[review,setReview]=useState<{wid:string;fid:string}|null>(null),[large,setLarge]=useState(false),[previewVisible,setPreviewVisible]=useState(true),[split,setSplit]=useState(55);
 const [exportSettings,setExportSettings]=useState<any>({}),[columns,setColumns]=useState<string[]>([]),[mode,setMode]=useState('amount-date');
 const [templateFields,setTemplateFields]=useState<string[]>([]);
 const pendingScan=useRef<{operation:string;args:any;workspace:string}|null>(null);
 const lastStage=useRef('');
 const prefDirtyArmed=useRef(false);
 const [preferencesReady,setPreferencesReady]=useState(false),[prefPending,setPrefPending]=useState(false);
 const busy=!!ws?.busy, fid=selected[0],modelBusy=!!modelJob&&['queued','running'].includes(modelJob.status);
 const log=(line:string)=>setLogs(old=>[...old.slice(-299),new Date().toLocaleTimeString()+' '+line]);
 const run=async(action:()=>Promise<any>)=>{setError('');try{return await action();}catch(e){setError((e as Error).message);log((e as Error).message);return null;}};
 const refresh=async(wid?:string)=>{
  setSpaces(await request('/api/v1/workspaces'));
  if(wid){const value=await request(`/api/v1/workspaces/${wid}`);setWs(value);setExportSettings(value.export_settings);setMode(value.association_settings?.mode||'amount-date');}
 };
 const checkModels=async()=>{setModelChecking(true);try{const value=await platform.ocr.getModels();setModels(value);if(value.task)setModelJob(value.task);return value;}finally{setModelChecking(false);}};
 const choose=async(id:string)=>{setSelected([]);setOffset(0);setDetail(null);setInputPath('');if(id)await refresh(id);else setWs(null);};
 const initialize=async()=>{setWs(null);const me=await request('/api/v1/auth/me');setUser(me);setCSRF(me.csrf);await refresh();await checkModels();const options=await request('/api/v1/options');setCsvTemplate(options.name_template);setColumns(options.columns);setTemplateFields(options.template_fields);
  const p=await request('/api/v1/preferences');setDevice(p.device==='gpu:0'?'auto':p.device||'auto');setForce(!!p.force);setOnlyChanged(p.only_changed!==false);setDryRun(p.dry_run!==false);setTab(p.tab||'standalone');setCsv(p.csv||'');setOutputPath(p.output_path||'');setSource(p.model_source||'auto');if(p.csv_template)setCsvTemplate(p.csv_template);if(p.csv_tasks)setCsvTasks(p.csv_tasks);if(p.split)setSplit(Math.max(25,Math.min(75,p.split)));setPreviewVisible(p.preview_visible!==false);
  if(p.workspace){try{await choose(p.workspace);}catch{setWs(null);}}setPreferencesReady(true);
 };
 useEffect(()=>{run(initialize).finally(()=>setReady(true));},[]);
 useEffect(()=>{if(!preferencesReady||!user){prefDirtyArmed.current=false;setPrefPending(false);return;}const track=prefDirtyArmed.current;prefDirtyArmed.current=true;if(track)setPrefPending(true);let active=true;const timer=setTimeout(()=>{request('/api/v1/preferences',{method:'PUT',body:json({device,force,only_changed:onlyChanged,dry_run:dryRun,tab,workspace:ws?.id||'',csv,csv_template:csvTemplate,model_source:source,split,preview_visible:previewVisible,csv_tasks:csvTasks,...(platform.capabilities.localOutputDirectory?{output_path:outputPath}:{})})}).catch(e=>setError(e.message)).finally(()=>{if(active)setPrefPending(false);});},400);return()=>{active=false;clearTimeout(timer);};},[preferencesReady,device,force,onlyChanged,dryRun,tab,ws?.id,csv,csvTemplate,source,split,previewVisible,csvTasks,outputPath]);
 useEffect(()=>{if(!user)return;const onFocus=()=>{void run(checkModels);};onFocus();return platform.ocr.onModelsFocus(onFocus);},[tab,user?.username]);
 useEffect(()=>{if(!ws)return;let active=true;request(`/api/v1/workspaces/${ws.id}/documents?offset=${offset}&limit=500&query=${encodeURIComponent(query)}&kind=${filter.kind}&state=${filter.state}`).then(value=>{if(active){setRows(value.items);setTotal(value.total);setSelected(previous=>{const visible=previous.filter(id=>value.items.some((row:any)=>row.id===id));return visible.length?visible:value.preferred?[value.preferred]:[];});}}).catch(e=>setError(e.message));return()=>{active=false;};},[ws?.id,ws?.revision,offset,query,filter]);
 useEffect(()=>{setDetail(null);if(!ws||!fid)return;let active=true;request(`/api/v1/workspaces/${ws.id}/documents/${fid}`).then(value=>{if(active)setDetail(value);}).catch(e=>setError(e.message));return()=>{active=false;};},[ws?.id,fid,ws?.revision]);
 const submitRaw=async(operation:string,args:any={},workspace=ws)=>{
  if(!workspace)throw new Error('请先创建或打开工作区');
  const task=await request(`/api/v1/workspaces/${workspace.id}/tasks`,{method:'POST',body:json({revision:workspace.revision,operation,args:{device,...args},request_key:crypto.randomUUID()})});
  lastStage.current='';setJob(task);setWs({...workspace,busy:task.id});log(operation+' 已提交');return task;
 };
 const install=()=>run(async()=>{if(modelBusy)return;const task=await platform.ocr.installModels(source);setModelJob(task);log('开始获取模型');});
 const submit=(operation:string,args:any={},workspace=ws)=>run(async()=>{
  const needsModels=['scan','region'].includes(operation)||(operation==='csv'&&(args.order_date||args.payment_info));
  if(needsModels){const status=await checkModels();if(!status.ready){
   if(status.embedded)throw new Error('内置 OCR 模型损坏，请重新安装工作台。');
   if(!workspace)throw new Error('请先创建工作区');
   pendingScan.current={operation,args,workspace:workspace.id};setMessage('需要 OCR 模型，请在下方获取模型；完成校验后继续本次识别。');return;
  }}
  let current=workspace;
  if(platform.capabilities.localOutputDirectory&&['plan','execute_plan','report','detail_report','organize','csv'].includes(operation)){
   if(!current)throw new Error('请先创建工作区');
   const directory=outputPath||await platform.files.chooseOutput();if(!directory){setMessage('已取消选择结果保存目录');return;}
   setOutputPath(directory);
   const normalized=(path:string)=>path.replaceAll('\\','/').toLowerCase();
   if(!current.output_root||!normalized(current.output_root).startsWith(normalized(directory)+'/')){
    await request(`/api/v1/workspaces/${current.id}/desktop-output`,{method:'POST',body:json({revision:current.revision,path:directory})});
    current=await request(`/api/v1/workspaces/${current.id}`);setWs(current);
   }
  }
  return submitRaw(operation,args,current);
 });
 const controlPausedTask=(action:'retry'|'cancel')=>run(async()=>{
  if(!ws?.busy||job?.id!==ws.busy||job.status!=='paused')return;
  const updated=await platform.ocr.controlPausedGpuTask(job.id,action);
  setJob((current:any)=>current?.id===updated.id&&current.status==='paused'?updated:current);
 });
 useEffect(()=>{if(!ws?.busy)return;const controller=new AbortController();
  watchTask(ws.busy,async task=>{if(controller.signal.aborted)return;setJob(task);if(task.progress?.stage&&[task.progress.stage,task.progress.current,task.progress.total].join(':')!==lastStage.current){lastStage.current=[task.progress.stage,task.progress.current,task.progress.total].join(':');log(task.operation+' \u00b7 '+progressText(task.progress));}if(task.status==='paused')log('独显任务已暂停 · '+errorText(task.error));
  if(!taskIsActive(task.status)){
   const current=await request('/api/v1/workspaces/'+ws.id);
   if(controller.signal.aborted)return;
   setWs((previous:any)=>previous?.id===current.id&&previous.revision<=current.revision?current:previous);
   if(task.operation==='settings'){setExportSettings(current.export_settings);setMode(current.association_settings?.mode||'amount-date');}
   if(task.status==='completed'){setMessage('操作完成并已保存');if(task.result?.download)setLastResult({workspace:ws.id,...task.result});if(task.operation==='plan')setDialog('plan');}
   else if(task.status==='cancelled')setMessage(errorText(task.error));
   else setError(errorText(task.error));
   log(task.operation+' '+task.status+(task.error?' '+errorText(task.error):''));
  }},controller.signal).catch(e=>!controller.signal.aborted&&setError(e.message));return()=>controller.abort();
 },[ws?.busy]);
 useEffect(()=>{if(!modelJob||!['queued','running'].includes(modelJob.status))return;const controller=new AbortController();
  watchTask(modelJob.id,async task=>{if(controller.signal.aborted)return;setModelJob(task);if(!['queued','running'].includes(task.status)){
   const status=await checkModels();log('模型任务 '+task.status);
   if(task.status!=='completed'){setError(errorText(task.error));pendingScan.current=null;}
   else if(status.ready&&pendingScan.current){const pending=pendingScan.current;pendingScan.current=null;
    if(ws?.id===pending.workspace){const current=await request(`/api/v1/workspaces/${pending.workspace}`);await submit(pending.operation,pending.args,current);}
   }
  }},controller.signal).catch(e=>!controller.signal.aborted&&setError(e.message));return()=>controller.abort();
 },[modelJob?.id,ws?.id]);
 const create=async(name:string)=>{const value=await request('/api/v1/workspaces',{method:'POST',body:json({name})});await choose(value.id);setDialog('');};
 const importLocal=()=>run(async()=>{if(!ws||!platform.capabilities.localInputDirectory)return;const path=await platform.files.chooseInput();if(!path)return;await request(`/api/v1/workspaces/${ws.id}/local-import`,{method:'POST',body:json({path,revision:ws.revision})});setInputPath(path);await refresh(ws.id);log('附件目录已复制到独立工作区');});
 const uploadSource=(input:FileList|DataTransfer|null)=>run(async()=>{if(!ws||!input)return;const entries=await platform.files.collectFiles(input);if(!entries.length)return;const form=new FormData();form.set('revision',String(ws.revision));let csvName='';for(const {file,relativePath} of entries){const name=relativePath||file.name;form.append('files',file,name);if(name.toLowerCase().endsWith('.csv'))csvName=name;}await request(`/api/v1/workspaces/${ws.id}/files`,{method:'POST',body:form});if(csvName)setCsv(csvName);await refresh(ws.id);});
 const uploadFiles=(files:FileList|null)=>uploadSource(files);
 const uploadDropped=(dataTransfer:DataTransfer|null)=>uploadSource(dataTransfer);
 const importLegacy=(file:File)=>run(async()=>{if(!ws)throw new Error('请先创建工作区并导入原件副本');await request(`/api/v1/workspaces/${ws.id}/import-legacy`,{method:'POST',body:json({revision:ws.revision,payload:JSON.parse(await file.text())})});await refresh(ws.id);log('旧工作区副本已导入；需要更改类型时请先扫描以建立独立 OCR 缓存');});

 const selectNext=()=>run(async()=>{if(!ws)return;const next=await request(`/api/v1/workspaces/${ws.id}/next-problem?after=${encodeURIComponent(fid||'')}&query=${encodeURIComponent(query)}&kind=${filter.kind}&state=${filter.state}`);if(next.id){setSelected([next.id]);}else setMessage('当前筛选范围内没有下一条未确认记录');});
 const saveWorkspace=()=>ws&&run(()=>download(`/api/v1/workspaces/${ws.id}/export-workspace`,'workspace.json'));
 const chooseOutput=()=>run(async()=>{if(!platform.capabilities.localOutputDirectory)return;const path=await platform.files.chooseOutput();if(path){if(ws){await request(`/api/v1/workspaces/${ws.id}/desktop-output`,{method:'POST',body:json({revision:ws.revision,path})});await refresh(ws.id);}setOutputPath(path);}});
 const exportResult=(action='folder')=>run(async()=>{if(!lastResult)return;const {workspace,download:name}=lastResult;
  if(platform.capabilities.localOutputDirectory){let path=outputPath;if(!path){path=await platform.files.chooseOutput()||'';if(!path)return;setOutputPath(path);}await platform.files.openResult(workspace,name,path,action);}
  else await download(`/api/v1/workspaces/${workspace}/downloads/${name}`,'invoice-results.zip');
 });
 const result=()=>exportResult();
 const openReport=()=>exportResult('report');
 const sourceAction=(action:string,id=fid)=>run(async()=>{if(!platform.capabilities.localSourceActions||!ws||!id)return;await platform.files.sourceAction(ws.id,id,action);});
 const relocate=()=>run(async()=>{if(!ws||!fid||!platform.capabilities.localSourceActions)return;const path=await platform.files.chooseFile();if(path){await request(`/api/v1/workspaces/${ws.id}/documents/${fid}/local-relocate`,{method:'POST',body:json({revision:ws.revision,path})});await refresh(ws.id);}});
 const openLarge=(id=fid)=>{if(!ws||!id)return;if(platform.capabilities.nativePreviewWindow)run(()=>platform.windows.openPreview(ws.id,id));else{setSelected([id]);setLarge(true);}};
 const openReview=(id=fid)=>{
  if(!ws||!id)return;
  if(platform.capabilities.nativeReviewWindow)void run(()=>platform.windows.openReview(ws.id,id));
  else setReview({wid:ws.id,fid:id});
 };
 const syncReview=async(wid:string)=>{
  const value=await request('/api/v1/workspaces/'+wid);
  setWs((current:any)=>current?.id===wid&&current.revision<=value.revision?value:current);
 };
 useEffect(()=>{
  if(!ws?.id||!platform.capabilities.nativeReviewWindow)return;
  const wid=ws.id;
  return platform.windows.onWorkspaceSync(wid,()=>void run(()=>syncReview(wid)));
 },[ws?.id]);
 return {ready,user,setUser,initialize,tab,setTab,spaces,ws,refresh,choose,create,rows,total,offset,setOffset,query,setQuery,filter,setFilter,
  selected,setSelected,fid,detail,error,setError,message,setMessage,job,logs,setLogs,run,log,busy,prefPending,controlPausedTask,
  models,modelJob,modelBusy,modelChecking,source,setSource,checkModels,install,device,setDevice,force,setForce,onlyChanged,setOnlyChanged,
  csv,setCsv,csvTemplate,setCsvTemplate,dryRun,setDryRun,csvTasks,setCsvTasks,inputPath,outputPath,lastResult,
  dialog,setDialog,large,setLarge,previewVisible,setPreviewVisible,split,setSplit,exportSettings,setExportSettings,columns,mode,setMode,templateFields,
  submit,importLocal,uploadFiles,uploadDropped,importLegacy,selectNext,saveWorkspace,chooseOutput,result,openReport,sourceAction,relocate,openLarge,review,setReview,openReview,syncReview};
}
export type Workbench=ReturnType<typeof useWorkbench>;
