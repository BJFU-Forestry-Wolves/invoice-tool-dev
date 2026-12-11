import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {_electron as electron} from 'playwright';

const data = await fs.mkdtemp(path.join(os.tmpdir(), 'invoice-appearance-'));
const env = {...process.env, INVOICE_DATA_ROOT: data};
delete env.ELECTRON_RUN_AS_NODE;
delete env.INVOICE_BENCHMARK;
const executablePath = process.env.INVOICE_PACKAGED_EXE;
const launch = () => electron.launch(executablePath ? {args: [], executablePath, env} : {args: ['.'], env});
const output = 'validation-local';
const colors = {
  dark: {paper: 'rgb(32, 33, 29)', command: 'rgb(40, 42, 36)'},
  light: {paper: 'rgb(228, 224, 214)', command: 'rgb(214, 209, 197)'},
};

async function waitForTheme(page, theme) {
  await page.waitForFunction(({paper, command}) =>
    getComputedStyle(document.querySelector('.workbench')).backgroundColor === paper &&
    getComputedStyle(document.querySelector('.command-bar')).backgroundColor === command, colors[theme]);
  if (process.platform === 'win32') {
    await page.waitForFunction(() => {
      const overlay = navigator.windowControlsOverlay;
      const chooser = document.querySelector('.theme-select select');
      if (!overlay?.visible || !chooser || !document.documentElement.hasAttribute('data-window-controls')) return false;
      const title = overlay.getTitlebarAreaRect();
      return title.height > 0 && chooser.getBoundingClientRect().right <= title.right;
    });
  }
}

let app = await launch();
try {
  const page = await app.firstWindow();
  const chooser = page.getByLabel('外观', {exact: true});
  await chooser.waitFor();
  assert.equal(await chooser.inputValue(), 'system');
  const system = await app.evaluate(({nativeTheme}) => nativeTheme.shouldUseDarkColors ? 'dark' : 'light');
  await waitForTheme(page, system);

  await fs.mkdir(output, {recursive: true});
  for (const mode of ['light', 'dark']) {
    await chooser.selectOption(mode);
    await waitForTheme(page, mode);
    await page.screenshot({path: path.join(output, `endfield-${mode}.png`), animations: 'disabled'});

    await app.evaluate(({BrowserWindow}) => BrowserWindow.getAllWindows()[0].setSize(820, 620));
    for (const zoom of [1, 1.5]) {
      await app.evaluate(({BrowserWindow}, value) => BrowserWindow.getAllWindows()[0].webContents.setZoomFactor(value), zoom);
      await page.getByRole('button', {name: '表格关联整理', exact: true}).click();
      await page.getByLabel('命名模板',{exact:true}).waitFor();
      assert.ok(await page.locator('.workbench-body').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
      await page.getByRole('button', {name: /独立识别整理/}).click();
      await page.getByRole('button', {name: '扫描识别', exact: true}).waitFor();
      assert.ok(await page.locator('.workbench-body').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
    }
    await app.evaluate(({BrowserWindow}) => {
      const window = BrowserWindow.getAllWindows()[0];
      window.webContents.setZoomFactor(1);
      window.setSize(1280, 900);
    });
  }
  await page.emulateMedia({reducedMotion: 'reduce'});
  assert.equal(await page.locator('.page-tabs button').first().evaluate(el => getComputedStyle(el).transitionDuration), '0s');
  await chooser.focus();
  await page.keyboard.press('Tab');
  assert.ok(await page.evaluate(() => document.activeElement !== document.body));
} finally {
  await app.close();
}

app = await launch();
try {
  const page = await app.firstWindow();
  const chooser = page.getByLabel('外观', {exact: true});
  await page.waitForFunction(() => document.querySelector('select[aria-label="外观"]')?.value === 'dark');
  await waitForTheme(page, 'dark');
  await chooser.selectOption('system');
  const system = await app.evaluate(({nativeTheme}) => nativeTheme.shouldUseDarkColors ? 'dark' : 'light');
  await waitForTheme(page, system);
  assert.equal(await app.evaluate(({nativeTheme}) => nativeTheme.themeSource), 'system');
} finally {
  await app.close();
}
console.log('Electron appearance, persisted setting, smaller layout and reduced motion passed.');
