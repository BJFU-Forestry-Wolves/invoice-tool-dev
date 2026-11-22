import React,{useState} from 'react';
import {useWorkbench} from './modules/useWorkbench';
import {TableWorkflow} from './modules/TableWorkflow';
import {StandaloneWorkflow} from './modules/StandaloneWorkflow';
import {ModelPanel} from './modules/ModelPanel';
import {TaskLog} from './modules/TaskLog';
import {Dialogs} from './modules/Dialogs';
import {request,json,setCSRF} from './api';
import './live.css';
import './legacy-layout.css';
export function LiveWorkbench(){
 const c=useWorkbench();const [login,setLogin]=useState({username:'',password:''});
 if(!c.ready)return <p className="loading">正在启动票据工作台…</p>;
 if(!c.user)return <form className="login-card" onSubmit={e=>{e.preventDefault();c.run(async()=>{const user=await request('/api/v1/auth/login',{method:'POST',body:json(login)});setCSRF(user.csrf);await c.initialize();});}}><h1>票据工作台</h1><label>账号<input autoComplete="username" value={login.username} onChange={e=>setLogin({...login,username:e.target.value})}/></label><label>密码<input autoComplete="current-password" type="password" value={login.password} onChange={e=>setLogin({...login,password:e.target.value})}/></label><button>登录</button>{c.error&&<p className="error">{c.error}</p>}</form>;
 return <main className="legacy-app"><header><div><h1>报销附件整理工具</h1><p>表格关联整理，或无需 CSV 的独立识别、核对与整理。</p></div><div className="row"><span className="badge">0.2.3 · 移植未验收</span>{!window.desktop&&<><button onClick={()=>c.setDialog('password')}>修改密码</button><button onClick={()=>c.run(async()=>{await request('/api/v1/auth/logout',{method:'POST'});c.setUser(null);})}>退出</button></>}</div></header>
 <nav className="page-tabs"><button className={c.tab==='csv'?'active':''} onClick={()=>c.setTab('csv')}>表格关联整理</button><button className={c.tab==='standalone'?'active':''} onClick={()=>c.setTab('standalone')}>独立识别整理（无需 CSV）</button></nav>
 {c.error&&<p role="alert" className="error">{c.error}</p>}{c.message&&<p role="status" className="notice">{c.message}</p>}
 <div className="page-body">{c.tab==='csv'?<TableWorkflow c={c}/>:<StandaloneWorkflow c={c}/>}</div>
 <ModelPanel c={c}/><TaskLog c={c}/><Dialogs c={c}/>
 </main>;
}
