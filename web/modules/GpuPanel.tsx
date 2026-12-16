import {useEffect,useState} from 'react';
import type {Workbench} from './useWorkbench';

type Graphics = {uuid:string;name:string;memory:number;free:number|null;utilization?:number};
type Storage = {runtime:number;cache:number;source:number;reclaimable:number};
type Preferences = {autoInstall:boolean;fallback:boolean;preferred:string};
export type GpuStatus = {
 phase:string; offlineBundle:boolean; error:string|null; active:{version:string;device:string;uuid:string;cuda:string}|null;
 hardware:{devices:Graphics[];adapters:{name:string;vendor:number;memory:number}[];driver:string;network:string};
 progress:{bytes:number;total:number;speed:number;remaining:number|null}|null;
 settings:Preferences; benchmark:{cpu:number;gpu:number}|null;
};
export type GpuBridge = {
 status:()=>Promise<GpuStatus>; detect:()=>Promise<GpuStatus>; install:()=>Promise<GpuStatus>;
 pause:()=>Promise<GpuStatus>; verify:()=>Promise<GpuStatus>; importOffline:()=>Promise<GpuStatus>;
 benchmark:()=>Promise<GpuStatus>; settings:(value:Preferences)=>Promise<GpuStatus>;
 driver:()=>Promise<unknown>; storage:()=>Promise<unknown>;
 measure:()=>Promise<Storage>; reclaim:()=>Promise<GpuStatus>;
 onProgress:(listener:(status:GpuStatus)=>void)=>()=>void;
};
const phases:Record<string,string>={
 detecting:'正在检测显卡',cpu:'当前可使用 CPU 识别','driver-missing':'NVIDIA 驱动缺失或无法启动',
 'driver-incompatible':'驱动或显卡不满足当前组件要求','component-unavailable':'本机尚未配置可信加速组件来源',
 'awaiting-consent':'等待确认下载，当前可以使用 CPU',missing:'加速组件尚未安装',
 ready:'独显自检已通过',downloading:'正在下载加速组件，可以继续使用 CPU',
 paused:'已暂停自动获取组件',installing:'正在校验并安装加速组件',verifying:'正在执行合成票据自检',
 failed:'加速组件操作未完成',benchmarking:'正在用合成票据测试 CPU 与 GPU',
};
export const gpuErrors:Record<string,string>={
 GPU_DRIVER:'驱动或显卡不兼容，请检查 NVIDIA 驱动。',GPU_MEMORY:'可用显存不足。关闭占用显存的程序后重试。',
 GPU_DOWNLOAD:'下载未完成。检查网络后继续，已接收的分卷将复用。',GPU_SOURCE:'下载来源不受信任。',
 GPU_OFFLINE_MEDIA:'离线安装包已移动或移除。请通过「导入离线组件」选择原 ZIP。',
 GPU_RANGE:'下载源返回了无效的续传范围。',GPU_DIGEST:'组件完整性校验失败，请重新获取。',
 GPU_SIGNATURE:'组件签名验证失败。',GPU_MANIFEST:'组件清单无效。',GPU_MODELS:'请先校验 OCR 模型。',
 GPU_ARCHIVE_SIZE:'组件实际大小不符合发布清单。',GPU_DISK:'磁盘空间不足，释放空间后可继续。',
 GPU_DAMAGED:'组件文件不完整，请修复。',GPU_SELFTEST:'GPU 自检失败，请重新检测或使用 CPU。',
 GPU_PROCESS:'GPU 推理进程异常。',GPU_MISSING:'独显组件尚未就绪。',GPU_UNAVAILABLE:'独显加速不可用。',
};
const busyPhases=['detecting','installing','verifying','downloading','benchmarking'];
const mib=(bytes:number)=>(bytes/1024**2).toFixed(1)+' MiB';

