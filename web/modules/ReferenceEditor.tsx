import type {Draft} from './FieldEditor';

export const dateLabels: Record<string,string> = {
 payment:'付款时间', purchase:'下单时间', creation:'创建时间', completion:'成交时间'
};
type Candidate = {time_type:string;value:string;evidence:string;review_reasons?:string[]};
type Values = Record<string,unknown>;
type Props = {
 draft:Draft; setDraft:(d:Draft)=>void; disabled:boolean;
 detected:Values; values:Values; locate:(evidence:string)=>void; completion:boolean;
};

export function ReferenceEditor({draft,setDraft,disabled,detected,values,locate,completion}:Props){
 const times = ((detected.time_candidates||[]) as Candidate[]).filter(t=>completion||t.time_type!=='completion');
 const amounts = (detected.order_paid_candidates||[]) as Candidate[];
 const change = (value:string,source:string)=>setDraft({...draft,transaction_reference_time:value,
    transaction_time_type:source,restore_reference:''});
 const restore = ()=>setDraft({...draft,restore_reference:'yes',
    transaction_reference_time:String(detected.transaction_reference_time??''),
    transaction_time_type:String(detected.transaction_time_type??'')});
 const select = (type:string)=>{
    const options=times.filter(t=>t.time_type===type);
    change(options.length===1?options[0].value:'',type);
 };
 const edited = draft.transaction_reference_time!==String(values.transaction_reference_time??'') ||
    draft.transaction_time_type!==String(values.transaction_time_type??'');
 const reason = draft.restore_reference ? detected.reference_selection_reason :
    edited ? '人工指定，保存后生效' : values.reference_selection_reason;
 return <fieldset className="field-editor" disabled={disabled}><legend>报销参考日期</legend>
   <p>{String(reason||'请选择日期来源并核对原件')}</p>
   <div><label>日期来源<select aria-label="日期来源" value={draft.transaction_time_type} onChange={e=>select(e.target.value)}>
    <option value="">未指定</option>
    {Object.entries(dateLabels).filter(([k])=>k!=='completion'||completion||draft.transaction_time_type===k)
      .map(([k,label])=><option key={k} value={k}>{label}</option>)}
   </select></label></div>
   <div><label>报销参考日期<input aria-label="报销参考日期" value={draft.transaction_reference_time}
     placeholder="YYYY-MM-DD" onChange={e=>change(e.target.value,draft.transaction_time_type)}/></label></div>
   <button type="button" onClick={restore}>恢复自动选择</button>
   {Object.entries(dateLabels).filter(([k])=>k!=='completion'||completion).map(([k,label])=>{
     const matches=times.filter(t=>t.time_type===k);
     return <div key={k}><span>{label}</span>{matches.length?matches.map((t,i)=>
       <span key={i}><button type="button" onClick={()=>change(t.value,k)} title="采用为报销参考日期">{t.value.replace('T',' ')}</button>
        <button type="button" onClick={()=>locate(t.evidence)}>查看原件</button></span>):<span>未识别</span>}</div>;
   })}
   {amounts.filter(a=>a.review_reasons?.length).map((a,i)=><div key={i}>
    <small>{a.review_reasons?.join('；')}</small>
    <button type="button" onClick={()=>locate(a.evidence)}>查看原件</button>
    <button type="button" onClick={()=>setDraft({...draft,order_paid_amount:a.value})}>采用 ¥{a.value}</button>
   </div>)}
 </fieldset>;
}
