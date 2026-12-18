import {HelpTip} from './HelpTip';
import {useState} from 'react';
import {download,request,json} from '../api';
import {platform} from '../platform';
import type {Workbench} from './useWorkbench';
import {ReviewPanel} from './ReviewWindow';
import {GroupAudit} from './MatchingPanel';
import {ReportSettings} from './ReportSettings';
import {Preview} from './Preview';

function Metadata({c}:{c:Workbench}){
 const initUploader=c.detail?.business_metadata?.uploader||'',initPurpose=c.detail?.business_metadata?.purpose||'';
 const [uploader,setUploader]=useState(initUploader),[purpose,setPurpose]=useState(initPurpose);
 const dirty=uploader!==initUploader||purpose!==initPurpose;
 return <div data-dirty={dirty?'true':undefined}><label>上传人<input value={uploader} onChange={e=>setUploader(e.target.value)}/></label><HelpTip label="上传人">设置所选附件的报销上传人。</HelpTip><label>用途（事项）<input value={purpose} onChange={e=>setPurpose(e.target.value)}/></label><HelpTip label="用途">填写所选附件对应的报销事由。</HelpTip><button disabled={c.busy} onClick={()=>c.submit('metadata',{file_ids:c.selected,values:{uploader,purpose}})}>保存报销信息</button></div>;
}
export function Dialogs({c}:{c:Workbench}){
 const [name,setName]=useState('新工作区');
 const [password,setPassword]=useState('');
 const titles:Record<string,string>={create:'新建工作区',audit:'业务组审查',settings:'报销表设置与预览',metadata:'报销信息',source:'原件操作',template:'命名格式说明',password:'修改密码',plan:'整理预览'};
 return <>{c.review&&<div className="modal-backdrop"><section role="dialog" aria-label="OCR 核验" aria-modal="true" className="review-modal">
  <ReviewPanel key={c.review.wid+'/'+c.review.fid} {...c.review} onClose={()=>c.setReview(null)} onWorkspaceChange={wid=>c.run(()=>c.syncReview(wid))}/>
 </section></div>}{c.large&&c.ws&&c.detail&&<Preview wid={c.ws.id} fid={c.fid} detail={c.detail} large onClose={()=>c.setLarge(false)}/>}
 {c.dialog&&<div className="modal-backdrop" onKeyDown={e=>{if(e.key==='Escape')c.setDialog('');}}><section role="dialog" aria-label={titles[c.dialog]} className={'dialog-card '+(['settings','audit'].includes(c.dialog)?'wide':'')}><div className="row"><h2>{titles[c.dialog]}</h2><span className="spacer"/><button onClick={()=>c.setDialog('')}>关闭</button></div>
 {c.error&&<p role="alert" className="error">{c.error}</p>}{c.message&&<p role="status">{c.message}</p>}
 {c.dialog==='create'&&<form onSubmit={e=>{e.preventDefault();c.run(()=>c.create(name));}}><label>工作区名称<input autoFocus aria-label="工作区名称" required maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label><HelpTip label="工作区名称">用于识别独立存放的附件和整理结果。</HelpTip><button type="submit">创建工作区</button></form>}
 {c.dialog==='password'&&<form onSubmit={e=>{e.preventDefault();c.run(async()=>{await request('/api/v1/auth/password',{method:'POST',body:json({username:c.user.username,password})});setPassword('');c.setDialog('');c.setUser(null);});}}><label>新密码<input type="password" minLength={12} required value={password} onChange={e=>setPassword(e.target.value)}/></label><HelpTip label="新密码">新密码至少需要 12 个字符，保存后需重新登录。</HelpTip><button type="submit">保存新密码</button></form>}
 {c.dialog==='audit'&&<GroupAudit c={c}/>}{c.dialog==='settings'&&<ReportSettings c={c}/>}{c.dialog==='metadata'&&<Metadata c={c}/>}
 {c.dialog==='plan'&&<><p>正式整理按本次预览复制附件，不自动重新关联。字段、来源或布局变化后必须重新生成预览。</p><button onClick={()=>c.setDialog('settings')}>调整目录布局（保存后重新预览）</button><div className="report-preview">{c.job?.result?.operations?.map((op:any)=><p key={op.file_id}>正式序号：{op.sequence||'无'} · {op.inclusion}<br/>{op.sources?.join('；')} → {op.destination}</p>)}</div><button className="primary" disabled={c.busy||!c.job?.result?.plan_id||c.job.result.revision!==c.ws?.revision} onClick={()=>c.submit('execute_plan',{plan_id:c.job.result.plan_id})}>正式整理（仅复制附件）</button></>}
 {c.dialog==='template'&&<><p>扩展名自动保留，编号和附件标记决定文件排序。按原版命名模板规则校验。</p><code>{c.csvTemplate}</code><p>支持模板字段：{c.templateFields.map(name=>'{'+name+'}').join('、')}</p></>}
 {c.dialog==='source'&&<div className="source-actions"><button disabled={!c.fid} onClick={()=>c.run(()=>download(`/api/v1/workspaces/${c.ws.id}/documents/${c.fid}/original`,c.rows.find(r=>r.id===c.fid)?.name||'original'))}>下载原件副本</button>{platform.capabilities.localSourceActions&&<>{['open','reveal','copy'].map((action,i)=><button key={action} onClick={()=>c.sourceAction(action)}>{['外部打开','定位副本目录','复制副本路径'][i]}</button>)}<button disabled={c.busy} onClick={c.relocate}>重新定位原件</button></>}</div>}
 </section></div>}</>;
}
