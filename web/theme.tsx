import {useRef, useState} from 'react';
import type {Mode} from '../desktop/theme-engine.mjs';
import {themeReady, themes, useThemeState} from './theme-store';
import {ThemeEditor} from './modules/ThemeEditor';
import './theme.css';
import './theme-v2.css';

export const modeNames = {system: '跟随系统', light: '日间', dark: '夜间'};

export function ThemeMode({label, value, onChange, disabled}: {
  label: string; value: Mode; onChange: (mode: Mode) => void; disabled?: boolean;
}) {
  return <select aria-label={label} value={value} disabled={disabled} onChange={event => onChange(event.target.value as Mode)}>
    {Object.entries(modeNames).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
  </select>;
}

export function ThemeSelect() {
  const state = useThemeState();
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState(false);
  return <div className="row">
    <label className="theme-select"><span>外观</span><ThemeMode label="外观" value={state.choice}
      disabled={!themeReady() || open} onChange={choice => {
        setError(false);
        void themes.setTheme(choice).catch(() => setError(true));
      }}/></label>
    <button type="button" disabled={!themeReady()} onClick={() => {
      setOpen(true);
      dialog.current?.showModal();
    }}>外观与主题</button>
    {error && <span className="theme-error" role="status">无法保存显示模式</span>}
    <dialog ref={dialog} className="appearance-editor theme-editor" aria-labelledby="theme-editor-title"
      onKeyDown={event => {
        if (event.key === 'Enter' && event.target instanceof HTMLInputElement && event.target.type !== 'file') event.preventDefault();
      }}
      onClose={() => { setOpen(false); }}>
      {open && <ThemeEditor initial={state} close={() => dialog.current?.close()}/>}
    </dialog>
  </div>;
}
