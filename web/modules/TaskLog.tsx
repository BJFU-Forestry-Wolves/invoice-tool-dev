import type {Workbench} from './useWorkbench';
import {errorText} from './useWorkbench';
import {useEffect,useState} from 'react';
import {progressText} from './taskProgress';
import {platform} from '../platform';
export function TaskLog({c}:{c:Workbench}){
 const workJob=c.job?.workspace===c.ws?.id?c.job:null;
 const paused=workJob?.status==='paused'&&workJob?.id===c.ws?.busy;
 const cancelling=workJob?.status==='cancelling'&&workJob?.id===c.ws?.busy;
 const job=c.modelBusy&&!paused&&!cancelling?c.modelJob:workJob;
 const [controlling,setControlling]=useState(false);
 async function control(action:'retry'|'cancel'){
  setControlling(true);
  try{await c.controlPausedTask(action);}finally{setControlling(false);}
 }
 const [now,setNow]=useState(Date.now());
 const active=job&&['queued','running'].includes(job.status);
 useEffect(()=>{if(!active)return;const timer=setInterval(()=>setNow(Date.now()),2000);return()=>clearInterval(timer);},[active]);
 const p=job?.progress;
 const stale=p?.heartbeat_at?Math.max(0,Math.floor(now/1000-p.heartbeat_at)):0;
 return <section className="task-log"><fieldset><legend>处理日志</legend><pre aria-label="处理日志">{c.logs.join('\n')||'就绪'}</pre></fieldset>
 <div className="row task-status" data-task-result={job?.status}><span role="status">{job?`${job.operation} · ${paused?'独显识别已暂停':cancelling?'正在取消':job.status} ${progressText(p)}`:'就绪'}</span><span className="spacer"/><progress max={100} value={job?.status==='completed'?100:active&&p?.indeterminate?undefined:p?.overall||0}/><button onClick={()=>c.setLogs([])}>清空日志</button>{platform.capabilities.localOutputDirectory&&<button disabled={!c.lastResult} onClick={c.openReport}>打开最新报销表</button>}<button disabled={!c.lastResult} onClick={c.result}>{platform.capabilities.localOutputDirectory?'保存并打开最新结果':'下载结果'}</button></div>
 {active&&p?.elapsed!=null&&<p role="status">已运行 {Math.floor(p.elapsed)} 秒 · 当前阶段 {Math.floor(p.stage_elapsed||0)} 秒{p.stage==='ocr_inference'&&'；首次推理或复杂文件可能耗时较长，完成当前页后更新数量。'}{stale>10&&` · 已 ${stale} 秒未收到工作进程心跳，请保留窗口检查进程状态。`}</p>}
 {job?.error&&<p className="error">{errorText(job.error)}</p>}
 {paused&&<div className="row">
  <button disabled={controlling} onClick={()=>void control('retry')}>重试并继续</button>
  <button disabled={controlling} onClick={()=>void control('cancel')}>取消识别</button>
  <span>等待超时后会自动取消。已完成文件的 OCR 缓存会保留。</span>
 </div>}</section>;
}
