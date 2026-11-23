const {app, BrowserWindow, ipcMain, nativeTheme} = require('electron');
const fs = require('node:fs/promises');
const path = require('node:path');

const choices = new Set(['system', 'light', 'dark']);
const useOverlay = process.platform === 'win32' && !process.env.INVOICE_BENCHMARK;

function windowAppearance() {
  const dark = nativeTheme.shouldUseDarkColors;
  const backgroundColor = dark ? '#20211d' : '#e4e0d6';
  if (!useOverlay) return {backgroundColor};
  return {
    backgroundColor,
    autoHideMenuBar: true,
    titleBarStyle: 'hidden',
    titleBarOverlay: {
      color: dark ? '#282a24' : '#d6d1c5',
      symbolColor: dark ? '#ededed' : '#161616',
      height: 40,
    },
  };
}

async function initializeAppearance() {
  const folder = app.getPath('userData');
  const file = path.join(folder, 'appearance.json');
  try {
    const stored = JSON.parse(await fs.readFile(file, 'utf8'));
    if (choices.has(stored)) nativeTheme.themeSource = stored;
  } catch (error) {
    if (error.code !== 'ENOENT' && !(error instanceof SyntaxError)) {
      console.warn('Could not read appearance settings:', error.code);
    }
  }

  const state = () => ({
    choice: nativeTheme.themeSource,
    resolved: nativeTheme.shouldUseDarkColors ? 'dark' : 'light',
  });
  const broadcast = () => {
    const current = state();
    const appearance = windowAppearance();
    for (const window of BrowserWindow.getAllWindows()) {
      if (window.webContents.isDestroyed()) continue;
      window.setBackgroundColor(appearance.backgroundColor);
      if (appearance.titleBarOverlay) window.setTitleBarOverlay(appearance.titleBarOverlay);
      window.webContents.send('appearance:changed', current);
    }
  };
  nativeTheme.on('updated', broadcast);
  ipcMain.handle('appearance:get', state);
  let pending = Promise.resolve();
  ipcMain.handle('appearance:set', (_, choice) => {
    if (!choices.has(choice)) throw new Error('Invalid appearance setting');
    const save = pending.then(async () => {
      await fs.mkdir(folder, {recursive: true});
      const temp = file + '.tmp';
      await fs.writeFile(temp, JSON.stringify(choice), 'utf8');
      await fs.rename(temp, file);
      nativeTheme.themeSource = choice;
      broadcast();
      return state();
    });
    // A failed write must not prevent subsequent saves.
    pending = save.catch(() => {});
    return save;
  });
}

module.exports = {initializeAppearance, windowAppearance};
