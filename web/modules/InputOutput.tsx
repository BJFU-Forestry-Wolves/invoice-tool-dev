import {HelpTip} from './HelpTip';
import {useRef,useState} from 'react';
import type {Workbench} from './useWorkbench';
import {platform} from '../platform';

export function InputOutput({c,csv=false}:{c:Workbench;csv?:boolean}){
 const upload=useRef<HTMLInputElement>(null),folder=useRef<HTMLInputElement>(null),legacy=useRef<HTMLInputElement>(null);
 const [dragActive,setDragActive]=useState(false);
 const canDrop=Boolean(c.ws&&!c.busy&&platform.capabilities.directoryDropUpload);
 return <fieldset className="paths" data-drag-active={dragActive||undefined}
  onDragOver={e=>{if(!canDrop)return;e.preventDefault();setDragActive(true);}}
  onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node|null))setDragActive(false);}}
  onDrop={e=>{e.preventDefault();setDragActive(false);if(canDrop)void c.uploadDropped(e.dataTransfer);}}>
 <legend>输入与输出</legend>
 {csv&&<div className="path-row"><label htmlFor="csv-source">CSV 数据表</label><select id="csv-source" aria-label="选择CSV" value={c.csv} onChange={e=>c.setCsv(e.target.value)}><option value="">选择已导入 CSV</option>{c.ws?.input_files?.filter((f:string)=>f.toLowerCase().endsWith('.csv')).map((f:string)=><option key={f}>{f}</option>)}</select><button disabled={!c.ws||c.busy} onClick={()=>upload.current?.click()}>选择 CSV…</button><HelpTip label="CSV 数据表">选择已导入的 CSV，为整理、日期识别和支付信息识别提供行数据。</HelpTip></div>}
 <div className="path-row"><label>{csv?'附件根目录':'输入目录'}</label><input aria-label="输入目录" readOnly value={c.inputPath||c.ws?.input_root||''} placeholder="先创建工作区，再导入附件目录"/><button disabled={!c.ws||c.busy} onClick={()=>platform.capabilities.localInputDirectory?c.importLocal():folder.current?.click()}>导入文件夹</button><HelpTip label="输入目录">导入该目录中的附件，应用在独立工作区中保留原件副本。</HelpTip></div>
 <div className="path-row"><label>结果保存目录</label><input aria-label="结果保存目录" readOnly value={c.outputPath||c.ws?.output_root||''} placeholder={platform.capabilities.localOutputDirectory?'选择目录；每次导出创建新结果批次':'浏览器通过下载保存结果'}/><button disabled={!platform.capabilities.localOutputDirectory||c.busy} onClick={c.chooseOutput}>选择目录…</button><HelpTip label="结果保存目录">桌面版将导出结果保存到此目录下，浏览器版直接下载结果。</HelpTip></div>
 <div className="row"><button disabled={!c.ws||c.busy} onClick={()=>upload.current?.click()}>上传附件</button><button onClick={()=>c.setDialog('create')}>＋ 新建工作区</button><select aria-label="当前工作区" value={c.ws?.id||''} onChange={e=>c.run(()=>c.choose(e.target.value))}><option value="">打开工作区</option>{c.spaces.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}</select><HelpTip label="当前工作区">切换当前附件、OCR 结果、业务组和报销设置所属的工作区。</HelpTip><button disabled={!c.ws||c.busy} onClick={()=>legacy.current?.click()}>打开旧工作区</button><button disabled={!c.ws} onClick={c.saveWorkspace}>保存工作区副本</button></div>
 <input hidden multiple type="file" ref={upload} onChange={e=>{c.uploadFiles(e.target.files);e.target.value='';}}/>
 <input hidden multiple type="file" ref={node=>{folder.current=node;node?.setAttribute('webkitdirectory','');}} onChange={e=>{c.uploadFiles(e.target.files);e.target.value='';}}/>
 <input hidden type="file" accept=".json" ref={legacy} onChange={e=>{const file=e.target.files?.[0];if(file)c.importLegacy(file);e.target.value='';}}/>
 </fieldset>;
}
