import {HelpTip} from './modules/HelpTip';
import {useEffect, useState} from 'react';
import './theme.css';

export type Theme = 'system' | 'light' | 'dark';
export type Appearance = {choice: Theme; resolved: Exclude<Theme, 'system'>};
const key = 'invoice-workbench-theme';

function browserTheme(): Theme {
  try {
    const stored = localStorage.getItem(key);
    if (stored === 'light' || stored === 'dark') return stored;
  } catch {}
  return 'system';
}

function applyBrowserTheme(theme: Theme) {
  if (theme === 'system') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
}

if (window.desktop) {
  const overlay = (navigator as Navigator & {windowControlsOverlay?: EventTarget & {visible: boolean}}).windowControlsOverlay;
  if (overlay) {
    const applyOverlay = () => {
      document.documentElement.toggleAttribute('data-window-controls', overlay.visible);
    };
    overlay.addEventListener('geometrychange', applyOverlay);
    applyOverlay();
  }

  // A preview has no selector but still listens to changes from the parent window.
  const apply = (state: Appearance) => applyBrowserTheme(state.resolved);
  window.desktop.onThemeChange(apply);
  window.desktop.getTheme().then(apply).catch(() => {});
} else {
  applyBrowserTheme(browserTheme());
}

export function ThemeSelect() {
  const desktop = window.desktop;
  const [theme, setTheme] = useState<Theme>(() => desktop ? 'system' : browserTheme());
  const [busy, setBusy] = useState(Boolean(desktop));
  const [error, setError] = useState('');

  useEffect(() => {
    if (!desktop) {
      const sync = (event: StorageEvent) => {
        if (event.key !== key && event.key !== null) return;
        const next = browserTheme();
        applyBrowserTheme(next);
        setTheme(next);
      };
      window.addEventListener('storage', sync);
      return () => window.removeEventListener('storage', sync);
    }
    let active = true;
    desktop.getTheme().then(next => {
      if (active) setTheme(next.choice);
    }).catch(() => {
      if (active) setError('无法读取外观设置');
    }).finally(() => {
      if (active) setBusy(false);
    });
    return () => { active = false; };
  }, [desktop]);

  async function change(next: Theme) {
    setError('');
    if (desktop) {
      setBusy(true);
      try {
        const saved = await desktop.setTheme(next);
        applyBrowserTheme(saved.resolved);
        setTheme(saved.choice);
      } catch {
        setError('无法保存外观设置');
      } finally {
        setBusy(false);
      }
      return;
    }
    setTheme(next);
    applyBrowserTheme(next);
    try {
      localStorage.setItem(key, next);
    } catch {
      setError('外观设置仅在当前页面生效');
    }
  }

  return <div className="row"><label className="theme-select">
    <span>外观</span>
    <select aria-label="外观" value={theme} disabled={busy} onChange={event => void change(event.target.value as Theme)}>
      <option value="system">跟随系统</option>
      <option value="light">日间</option>
      <option value="dark">夜间</option>
    </select>
    {error && <span className="theme-error" role="status">{error}</span>}
  </label><HelpTip label="外观">选择跟随系统、日间或夜间配色。桌面主窗口和核验窗口使用相同的外观。</HelpTip></div>;
}
