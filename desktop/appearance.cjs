const {app, BrowserWindow, ipcMain, nativeTheme} = require('electron');
const fs = require('node:fs/promises');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const engine = require('./theme-engine.mjs');

const useOverlay = process.platform === 'win32' && !process.env.INVOICE_BENCHMARK;
let preference = engine.defaultPreference();
let library = engine.defaultLibrary();
let preview;

function state() {
  const resolved = nativeTheme.shouldUseDarkColors ? 'dark' : 'light';
  const theme = preview?.theme ?? engine.findTheme(library, preference.activeId);
  return {
    choice: preview?.choice ?? preference.choice, resolved, activeId: preference.activeId, theme,
    tokens: engine.themeTokens(theme, resolved), previewing: Boolean(preview),
  };
}

function windowAppearance() {
  const {resolved, tokens} = state();
  const dark = resolved === 'dark';
  const highContrast = nativeTheme.shouldUseHighContrastColors;
  const backgroundColor = highContrast ? (dark ? '#000000' : '#ffffff') : tokens.paper;
  if (!useOverlay) return {backgroundColor};
  return {
    backgroundColor, autoHideMenuBar: true, titleBarStyle: 'hidden',
    titleBarOverlay: {
      color: highContrast ? backgroundColor : tokens.command,
      symbolColor: highContrast ? (dark ? '#ffffff' : '#000000') : tokens['command-ink'],
      height: 40,
    },
  };
}

async function readProfile(file, limit) {
  const handle = await fs.open(file, 'r');
  try {
    const buffer = Buffer.alloc(limit + 1);
    let total = 0;
    while (total < buffer.length) {
      const {bytesRead} = await handle.read(buffer, total, buffer.length - total, total);
      if (!bytesRead) break;
      total += bytesRead;
    }
    if (total > limit) throw new Error('主题配置过大');
    return JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(buffer.subarray(0, total)));
  } finally { await handle.close(); }
}

