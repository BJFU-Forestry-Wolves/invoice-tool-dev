import type {Workbench} from './useWorkbench';
import {InputOutput} from './InputOutput';
export function TableWorkflow({c}:{c:Workbench}){
 return <section className="table-workflow"><InputOutput c={c} csv/>
 <fieldset><legend>文件命名格式</legend><div className="row"><input className="grow" aria-label="命名模板" value={c.csvTemplate} onChange={e=>c.setCsvTemplate(e.target.value)}/><button onClick={()=>c.setDialog('template')}>说明…</button></div><small>扩展名自动保留；建议包含编号和附件标记，避免文件重名。</small></fieldset>
 <fieldset><legend>处理任务</legend>{Object.entries({organize:'整理并重命名附件',order_date:'识别订单下单日期并生成 Excel',payment_info:'识别支付信息并生成 Excel'}).map(([key,label])=><label className="check-row" key={key}><input type="checkbox" checked={c.csvTasks[key as keyof typeof c.csvTasks]} onChange={e=>c.setCsvTasks({...c.csvTasks,[key]:e.target.checked})}/>{label}</label>)}</fieldset>
 <div className="row"><label><input type="checkbox" checked={c.dryRun} onChange={e=>c.setDryRun(e.target.checked)}/>附件整理仅预演</label><label><input type="checkbox" checked={c.onlyChanged} onChange={e=>c.setOnlyChanged(e.target.checked)}/>OCR 仅处理新增或变化文件</label><label><input type="checkbox" checked={c.force} onChange={e=>c.setForce(e.target.checked)}/>强制重新 OCR</label><button disabled={!c.ws||c.busy} onClick={()=>c.submit('clear_cache')}>清除 OCR 缓存</button><span className="spacer"/><button className="primary" disabled={!c.csv||c.busy||c.modelBusy||!Object.values(c.csvTasks).some(Boolean)} onClick={()=>c.submit('csv',{csv_name:c.csv,dry_run:c.dryRun,...c.csvTasks,force:c.force,only_changed:c.onlyChanged,name_template:c.csvTemplate})}>开始处理</button></div>
 </section>;
}
