import {useSyncExternalStore} from 'react';
import {platform, type ThemeAdapter} from './platform';
import {
  DEFAULT_ID,
  defaultLibrary,
  defaultPreference,
  findTheme,
  themeTokens,
  type State,
} from './platform/theme-engine';

export type ThemeBridge = ThemeAdapter;

const root = document.documentElement;
const listeners = new Set<() => void>();
const system = matchMedia('(prefers-color-scheme: dark)');

function fallbackState(): State {
  const library = defaultLibrary();
  const preference = defaultPreference();
  const resolved = preference.choice === 'system' ? (system.matches ? 'dark' : 'light') : preference.choice;
  const theme = findTheme(library, DEFAULT_ID)!;
  return {
    choice: preference.choice,
    resolved,
    activeId: preference.activeId,
    theme,
    tokens: themeTokens(theme, resolved),
    previewing: false,
  };
}

const initialState = platform.theme.getInitialState();
let state: State = initialState ?? fallbackState();
let ready = !platform.capabilities.asyncThemeBootstrap;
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

if (platform.capabilities.windowControlsOverlay) {
  const overlay = (navigator as Navigator & {windowControlsOverlay?: EventTarget & {visible: boolean}}).windowControlsOverlay;
  if (overlay) {
    const update = () => root.toggleAttribute('data-window-controls', overlay.visible);
    update();
    overlay.addEventListener('geometrychange', update);
  }
}

let received = false;
platform.theme.onThemeChange(next => {
  received = true;
  apply(next);
});

if (initialState) {
  apply(initialState);
} else if (platform.capabilities.asyncThemeBootstrap) {
  platform.theme.getTheme()
    .then(next => { if (!received) apply(next); })
    .catch(() => { if (!received) apply(fallbackState()); });
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

export const useThemeState = () => useSyncExternalStore(subscribe, () => state);
export const themeReady = () => ready;
export const themes = platform.theme;
