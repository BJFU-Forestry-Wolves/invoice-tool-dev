import {HelpTip} from './HelpTip';
import {GpuPanel} from './GpuPanel';
import type {Workbench} from './useWorkbench';
import {platform} from '../platform';
export function ModelPanel({c}:{c:Workbench}){
 const task=c.modelJob,progress=task?.progress||{};
 const failed=['failed','interrupted'].includes(task?.status);
 const state=c.modelChecking?'正在检查模型…':c.modelBusy?(progress.stage==='model_verify'?'正在校验模型…':'正在获取模型…'):c.models?.ready?'模型已就绪（校验通过）'+(failed?' · 上次获取未完成，已有模型仍可用':''):failed?'模型获取失败或已中断，请重试':c.models?.embedded?'内置模型校验失败，请重新安装':c.models?.message||'尚未检查模型';
 return <fieldset className="model-panel"><legend>共享 OCR 模型</legend><div className="row"><strong role="status">{state}</strong><span className="spacer"/>
 {!c.models?.embedded&&<><select aria-label="模型来源" value={c.source} disabled={c.modelBusy} onChange={e=>c.setSource(e.target.value)}><option value="auto">自动</option><option value="github">GitHub</option><option value="mirror">镜像</option></select><HelpTip label="模型来源">决定获取 OCR 模型时使用的下载来源。自动按应用内的来源顺序尝试。</HelpTip></>}
 <button disabled={c.modelBusy||c.modelChecking} onClick={()=>c.run(c.checkModels)}>重新校验模型</button>
 {!c.models?.embedded&&<button disabled={c.modelBusy||c.models?.installing||!c.models?.can_install} onClick={c.install}>一键获取模型</button>}</div>
 <div className="row"><label>识别设备 <select aria-label="识别设备" value={c.device} disabled={c.busy||c.modelBusy} onChange={e=>c.setDevice(e.target.value)}>{(c.models?.devices||[{id:'cpu',label:'CPU',available:true}]).map((d:any)=><option key={d.id} value={d.id} disabled={!d.available}>{d.label}{!d.available?'（运行环境不可用）':''}</option>)}</select></label><small>自动比较 CPU 与可用显卡</small><HelpTip label="识别设备">首次自动识别使用内置样本测速。显卡故障时自动使用 CPU 继续。</HelpTip></div>
 {c.models?.directory&&<div className="model-location">当前模型目录：{c.models.directory}<br/>版本：{c.models.version} · {c.models.ready?'清单校验通过':c.models.validation_message}</div>}
 {c.modelBusy&&<div className="row"><progress max={progress.total||1} value={progress.current||0}/><span>{progress.source||'连接下载源'} {progress.stage==='model_verify'?'下载完成，正在校验并安装':progress.total?`${(progress.current/1024/1024).toFixed(1)} / ${(progress.total/1024/1024).toFixed(1)} MiB`:progress.stage}</span></div>}
 {platform.capabilities.ocrGpuDiagnostics&&c.models?.embedded&&<GpuPanel/>}
 </fieldset>;
}
