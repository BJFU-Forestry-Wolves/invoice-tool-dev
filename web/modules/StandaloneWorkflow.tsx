import {HelpTip} from './HelpTip';
import {useRef} from 'react';
import {request,download} from '../api';
import type {Workbench} from './useWorkbench';
import {InputOutput} from './InputOutput';
import {AttachmentList} from './AttachmentList';
import {MatchingPanel} from './MatchingPanel';
import {Preview} from './Preview';

export function StandaloneWorkflow({c}:{c:Workbench}){
 const dictionary=useRef<HTMLInputElement>(null),grid=useRef<HTMLDivElement>(null);
 const act=(operation:string)=>c.submit(operation,{file_ids:c.selected,excluded:!c.rows.find(r=>r.id===c.fid)?.excluded});
 return <section className="standalone-workflow"><InputOutput c={c}/>
 <div className="row tools"><button className="primary" disabled={!c.ws||c.busy||c.modelBusy} onClick={()=>c.submit('scan',{force:c.force})}>扫描识别</button><label><input type="checkbox" checked={c.force} onChange={e=>c.setForce(e.target.checked)}/>强制重新 OCR</label><HelpTip label="强制重新 OCR">扫描时重新识别已缓存的附件。关闭时可复用适用的 OCR 缓存。</HelpTip><button disabled={!c.fid||c.busy} onClick={()=>c.openReview()}>修改字段</button><button disabled={!c.selected.length||c.busy} onClick={()=>act('confirm')}>确认所选</button><button disabled={!c.ws||c.busy} onClick={()=>act('confirm_all')}>一键确认全部</button><button disabled={!c.fid||c.busy} onClick={()=>act('group')}>建立业务组</button><button disabled={!c.fid||c.busy} onClick={()=>act('unlink')}>解除关联</button><button disabled={!c.fid||c.busy} onClick={()=>act('exclude')}>排除/恢复</button><button disabled={!c.ws} onClick={c.selectNext}>下一问题</button></div>
 <div className="row tools"><button disabled={!c.fid} onClick={()=>c.openLarge()}>查看原件</button><button onClick={()=>c.setPreviewVisible(!c.previewVisible)}>展开/折叠核对</button><HelpTip label="展开或折叠核对">切换主窗口的原件核对区域。核验窗口可通过双击附件打开。</HelpTip><button disabled={!c.fid||c.busy} onClick={()=>act('region')}>重识别商品区域</button><button disabled={!c.fid||c.busy} onClick={()=>act('accept_names')}>采用规范名称</button><button onClick={()=>dictionary.current?.click()}>导入商品词典</button><button onClick={()=>c.run(()=>download('/api/v1/dictionary','dictionary.json'))}>导出商品词典</button><button disabled={!c.ws||c.busy} onClick={()=>act('clear_cache')}>清除 OCR 缓存</button></div>
 <div className="row tools"><button disabled={!c.ws||c.busy} onClick={()=>c.setDialog('settings')}>报销表设置与预览</button><button disabled={!c.fid||c.busy} onClick={()=>c.setDialog('metadata')}>报销信息</button><button disabled={!c.ws||c.busy} onClick={()=>act('associate')}>自动确定关联</button><button disabled={!c.ws||c.busy} onClick={()=>act('reassociate')}>备份并重新关联</button><button disabled={!c.ws} onClick={()=>c.setDialog('audit')}>业务组审查（{c.ws?.groups?.length||0}）</button><button disabled={!c.ws||c.busy} onClick={()=>act('plan')}>预览整理计划</button><button disabled={!c.ws||c.busy} onClick={()=>act('detail_report')}>导出识别报告</button><button disabled={!c.ws||c.busy} onClick={()=>act('report')}>导出简洁报销表</button><button disabled={!c.ws||c.busy} onClick={()=>act('organize')}>自动关联并一键导出</button></div>
 <p className="notice">{c.total} 份附件 · 已选 {c.selected.length} 份 · 双击打开 OCR 核验，空格查看大图，Ctrl+Enter 打开原件，右键显示原件菜单。原件始终保留独立副本。</p>
 <div className="review-grid" ref={grid} style={{gridTemplateColumns:c.previewVisible?`minmax(0,${c.split}fr) 7px minmax(0,${100-c.split}fr)`:'minmax(0,1fr)'}}>
 <div className="review-left"><AttachmentList c={c}/><MatchingPanel c={c}/></div>
 {c.previewVisible&&<><div role="separator" aria-label="调整分栏" className="splitter" onPointerDown={event=>{event.preventDefault();const element=event.currentTarget;element.setPointerCapture(event.pointerId);element.onpointermove=e=>{const rect=grid.current!.getBoundingClientRect();c.setSplit(Math.max(25,Math.min(75,(e.clientX-rect.left)/rect.width*100)));};element.onpointerup=()=>{element.onpointermove=null;};}}/><section className="source-preview"><div className="row"><strong>原件核对</strong><span className="spacer"/><button disabled={!c.detail} onClick={()=>c.openLarge()}>打开大图</button><button disabled={!c.detail} onClick={()=>c.setDialog('source')}>原件操作</button></div>{c.ws&&c.fid&&c.detail?<Preview wid={c.ws.id} fid={c.fid} detail={c.detail}/>:<div className="empty">选择附件查看原件</div>}</section></>}
 </div>
 {c.job?.result?.operations&&<details><summary>整理计划（{c.job.result.operations.length} 项）</summary>{c.job.result.operations.map((op:any)=><p key={op.file_id}>{op.sequence} → {op.destination}</p>)}</details>}
 <input type="file" accept=".json" hidden ref={dictionary} onChange={e=>{const file=e.target.files?.[0];if(file)c.run(async()=>{await request('/api/v1/dictionary',{method:'POST',body:await file.text()});c.setMessage('商品词典已更新，下次扫描生效');});e.target.value='';}}/>
 </section>;
}
