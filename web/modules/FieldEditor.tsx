import {fields,kinds,arrays} from './useWorkbench';
import {HelpTip} from './HelpTip';

export type Draft=Record<string,string>;
const fieldHelp:Record<string,string>={
 invoice_amount:'填写发票上的价税合计金额，用于核对发票和报销金额。',
 order_paid_amount:'填写订单实际支付金额，用于关联发票与订单。',
 invoice_number:'填写发票上的完整号码，用于检查重复发票。',
 invoice_date:'填写发票开具日期，格式为 YYYY-MM-DD。',
 transaction_reference_time:'填写用于关联订单和发票的时间，并选择对应的时间类型。',
 merchant:'填写订单页面显示的商家名称。',
 seller:'填写发票上显示的销售方名称。',
 items:'逐行填写票面商品原文，每行一项。',
 normalized_items:'逐行填写用于汇总的规范商品名称，每行一项。',
 order_numbers:'逐行填写订单编号，每行一个。'
};

export function FieldEditor({draft,setDraft,disabled}:{draft:Draft;setDraft:(draft:Draft)=>void;disabled:boolean}){
 const change=(name:string,value:string)=>setDraft({...draft,[name]:value});
 return <fieldset className="field-editor" disabled={disabled}><legend>修正识别结果</legend>
  <div><label>文档类型<select aria-label="文档类型" value={draft.kind} onChange={e=>change('kind',e.target.value)}>{Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label><HelpTip label="文档类型">类型决定需要提取哪些字段。更改类型时会从现有 OCR 缓存重新提取。</HelpTip></div>
  {Object.entries(fields).map(([key,label])=><div key={key}><label>{label}{arrays.includes(key)?<textarea aria-label={label} value={draft[key]} onChange={e=>change(key,e.target.value)}/>:<input aria-label={label} value={draft[key]} onChange={e=>change(key,e.target.value)}/>}</label><HelpTip label={label}>{fieldHelp[key]}</HelpTip></div>)}
  <div><label>交易时间类型<select aria-label="交易时间类型" value={draft.transaction_time_type} onChange={e=>change('transaction_time_type',e.target.value)}><option value="">未识别/未指定</option><option value="payment">付款时间</option><option value="purchase">订购时间</option></select></label><HelpTip label="交易时间类型">根据原件选择参考时间对应的事件。</HelpTip></div>
 </fieldset>;
}

export function Evidence({anchors=[]}:{anchors?:any[]}){
 return <div className="evidence-details">{anchors.map((a,i)=><details key={i}><summary>{a.field} · {a.message}</summary><p>{a.original} {a.other}</p>{a.sources?.map((s:any,j:number)=><p key={j}>{s.source}: {s.text}</p>)}<p>{a.basis?.join('；')}</p></details>)}</div>;
}
