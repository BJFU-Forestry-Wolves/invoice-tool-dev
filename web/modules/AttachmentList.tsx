import {HelpTip} from './HelpTip';
import {useState,useRef,useEffect,useMemo} from 'react';
import type {Workbench} from './useWorkbench';
import {kinds} from './useWorkbench';
import {dateLabels} from './ReferenceEditor';
import {useThemeState} from '../theme-store';
import {platform} from '../platform';
export function AttachmentList({c}:{c:Workbench}){
 const viewport=useRef<HTMLDivElement>(null);const [scroll,setScroll]=useState(0),[height,setHeight]=useState(260);
 useEffect(()=>{const node=viewport.current;if(!node)return;const observer=new ResizeObserver(([e])=>setHeight(e.contentRect.height));observer.observe(node);return()=>observer.disconnect();},[]);
 useEffect(()=>{setScroll(0);if(viewport.current)viewport.current.scrollTop=0;},[c.offset,c.query,c.ws?.id]);
 const rowHeight=Number.parseInt(useThemeState().tokens['row-height']||'34',10);
 const start=Math.max(0,Math.floor(scroll/rowHeight)-5),end=Math.min(c.rows.length,Math.ceil((scroll+height)/rowHeight)+5);
 const groups=c.ws?.groups;
 const memberships=useMemo(()=>{
  const result=new Map<string,{label:string;id:string}>();
  groups?.forEach((group:{valid:boolean;group_id:string;file_ids:string[]},index:number)=>{
   if(group.valid) for(const id of group.file_ids) result.set(id,{label:'业务组 '+(index+1),id:group.group_id});
  });
  return result;
 },[groups]);
 const labels=['来源文件','业务组','类型','确认状态','主要问题','报销参考日期','日期来源','订单实付款','发票价税合计','票面商品原文','规范名称','核验状态'];
 return <section className="attachment-list" aria-label="附件清单"><h2 className="pane-title">附件清单</h2><div className="row list-search"><input aria-label="搜索附件" placeholder="搜索来源文件" value={c.query} onChange={e=>{c.setQuery(e.target.value);c.setOffset(0);}}/><HelpTip label="搜索附件">按来源文件名或已识别字段查找附件，从第一页展示匹配结果。</HelpTip><select aria-label="文档类型筛选" value={c.filter.kind} onChange={e=>{c.setFilter({...c.filter,kind:e.target.value});c.setOffset(0);}}><option value="all">全部类型</option>{Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select><HelpTip label="文档类型筛选">只查看指定类型的附件。文档类型可在核验窗口中修正。</HelpTip><select aria-label="状态筛选" value={c.filter.state} onChange={e=>{c.setFilter({...c.filter,state:e.target.value});c.setOffset(0);}}>{Object.entries({all:'全部状态',reviewed:'已确认',unreviewed:'待核对',excluded:'已排除',inactive:'来源失效',duplicate:'重复',abnormal:'异常'}).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select><HelpTip label="状态筛选">按确认、排除、来源或识别异常等状态缩小范围。</HelpTip><button onClick={()=>c.setSelected(c.rows.map(r=>r.id))}>选择本页</button><HelpTip label="清单筛选">类型与状态筛选可以同时使用。选择本页只选中当前页的附件。</HelpTip></div>
 <div className="list-scroll" ref={viewport} onScroll={e=>setScroll(e.currentTarget.scrollTop)}><div className="full-table"><div className="full-row full-head">{labels.map(label=><span key={label}>{label}</span>)}</div><div style={{height:c.rows.length*rowHeight,position:'relative'}}>{c.rows.slice(start,end).map((row,index)=>{
 const values=row.values, membership=memberships.get(row.id);const cells=[kinds[row.kind],row.excluded?'已排除':row.reviewed?'已确认':'待核对',row.issues?.join('；'),String(('transaction_reference_time' in values?values.transaction_reference_time:values.payment_time)||'').slice(0,10),c.ws?.association_settings?.date_rules?.show_source===false?'':values.time_match_method==='manual'?'人工':dateLabels[values.transaction_time_type]||'',values.order_paid_amount,values.invoice_amount,values.items?.join('、'),values.normalized_items?.join('、'),values.item_verification?.label||''];
 return <div data-row role="row" aria-selected={c.selected.includes(row.id)} tabIndex={0} key={row.id} className={'full-row'+(c.selected.includes(row.id)?' selected':'')} style={{position:'absolute',top:(start+index)*rowHeight}} onClick={e=>{if(e.shiftKey){const a=c.rows.findIndex(r=>r.id===c.fid),b=start+index;c.setSelected(c.rows.slice(Math.max(0,Math.min(a,b)),Math.max(a,b)+1).map(r=>r.id));return;}c.setSelected(e.ctrlKey?(c.selected.includes(row.id)?c.selected.filter(id=>id!==row.id):[...c.selected,row.id]):[row.id]);}} onDoubleClick={e=>{if(!e.ctrlKey&&!e.shiftKey){c.setSelected([row.id]);c.openReview(row.id);}}} onContextMenu={e=>{e.preventDefault();c.setSelected([row.id]);c.setDialog('source');}} onKeyDown={e=>{if(e.target!==e.currentTarget)return;if(e.key===' '){e.preventDefault();c.openLarge(row.id);}if(e.key==='Enter'&&e.ctrlKey&&platform.capabilities.localSourceActions)c.sourceAction('open',row.id);else if(e.key==='Enter')c.openReview(row.id);}}>
 <span title={row.name}><input type="checkbox" aria-label={'选择 '+row.name} checked={c.selected.includes(row.id)} onClick={e=>e.stopPropagation()} onDoubleClick={e=>e.stopPropagation()} onChange={e=>c.setSelected(e.target.checked?[...c.selected,row.id]:c.selected.filter(id=>id!==row.id))}/><span className="theme-record-number theme-row-number" aria-label="清单行号">{c.offset+start+index+1}</span>{row.name}</span><span title={membership?.id}>{membership?.label||'未分组'}</span>{cells.map((value,i)=><span title={String(value||'')} key={i} className={i === 5 || i === 6 ? "numeric" : undefined}>{value||'—'}</span>)}</div>;
 })}</div></div>{!c.rows.length&&<div className="empty">{c.ws?'导入原件后开始扫描识别':'请先创建或打开工作区'}</div>}</div>
 <div className="row pagination"><button disabled={!c.offset} onClick={()=>c.setOffset(Math.max(0,c.offset-500))}>上一页</button><span>{c.total?c.offset+1:0}～{Math.min(c.offset+c.rows.length,c.total)} / {c.total}</span><button disabled={c.offset+500>=c.total} onClick={()=>c.setOffset(c.offset+500)}>下一页</button></div></section>;
}
