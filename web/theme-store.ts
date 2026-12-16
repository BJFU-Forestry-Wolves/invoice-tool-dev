import {useSyncExternalStore} from 'react';
import {defaultLibrary, defaultPreference, findTheme, listThemes, readSettings, readLibrary, putTheme, removeTheme,
  validateTheme, importTheme, exportTheme, themeTokens, DEFAULT_ID, type Mode, type Theme, type State, type Entry,
  type Library, type Preference, type Issue} from '../desktop/theme-engine.mjs';

export interface ThemeBridge {
  getTheme(): Promise<State>;
  setTheme(choice: Mode): Promise<State>;
  listThemes(): Promise<Entry[]>;
  validateTheme(theme: unknown): Promise<{theme?: Theme; issues: Issue[]}>;
  previewTheme(theme: Theme, choice: Mode): Promise<State>;
  cancelThemePreview(): Promise<State>;
  saveTheme(theme: Theme, id?: string): Promise<string>;
  applyTheme(id: string, choice: Mode): Promise<State>;
  deleteTheme(id: string): Promise<State>;
  importTheme(source: string): Promise<Theme>;
  exportTheme(theme: Theme): Promise<string>;
  onThemeChange(listener: (state: State) => void): () => void;
}

const desktop = window.desktop;
const key = 'invoice-workbench-theme';
const system = matchMedia('(prefers-color-scheme: dark)');
const root = document.documentElement;
const listeners = new Set<() => void>();
let library: Library = defaultLibrary();
let preference: Preference = defaultPreference();
let preview: {theme: Theme; choice: Mode} | undefined;
let ready = !desktop;

function read() {
  try {
    const source = localStorage.getItem(key);
    if (!source || source.length > 2 * 1024 * 1024) return;
    const stored = ['light','dark','system'].includes(source) ? source : JSON.parse(source);
    const nextLibrary = stored?.library ? readLibrary(stored.library) : defaultLibrary();
    ({library, preference} = readSettings(stored?.preference ?? stored, nextLibrary));
  } catch { /* A damaged browser profile is left in storage for recovery. */ }
}

function resolve(): State {
  const choice = preview?.choice ?? preference.choice;
  const resolved = choice === 'system' ? system.matches ? 'dark' : 'light' : choice;
  const theme = preview?.theme ?? findTheme(library, preference.activeId)!;
  return {choice, resolved, activeId: preference.activeId, theme, tokens: themeTokens(theme, resolved), previewing: Boolean(preview)};
}

if (!desktop) read();
let state = resolve();
let appliedKeys: string[] = [];
export const dataTokens = (tokens: Record<string, string>) => ({
  'data-theme-hover': tokens['hover-style'],
  'data-heading-prefix': tokens['heading-prefix'],
  'data-number-style': tokens['number-style'],
  'data-section-marker': tokens['section-marker'],
});

function apply(next: State) {
  state = next;
  ready = true;
  root.dataset.theme = next.resolved;
  for (const key of appliedKeys) if (!(key in next.tokens)) root.style.removeProperty('--custom-' + key);
  for (const [key, value] of Object.entries(next.tokens)) root.style.setProperty('--custom-' + key, value);
  appliedKeys = Object.keys(next.tokens);
  for (const [key, value] of Object.entries(dataTokens(next.tokens))) {
    if (value) root.setAttribute(key, value);
    else root.removeAttribute(key);
  }
  listeners.forEach(listener => listener());
}

if (desktop) {
  const overlay = (navigator as Navigator & {windowControlsOverlay?: EventTarget & {visible: boolean}}).windowControlsOverlay;
  if (overlay) {
    const update = () => root.toggleAttribute('data-window-controls', overlay.visible);
    update();
    overlay.addEventListener('geometrychange', update);
  }
  let received = false;
  desktop.onThemeChange(next => { received = true; apply(next); });
  desktop.getTheme().then(next => { if (!received) apply(next); }).catch(() => { if (!received) apply(resolve()); });
} else {
  apply(state);
  system.addEventListener('change', () => { if (state.choice === 'system') apply(resolve()); });
  window.addEventListener('storage', event => {
    if (event.key !== key && event.key !== null) return;
    library = defaultLibrary();
    preference = defaultPreference();
    preview = undefined;
    read();
    apply(resolve());
  });
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};
export const useThemeState = () => useSyncExternalStore(subscribe, () => state);
export const themeReady = () => ready;

function persist() {
  apply(resolve());
  try { localStorage.setItem(key, JSON.stringify({library, preference})); }
  catch { /* The selection still works for the current tab. */ }
  return state;
}

const browser: ThemeBridge = {
  async getTheme() { return state; },
  async setTheme(choice) { preference = {...preference, choice}; preview = undefined; return persist(); },
  async listThemes() { return listThemes(library); },
  async validateTheme(theme) { return validateTheme(theme); },
  async previewTheme(theme, choice) {
    const checked = validateTheme(theme).theme;
    if (!checked) throw new Error('请先修正主题校验问题');
    preview = {theme: checked, choice};
    apply(resolve());
    return state;
  },
  async cancelThemePreview() { preview = undefined; apply(resolve()); return state; },
  async saveTheme(theme, id) {
    if (id && !Object.hasOwn(library.themes, id)) throw new Error('请选择可编辑的主题');
    const next = id ?? 'user-' + crypto.randomUUID();
    library = putTheme(library, next, theme);
    persist();
    return next;
  },
  async applyTheme(activeId, choice) {
    if (!findTheme(library, activeId)) throw new Error('主题不存在');
    preference = {...preference, activeId, choice};
    preview = undefined;
    return persist();
  },
  async deleteTheme(id) {
    library = removeTheme(library, id);
    if (preference.activeId === id) preference = {...preference, activeId: DEFAULT_ID};
    preview = undefined;
    return persist();
  },
  async importTheme(source) { return importTheme(source); },
  async exportTheme(theme) { return exportTheme(theme); },
  onThemeChange(listener) { return subscribe(() => listener(state)); },
};

export const themes = desktop ?? browser;
