import type {Workbench} from './useWorkbench';
import {fields,kinds,arrays} from './useWorkbench';
export function FieldEditor({c}:{c:Workbench}){
 if(!c.detail)return <p>正在加载字段与证据…</p>;
 return <section className="field-editor"><p className="notice">{c.detail?.issues?.join('；')||'请核对字段和原件。人工修改将使原确认失效。'}</p>
 <label>文档类型<select value={c.edits.kind||'unknown'} onChange={e=>c.setEdits({...c.edits,kind:e.target.value})}>{Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
 {Object.entries(fields).map(([key,label])=><label key={key}>{label}{arrays.includes(key)?<textarea aria-label={label} value={Array.isArray(c.edits[key])?c.edits[key].join('\n'):c.edits[key]||''} onChange={e=>c.setEdits({...c.edits,[key]:e.target.value})}/>:<input aria-label={label} value={c.edits[key]??''} onChange={e=>c.setEdits({...c.edits,[key]:e.target.value})}/>}</label>)}
 <label>交易时间类型<select aria-label="交易时间类型" value={c.edits.transaction_time_type||''} onChange={e=>c.setEdits({...c.edits,transaction_time_type:e.target.value})}><option value="">未识别/未指定</option><option value="payment">付款时间</option><option value="purchase">订购时间</option></select></label>
 <button className="primary" disabled={c.busy||!c.detail} onClick={c.saveEdits}>保存字段修正</button></section>;
}
export function Evidence({c}:{c:Workbench}){
 return <div className="evidence-details">{c.detail?.anchors?.map((a:any,i:number)=><details key={i}><summary>{a.field} · {a.message}</summary><p>{a.original} {a.other}</p>{a.sources?.map((s:any,j:number)=><p key={j}>{s.source}: {s.text}</p>)}<p>{a.basis?.join('；')}</p></details>)}</div>;
}
