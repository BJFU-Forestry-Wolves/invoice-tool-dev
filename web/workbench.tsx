import {useState} from 'react';
import {useWorkbench} from './modules/useWorkbench';
import {TableWorkflow} from './modules/TableWorkflow';
import {StandaloneWorkflow} from './modules/StandaloneWorkflow';
import {ModelPanel} from './modules/ModelPanel';
import {TaskLog} from './modules/TaskLog';
import {Dialogs} from './modules/Dialogs';
import {request, json, setCSRF} from './api';
import {platform} from './platform';
import {ThemeSelect} from './theme';
import {VlmSettings} from './modules/VlmSettings';
import {UpdateBanner, UpdateEntry, UpdatePanel, useUpdates} from './modules/UpdateSettings';
import './legacy-layout.css';

export function LiveWorkbench() {
  const c = useWorkbench();
  const updates = useUpdates(c.ready && Boolean(c.user));
  const [login, setLogin] = useState({username: '', password: ''});
  if (!c.ready) return <p className="loading" role="status">正在启动票据工作台…</p>;
  if (!c.user) return <main className="workbench login-screen">
    <form className="login-card" onSubmit={event => {
      event.preventDefault();
      c.run(async () => {
        const user = await request('/api/v1/auth/login', {method: 'POST', body: json(login)});
        setCSRF(user.csrf);
        await c.initialize();
      });
    }}>
      <header className="login-heading"><h1>票据工作台</h1><ThemeSelect /></header>
      <label>账号<input autoComplete="username" value={login.username} onChange={event => setLogin({...login, username: event.target.value})} /></label>
      <label>密码<input autoComplete="current-password" type="password" value={login.password} onChange={event => setLogin({...login, password: event.target.value})} /></label>
      <button className="primary">登录</button>
      {c.error && <p className="error" role="alert">{c.error}</p>}
    </form>
  </main>;

  return <main className="workbench">
    <header className="command-bar">
      <h1><span className="theme-kicker" aria-hidden="true">WORKBENCH</span>票据工作台</h1>
      <nav className="page-tabs" aria-label="整理流程">
        <button aria-pressed={c.tab === 'csv'} onClick={() => c.setTab('csv')}>表格关联整理</button>
        <button aria-pressed={c.tab === 'standalone'} onClick={() => c.setTab('standalone')}>独立识别整理（无需 CSV）</button>
      </nav>
      <div className="row command-actions">
        <ThemeSelect />
        <VlmSettings />
        <UpdateEntry updates={updates} />
        {platform.capabilities.sessionAuth && <>
          <button onClick={() => c.setDialog('password')}>修改密码</button>
          <button onClick={() => c.run(async () => {
            await request('/api/v1/auth/logout', {method: 'POST'});
            c.setUser(null);
          })}>退出</button>
        </>}
      </div>
    </header>
    <div className="workbench-stage">
      <UpdateBanner c={c} updates={updates} />
      <div className="workbench-body">
        {c.error && <p role="alert" className="error">{c.error}</p>}
        {c.message && <p role="status" className="notice">{c.message}</p>}
        <div className="page-body">{c.tab === 'csv' ? <TableWorkflow c={c} /> : <StandaloneWorkflow c={c} />}</div>
        <ModelPanel c={c} />
      </div>
      <TaskLog c={c} />
      <UpdatePanel c={c} updates={updates} />
    </div>
    <Dialogs c={c} />
  </main>;
}