export function GpuPanel({c}:{c:Workbench}){
 const gpu=window.desktop!.gpu;
 const [status,setStatus]=useState<GpuStatus>();
 const [error,setError]=useState('');
 const [pending,setPending]=useState(false);
 const [storage,setStorage]=useState<Storage>();
 useEffect(()=>{
  let live=true, received=false;
  const unsubscribe=gpu.onProgress(value=>{received=true;setStatus(value);});
  gpu.status().then(value=>{if(live&&!received)setStatus(value);}).catch(()=>{if(live)setError('无法读取加速状态');});
  return ()=>{live=false;unsubscribe();};
 },[gpu]);
 const active=status?.active?.uuid;
 useEffect(()=>{if(active)void c.checkModels().catch(()=>{});},[active]);

 async function apply(work:()=>Promise<unknown>){
  setPending(true);setError('');
  try{await work();}catch{setError('操作失败，请重新检测。');}
  finally{setPending(false);}
 }
 const busy=pending||Boolean(status&&busyPhases.includes(status.phase));
 const install=()=>{
  if(!status?.offlineBundle&&status?.hardware.network!=='unmetered'&&!window.confirm('当前为计费网络或无法确定网络用量。继续后可能下载数 GiB 的独显组件。继续？'))return;
  void apply(gpu.install);
 };
 if(!status)return <p role="status">{error||'正在读取识别与加速状态'}</p>;
 const card=status.hardware.devices.find(device=>device.uuid===active)??status.hardware.devices[0];
 const progress=status.progress;
 return <details open={status.phase==='downloading'||status.phase==='awaiting-consent'||undefined} className="review-vlm">
   <summary>识别与加速 · {phases[status.phase]??status.phase}</summary>
   {card?<p>{card.name} · 独立显存 {mib(card.memory)}{card.free!==null&&' · 可用 '+mib(card.free)}
      {status.hardware.driver&&' · 驱动 '+status.hardware.driver}</p>:
     <p>{status.hardware.adapters.map(adapter=>adapter.name).join(' · ')||'当前没有可用的 NVIDIA 设备'}</p>}
   {status.active&&<p>新任务可使用 {status.active.device} · CUDA {status.active.cuda} · {status.active.version}</p>}
   {(error||status.error)&&<p className="warning" role="status">{error||gpuErrors[status.error!]||'组件操作失败，可继续使用 CPU。'}</p>}
   {progress&&<div className="row"><progress value={progress.bytes} max={progress.total}/>
    <span>{mib(progress.bytes)} / {mib(progress.total)} · {mib(progress.speed)}/秒
    {progress.remaining!==null&&' · 预计 '+Math.ceil(progress.remaining)+' 秒'}</span></div>}
   {status.benchmark&&<p>合成票据预热后用时 · CPU {status.benchmark.cpu.toFixed(2)} 秒 · GPU {status.benchmark.gpu.toFixed(2)} 秒</p>}
   <div className="row">
    <button disabled={busy} onClick={()=>void apply(gpu.detect)}>重新检测</button>
    <button disabled={busy||!status.active} onClick={()=>void apply(gpu.benchmark)}>性能测试</button>
    <button disabled={busy||!status.active} onClick={()=>void apply(gpu.verify)}>执行自检</button>
    {status.phase==='downloading'||status.phase==='awaiting-consent'?
      <button onClick={()=>void apply(gpu.pause)}>{status.phase==='downloading'?'暂停下载':'稍后安装'}</button>:null}
    <button disabled={busy||!card} onClick={install}>{status.phase==='paused'?'继续安装':status.active||status.error==='GPU_DAMAGED'?'修复加速组件':'安装加速组件'}</button>
    <button disabled={busy||!card} onClick={()=>void apply(gpu.importOffline)}>导入离线组件</button>
    <button disabled={busy} onClick={()=>void apply(async()=>setStorage(await gpu.measure()))}>查看存储占用</button>
    {storage?.reclaimable? <button disabled={busy} onClick={()=>void apply(async()=>{await gpu.reclaim();setStorage(await gpu.measure());})}>清理可恢复副本</button>:null}
    <button onClick={()=>void apply(gpu.storage)}>打开存储目录</button>
    {status.phase.startsWith('driver-')&&<button onClick={()=>void apply(gpu.driver)}>NVIDIA 官方驱动</button>}
   </div>
   {storage&&<p>组件 {mib(storage.runtime)} · 下载缓存 {mib(storage.cache)} · 随包分卷 {mib(storage.source)} · 可清理约 {mib(storage.reclaimable)}</p>}
   <div className="row">
    <label><input type="checkbox" checked={status.settings.autoInstall} disabled={busy}
      onChange={e=>void apply(()=>gpu.settings({...status.settings,autoInstall:e.target.checked}))}/>自动获取兼容组件</label>
    <label><input type="checkbox" checked={status.settings.fallback} disabled={busy}
      onChange={e=>void apply(()=>gpu.settings({...status.settings,fallback:e.target.checked}))}/>独显异常时自动回退 CPU</label>
    {status.hardware.devices.length>1&&<label>优先显卡 <select value={status.settings.preferred} disabled={busy}
      onChange={e=>void apply(()=>gpu.settings({...status.settings,preferred:e.target.value}))}>
      <option value="">自动根据可用显存选择</option>{status.hardware.devices.map(device=>
        <option key={device.uuid} value={device.uuid}>{device.name} · {mib(device.memory)}</option>)}</select></label>}
   </div>
 </details>;
}