async function initializeAppearance(isTrusted) {
  const folder = app.getPath('userData');
  const preferenceFile = path.join(folder, 'appearance.json');
  const libraryFile = path.join(folder, 'themes.json');
  const damaged = new Set();
  async function commit(file, value) {
    await fs.mkdir(folder, {recursive: true});
    const temp = file + '.' + randomUUID() + '.tmp';
    try {
      if (damaged.has(file)) {
        await fs.copyFile(file, file + '.corrupt-' + randomUUID());
        damaged.delete(file);
      }
      await fs.writeFile(temp, JSON.stringify(value), {encoding: 'utf8', flag: 'wx'});
      await fs.rename(temp, file);
    } finally {
      await fs.rm(temp, {force: true}).catch(() => {});
    }
  }

  try { library = engine.readLibrary(await readProfile(libraryFile, engine.LIBRARY_LIMIT)); }
  catch (error) { if (error.code !== 'ENOENT') damaged.add(libraryFile); }
  try {
    const stored = await readProfile(preferenceFile, engine.THEME_LIMIT);
    const result = engine.readSettings(stored, library);
    const previous = library;
    library = result.library;
    preference = result.preference;
    if (stored?.version !== 2) {
      try {
        if (result.library !== previous) await commit(libraryFile, library);
        await commit(preferenceFile, preference);
      } catch { /* Migration can retry on the next startup. */ }
    }
  } catch (error) { if (error.code !== 'ENOENT') damaged.add(preferenceFile); }
  nativeTheme.themeSource = preference.choice;

  function broadcast() {
    const current = state(), appearance = windowAppearance();
    for (const window of BrowserWindow.getAllWindows()) {
      if (window.isDestroyed() || window.webContents.isDestroyed()) continue;
      window.setBackgroundColor(appearance.backgroundColor);
      if (appearance.titleBarOverlay) {
        try { window.setTitleBarOverlay(appearance.titleBarOverlay); }
        catch { /* A temporary window can use the native frame. */ }
      }
      window.webContents.send('appearance:changed', current);
    }
  }
  nativeTheme.on('updated', broadcast);

  const resetPreview = () => {
    if (!preview) return;
    const {detach} = preview;
    preview = undefined;
    detach();
  };
  const refresh = () => {
    nativeTheme.themeSource = preview?.choice ?? preference.choice;
    broadcast();
    return state();
  };
  const requireReader = (event, startup = false) => {
    if (!isTrusted(event, startup)) throw new Error('外观接口不可用');
  };
  const requireEditor = event => {
    requireReader(event);
    const {searchParams} = new URL(event.senderFrame.url);
    if (searchParams.has('review') || searchParams.has('preview')) throw new Error('请在工作台编辑主题');
  };
  const safeChoice = value => {
    if (!engine.CHOICES.includes(value)) throw new Error('无效的显示模式');
    return value;
  };
  let pending = Promise.resolve();
  const handle = (name, callback, mutates = false) => {
    ipcMain.handle('appearance:' + name, (event, ...args) => {
      requireEditor(event);
      if (!mutates) return callback(event, ...args);
      const result = pending.then(() => {
        requireEditor(event);
        return callback(event, ...args);
      });
      pending = result.catch(() => {});
      return result;
    });
  };
  ipcMain.handle('appearance:get', event => { requireReader(event, true); return state(); });
  handle('list', () => engine.listThemes(library));
  handle('validate', (_, value) => engine.validateTheme(value));
  handle('import', (_, source) => engine.importTheme(source));
  handle('export', (_, theme) => engine.exportTheme(theme));
  handle('set', async (_, choice) => {
    const next = {...preference, choice: safeChoice(choice)};
    await commit(preferenceFile, next);
    preference = next;
    resetPreview();
    return refresh();
  }, true);
  handle('preview', (event, data, choice) => {
    const {theme} = engine.validateTheme(data);
    if (!theme) throw new Error('请先修正主题校验问题');
    safeChoice(choice);
    resetPreview();
    const sender = event.sender;
    const end = () => {
      if (preview?.sender !== sender) return;
      resetPreview();
      refresh();
    };
    const navigating = details => { if (details.isMainFrame && !details.isSameDocument) end(); };
    const detach = () => {
      sender.removeListener('destroyed', end);
      sender.removeListener('render-process-gone', end);
      sender.removeListener('did-start-navigation', navigating);
    };
    sender.once('destroyed', end);
    sender.once('render-process-gone', end);
    sender.on('did-start-navigation', navigating);
    preview = {theme, choice, sender, detach};
    return refresh();
  }, true);
  handle('cancel-preview', event => {
    if (preview?.sender === event.sender) {
      resetPreview();
      return refresh();
    }
    return state();
  }, true);
  handle('save', async (_, theme, id) => {
    if (id !== undefined && !Object.hasOwn(library.themes, id)) throw new Error('内置主题是只读的');
    const key = id ?? 'user-' + randomUUID();
    const next = engine.putTheme(library, key, theme);
    await commit(libraryFile, next);
    library = next;
    refresh();
    return key;
  }, true);
  handle('apply', async (_, id, choice) => {
    if (!engine.findTheme(library, id)) throw new Error('主题不存在');
    const next = {...preference, activeId: id, choice: safeChoice(choice)};
    await commit(preferenceFile, next);
    preference = next;
    resetPreview();
    return refresh();
  }, true);
  handle('delete', async (_, id) => {
    const next = engine.removeTheme(library, id);
    if (preference.activeId === id) {
      const updated = {...preference, activeId: engine.DEFAULT_ID};
      await commit(preferenceFile, updated);
      preference = updated;
      resetPreview();
      refresh();
    }
    await commit(libraryFile, next);
    library = next;
    return refresh();
  }, true);
}

module.exports = {initializeAppearance, windowAppearance};
