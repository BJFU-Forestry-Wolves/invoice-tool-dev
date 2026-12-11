import {useState} from 'react';
import type {Workbench} from './useWorkbench';
import {Evidence} from './FieldEditor';
export function GroupAudit({c}:{c:Workbench}){
 return <div className="group-audit">{!c.ws?.groups?.length&&<p>暂无业务组</p>}{c.ws?.groups?.map((g:any,i:number)=><section className="group-row" key={g.group_id||i}><strong>业务组 {i+1} · {g.valid?'有效':'待核对'} · ¥{g.payment_amount||'—'}</strong><p>{g.transaction_reference_times?.join('、')} {g.warnings?.join('；')}</p><div className="row">{g.files?.map((f:any)=><button key={f.id} onClick={()=>c.setSelected([f.id])}>{f.name}</button>)}<button disabled={c.busy} onClick={()=>c.submit('unlink',{file_ids:g.file_ids||g.files?.map((f:any)=>f.id)||[]})}>解除业务组</button></div></section>)}</div>;
}
export function MatchingPanel({c}:{c:Workbench}){
 const [tab,setTab]=useState('suggestions');
 return <section className="matching-panel"><nav className="inner-tabs">{Object.entries({suggestions:'匹配建议',evidence:'字段与证据',groups:'业务组'}).map(([key,label])=><button className={tab===key?'active':''} key={key} onClick={()=>setTab(key)}>{label}</button>)}</nav><div className="matching-body">
 {tab==='suggestions'?<table><thead><tr>{['订单','发票','排序分','依据与提示','状态','操作'].map(label=><th key={label}>{label}</th>)}</tr></thead><tbody>{c.ws?.suggestions?.map((s:any)=><tr key={s.order_id+s.invoice_id}><td><button onClick={()=>c.setSelected([s.order_id])}>{s.order_name}</button></td><td><button onClick={()=>c.setSelected([s.invoice_id])}>{s.invoice_name}</button></td><td>{s.score}</td><td>{[...(s.reasons||[]),...(s.warnings||[])].join('；')}</td><td>{s.state==='rejected'?'已拒绝':'待确认'}</td><td><button disabled={c.busy} onClick={()=>c.submit('group',{file_ids:[s.order_id,s.invoice_id]})}>确认所选建议</button><button disabled={c.busy} onClick={()=>c.submit('reject',{file_ids:[s.order_id,s.invoice_id]})}>拒绝所选建议</button></td></tr>)}</tbody></table>:tab==='groups'?<GroupAudit c={c}/>:<Evidence anchors={c.detail?.anchors}/>}
 </div></section>;
}
