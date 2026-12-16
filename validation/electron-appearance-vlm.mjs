import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {_electron as electron} from 'playwright';
import {defaultAppearance} from '../desktop/palette.mjs';
import {importTheme} from '../desktop/theme-engine.mjs';

const data = await fs.mkdtemp(path.join(os.tmpdir(), 'invoice-theme-vlm-'));
const env = {...process.env, INVOICE_DATA_ROOT: data};
delete env.ELECTRON_RUN_AS_NODE;
delete env.INVOICE_BENCHMARK;
const executablePath = process.env.INVOICE_PACKAGED_EXE;
const launch = () => electron.launch(executablePath ? {args: [], executablePath, env} : {args: ['.'], env});
const output = path.resolve('validation-local', 'theme-v2', executablePath ? 'packaged' : 'source');
await fs.mkdir(output, {recursive: true});
const screenshot = (page, name) => page.screenshot({path: path.join(output, name + '.png'), animations: 'disabled'});
const button = (page, name) => page.getByRole('button', {name, exact: true});
const waitUntil = async condition => {
  for (let i = 0; i < 150; i++) {
    if (await condition()) return;
    await new Promise(resolve => setTimeout(resolve, 50));
  }
  assert.fail('Timed out waiting for result');
};
const expected = [{number: '12345678', amount: '99', purchase: null, payment: null}];
let requests = 0, connections = 0, mode = 'success', received;
const server = http.createServer(async (req, res) => {
  if (req.url === '/redirected') { requests += 1000; res.end(); return; }
  requests++;
  const parts = [];
  for await (const chunk of req) parts.push(chunk);
  received = {authorization: req.headers.authorization, data: JSON.parse(Buffer.concat(parts))};
  if (mode === 'late') {
    setTimeout(() => res.end(JSON.stringify({choices: [{message: {content: JSON.stringify(expected)}}]})), 600);
    return;
  }
  if (mode === 'slow') {
    const timer = setTimeout(() => res.end('{}'), 7000);
    res.once('close', () => clearTimeout(timer));
    return;
  }
  if (mode === 'redirect') { res.writeHead(307, {Location: '/redirected'}).end(); return; }
  if (mode === 'auth') { res.writeHead(401).end(); return; }
  if (mode === 'rate') { res.writeHead(429).end(); return; }
  res.setHeader('Content-Type', 'application/json');
  res.end(JSON.stringify({choices: [{message: {content: mode === 'bad' ? 'invalid' :
    JSON.stringify(mode === 'mismatch' ? [{...expected[0], number: '87654321'}] : expected)}}]}));
});
server.on('connection', () => connections++);
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const address = 'http://127.0.0.1:' + server.address().port + '/v1/chat/completions';

function fixturePdf() {
  const content = 'BT /F1 16 Tf 25 245 Td (Synthetic order 12345678 - paid 99.00) Tj ET\n';
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>',
    ...[3, 4].map(() => '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 300] /Contents 5 0 R /Resources << /Font << /F1 6 0 R >> >> >>'),
    '<< /Length ' + content.length + ' >>\nstream\n' + content + 'endstream',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = objects.map((object, i) => {
    const offset = pdf.length;
    pdf += (i + 1) + ' 0 obj\n' + object + '\nendobj\n';
    return offset;
  });
  return pdf + 'xref\n0 7\n0000000000 65535 f \n' +
    offsets.map(offset => String(offset).padStart(10, '0') + ' 00000 n \n').join('') +
    'trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n' + pdf.length + '\n%%EOF\n';
}

let app = await launch();
try {
  let page = await app.firstWindow();
  const choose = target => target.getByLabel('外观', {exact: true});
  await choose(page).waitFor();
  const profile = await app.evaluate(({app}) => app.getPath('userData'));
  const appearanceFile = path.join(profile, 'appearance.json');
  await app.close();
  await fs.writeFile(appearanceFile, '"light"');

  app = await launch();
  page = await app.firstWindow();
  await choose(page).waitFor();
  await waitUntil(async () => await choose(page).inputValue() === 'light');
  assert.equal(JSON.parse(await fs.readFile(appearanceFile)).version, 2);

  const connection = await page.evaluate(() => window.desktop.connection());
  const call = async (endpoint, body) => {
    const response = await fetch(connection.base + endpoint, {
      method: body ? 'POST' : 'GET', headers: {Authorization: 'Bearer ' + connection.token, 'Content-Type': 'application/json'},
      body: body && JSON.stringify(body),
    });
    assert.ok(response.ok, endpoint + ' ' + response.status);
    return response.json();
  };
  const fid = 'synthetic-order';
  const fixture = fixturePdf();
  const folder = path.join(data, 'synthetic');
  await fs.mkdir(folder);
  await fs.writeFile(path.join(folder, 'order.pdf'), fixture);
  const {id: wid} = await call('/api/v1/workspaces', {name: 'Synthetic VLM'});
  const workspace = '/api/v1/workspaces/' + wid;
  const {revision} = await call(workspace + '/local-import', {revision: 0, path: folder});
  const payload = await call(workspace + '/export-workspace');
  const box = [20, 44, 120, 58];
  await call(workspace + '/import-legacy', {revision, payload: {...payload, documents: [{
    file_id: fid, file_hash: createHash('sha256').update(fixture).digest('hex'), paths: ['order.pdf'], kind: 'order',
    page_types: {'1': 'order', '2': 'order'},
    detected: {order_numbers: ['12345678'], order_regions: [{page_index: 0, number: '12345678'}],
      order_paid_amount: null, order_paid_candidates: [{value: '99.00', label: '实付款', match_method: 'exact',
        evidence: '实付款 99.00', page_index: 0, bbox: box, occurrences: [{
          value: '99.00', match_method: 'exact', evidence: '实付款 99.00', page_index: 0, bbox: box,
          coordinate_space: 'display_top_left', page_size: [500, 300], rotation: 0,
        }]}]},
    overrides: {order_paid_amount: '50.00'},
  }]}});
  await page.reload();
  await page.getByLabel('当前工作区', {exact: true}).selectOption(wid);
  await page.locator('[data-row]').filter({hasText: 'order.pdf'}).waitFor();
  const document = workspace + '/documents/' + fid;
  const detail = await call(document);
  const opening = app.waitForEvent('window');
  await page.evaluate(({wid, fid}) => window.desktop.openReview(wid, fid), {wid, fid});
  const review = await opening;
  await review.getByRole('heading', {name: 'OCR 核验'}).waitFor();
  const preview = review.getByAltText('票据原件预览');
  await preview.waitFor();
  const original = await preview.getAttribute('src');
  const openPreview = app.waitForEvent('window');
  await page.evaluate(({wid, fid}) => window.desktop.openPreview(wid, fid), {wid, fid});
  const large = await openPreview;
  await large.getByAltText('票据原件预览').waitFor();

  const startupOpened = app.waitForEvent('window');
  await app.evaluate(async ({app, BrowserWindow}) => {
    const root = app.getAppPath();
    const win = new BrowserWindow({show: false, webPreferences: {
      preload: root + '/desktop/preload.cjs', sandbox: true, contextIsolation: true, backgroundThrottling: false,
    }});
    await win.loadFile(root + '/desktop/startup.html');
  });
  const startup = await startupOpened;
  const paper = (target, color) => target.waitForFunction(hex =>
    document.documentElement.style.getPropertyValue('--custom-paper') === hex, color);
  const setup = page.getByRole('dialog', {name: '外观与主题'});
  const actions = setup.locator('.theme-editor-actions');
  const editing = async () => {
    await button(page, '外观与主题').click();
    await setup.getByLabel('当前编辑主题').locator('option[value="classic"]').waitFor({state: 'attached'});
  };
  const theme = id => setup.getByLabel('当前编辑主题').selectOption(id);
  await editing();
  await theme('endfield-standard');
  await setup.getByLabel('全窗口预览').check();
  for (const target of [page, review, large, startup]) await paper(target, '#f4f4f2');
  const font = await page.locator('.workbench > .command-bar h1 .theme-kicker').evaluate(async node => {
    await document.fonts.load('700 16px Saira', 'WORKBENCH');
    return [getComputedStyle(node).fontFamily, Array.from(document.fonts).some(font => font.family === 'Saira' && font.status === 'loaded')];
  });
  assert.match(font[0], /Saira/);
  assert.equal(font[1], true);
  assert.equal(await page.locator('.command-bar').first().evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(22, 22, 22)');
  await button(setup, '基础配色').click();
  await screenshot(page, 'theme-editor');
  await button(actions, '取消').click();
  for (const target of [page, review, large, startup]) await paper(target, '#e4e0d6');

  await editing();
  await theme('endfield-nightshift');
  await setup.getByLabel('全窗口预览').check();
  for (const target of [page, review, large, startup]) await paper(target, '#31343a');
  await screenshot(page, 'nightshift-preview');
  await page.reload();
  for (const target of [page, review, large, startup]) await paper(target, '#e4e0d6');

  await editing();
  await theme('endfield-standard');
  await button(actions, '应用').click();
  for (const target of [page, review, large, startup]) await paper(target, '#f4f4f2');
  await screenshot(page, 'workbench-light');
  await choose(page).selectOption('dark');
  for (const target of [page, review, large, startup]) await paper(target, '#191919');
  await screenshot(page, 'workbench-dark');
  await screenshot(review, 'review-dark');
  await screenshot(large, 'preview-dark');
  assert.equal(await preview.getAttribute('src'), original);
  await page.emulateMedia({forcedColors: 'active', reducedMotion: 'reduce'});
  assert.notEqual(await page.locator('.workbench').evaluate(node => getComputedStyle(node).backgroundColor), 'rgb(25, 25, 25)');
  assert.equal(await page.locator('.page-tabs button').first().evaluate(node => getComputedStyle(node).transitionDuration), '0s');
  await page.emulateMedia({forcedColors: 'none', reducedMotion: 'no-preference'});
  await choose(page).selectOption('light');

  await editing();
  await button(setup, '基础配色').click();
  const background = setup.getByLabel('背景', {exact: true});
  await background.fill('#161616');
  await setup.getByLabel('主题校验问题').waitFor();
  assert.ok(await button(actions, '应用').isDisabled());
  await button(actions, '撤销').click();
  assert.equal(await background.inputValue(), '#f4f4f2');
  await button(actions, '重做').click();
  assert.equal(await background.inputValue(), '#161616');
  await button(setup, '重置背景').click();
  assert.equal(await background.inputValue(), '#f4f4f2');
  await button(setup, '几何形状').click();
  await setup.getByLabel('切角', {exact: true}).fill('12');
  await setup.locator('.theme-sample').waitFor({state: 'visible'});
  assert.equal(await setup.locator('.theme-sample').evaluate(el => el.style.getPropertyValue('--custom-cut')), '12px');
  await button(actions, '重置所有修改').click();
  assert.equal(await setup.getByLabel('切角', {exact: true}).inputValue(), '8');
  await button(actions, '恢复默认').click();
  assert.equal(await setup.getByLabel('切角', {exact: true}).inputValue(), '7');
  await button(actions, '撤销').click();

  for (const zoom of [1, 1.25, 1.5, 2]) {
    await app.evaluate(({BrowserWindow}, scale) => {
      const target = BrowserWindow.getAllWindows().find(win => win.webContents.getURL().startsWith('http:') &&
        !new URL(win.webContents.getURL()).search);
      target.setSize(1120, 860);
      target.webContents.setZoomFactor(scale);
    }, zoom);
    const width = await setup.evaluate(el => el.scrollWidth - el.clientWidth);
    assert.ok(width <= 2, 'theme editor horizontal overflow at ' + zoom + ': ' + width);
  }
  await button(setup, '收起预览').click();
  assert.ok(!(await setup.locator('.theme-sample').isVisible()));
  await button(setup, '显示预览').click();
  await app.evaluate(({BrowserWindow}) => {
    const target = BrowserWindow.getAllWindows().find(win => win.webContents.getURL().startsWith('http:') &&
      !new URL(win.webContents.getURL()).search);
    target.webContents.setZoomFactor(1);
    target.setSize(1280, 900);
  });

  const upload = data => setup.getByLabel('导入主题').setInputFiles({name: 'theme.json', mimeType: 'application/json', buffer: Buffer.from(data)});
  await upload(' '.repeat(65537));
  await setup.getByText('主题文件不得超过 64 KiB', {exact: true}).waitFor();
  await upload(JSON.stringify({version: 2, css: 'body{color:red}'}));
  await setup.getByText('无效的主题，请检查字段和对比度', {exact: true}).waitFor();
  const palette = {...defaultAppearance('light'), color: 'custom'};
  palette.palettes = {...palette.palettes, light: {...palette.palettes.light, background: '#fdf4e5'}};
  const source = JSON.stringify(palette);
  await upload(source);
  await waitUntil(async () => await setup.getByLabel('主题名称', {exact: true}).inputValue() === '导入的旧版配色');
  const download = path.join(data, 'downloaded-appearance.json');
  await app.evaluate(({session}, destination) => {
    session.defaultSession.once('will-download', (_, item) => item.setSavePath(destination));
  }, download);
  await button(actions, '导出主题').click();
  await waitUntil(async () => {
    try { assert.deepEqual(JSON.parse(await fs.readFile(download, 'utf8')), importTheme(source)); return true; }
    catch { return false; }
  });
  await button(actions, '另存为').click();
  await setup.getByText('已保存用户主题', {exact: true}).waitFor();
  await button(setup, '重命名').click();
  await setup.getByLabel('主题名称', {exact: true}).fill('Synthetic Theme v2');
  await button(setup, '保存更改').click();
  await setup.getByText('已保存主题更改', {exact: true}).waitFor();
  await setup.getByLabel('主题显示模式').selectOption('light');
  await button(actions, '应用').click();
  for (const target of [page, review, large, startup]) await paper(target, '#fdf4e5');
  await startup.close();
  await large.close();

  const browserWindow = async () => {
    const opened = app.waitForEvent('window');
    await app.evaluate(async ({BrowserWindow}, url) => {
      const window = new BrowserWindow({show: false,
        webPreferences: {partition: 'invoice-appearance-validation', backgroundThrottling: false}});
      await window.loadURL(url);
    }, connection.base);
    const browser = await opened;
    await choose(browser).waitFor();
    assert.equal(await browser.evaluate(() => typeof window.desktop), 'undefined');
    return browser;
  };
  const browserOne = await browserWindow();
  const browserTwo = await browserWindow();
  await choose(browserOne).selectOption('dark');
  await waitUntil(async () => await choose(browserTwo).inputValue() === 'dark');
  await choose(browserOne).selectOption('system');
  await browserTwo.emulateMedia({colorScheme: 'light'});
  await browserTwo.waitForFunction(() => document.documentElement.dataset.theme === 'light');
  await browserTwo.emulateMedia({colorScheme: 'dark'});
  await browserTwo.waitForFunction(() => document.documentElement.dataset.theme === 'dark');
  await browserOne.close();
  await browserTwo.close();

  const run = () => button(review, '核验当前第 1 页').click();
  const test = () => page.evaluate(() => window.desktop.vlm.test());
  const config = {enabled: true, address, model: 'synthetic-model', timeout: 2};
  const save = value => page.evaluate(value => window.desktop.vlm.save(value), value);
  assert.deepEqual(await review.evaluate(revision => window.desktop.vlm.review({id: 'disabled', page: 0, revision}), detail.revision), {error: 'disabled'});
  assert.equal(requests, 0);
  assert.deepEqual(await page.evaluate(() => window.desktop.vlm.review({id: 'wrong-window', page: 0, revision: 0})), {error: 'source'});
  await button(page, 'VLM 设置').click();
  const vlmSettings = page.getByRole('dialog', {name: 'VLM 设置'});
  await vlmSettings.getByLabel('启用订单辅助核验').check();
  await vlmSettings.getByLabel('Chat Completions 地址').fill(address);
  await vlmSettings.getByLabel('模型', {exact: true}).fill(config.model);
  await vlmSettings.getByLabel('超时（秒）').fill(String(config.timeout));
  await button(vlmSettings, '保存设置').click();
  await vlmSettings.getByText('已保存视觉服务配置。').waitFor();
  await button(vlmSettings, '合成图测试连接').click();
  await vlmSettings.getByText('合成图连接测试通过。').waitFor();
  await button(vlmSettings, '关闭').click();
  assert.equal(received.authorization, undefined);
  assert.match(received.data.messages[0].content[1].image_url.url, /^data:image\/png/);
  for (const [modeName, error] of [['auth','auth'], ['rate','rate'], ['redirect','redirect'], ['bad','response'], ['slow','timeout']]) {
    mode = modeName;
    const before = requests;
    assert.deepEqual(await test(), {error});
    assert.equal(requests, before + 1);
  }
  mode = 'success';
  assert.ok((await save({...config, key: 'synthetic-test-key'})).hasKey);
  assert.deepEqual(await test(), {ok: true});
  assert.equal(received.authorization, 'Bearer synthetic-test-key');
  assert.ok(!JSON.stringify(await page.evaluate(() => window.desktop.vlm.settings())).includes('synthetic-test-key'));
  assert.ok(!((await fs.readFile(path.join(profile, 'vlm.json'), 'utf8')).includes('synthetic-test-key')));
  const remote = address.replace('http:', 'https:');
  assert.equal((await save({...config, address: remote})).hasKey, false);
  await app.evaluate(({dialog}) => {
    dialog.showMessageBox = async (_window, options) => {
      if (!options.detail.includes('第 1 页') || !options.detail.includes('https://127.0.0.1')) throw Error('Scope missing');
      return {response: 0, checkboxChecked: false};
    };
  });
  const connected = connections;
  await run();
  await review.getByText('已取消视觉请求。', {exact: true}).waitFor();
  assert.equal(connections, connected);

  await save(config);
  mode = 'mismatch';
  await run();
  await review.getByText('建议无法与本页订单证据一一对应。', {exact: true}).waitFor();
  assert.equal((await call(document)).values.order_paid_amount, '50.00');
  await call(workspace + '/export-workspace');

  mode = 'slow';
  const old = requests;
  await run();
  await waitUntil(() => requests === old + 1);
  await button(review, '取消视觉请求').click();
  await waitUntil(async () => await button(review, '核验当前第 1 页').isEnabled());
  mode = 'success';
  const navigating = requests;
  mode = 'late';
  await run();
  await waitUntil(() => requests === navigating + 1);
  await button(review, '下一页').click();
  await button(review, '核验当前第 2 页').waitFor();
  await new Promise(resolve => setTimeout(resolve, 700));
  assert.equal(await button(review, '采纳实付款').count(), 0);
  await button(review, '上一页').click();

  mode = 'success';
  await run();
  const adopt = button(review, '采纳实付款');
  await adopt.waitFor();
  assert.match(received.data.messages[0].content[1].image_url.url, /^data:image\/jpeg/);
  assert.ok(!JSON.stringify(received.data).includes(fid));
  const money = review.getByLabel('订单实付款', {exact: true});
  const firstPrompt = review.waitForEvent('dialog');
  void adopt.click();
  const manual = await firstPrompt;
  assert.match(manual.message(), /人工值/);
  await manual.dismiss();
  assert.equal(await money.inputValue(), '50.00');
  const secondPrompt = review.waitForEvent('dialog');
  void adopt.click();
  await (await secondPrompt).accept();
  await waitUntil(async () => await money.inputValue() === '99.00');
  assert.equal((await call(document)).values.order_paid_amount, '50.00');
  await button(review, '保存字段修正').click();
  await review.getByText('字段修正已保存', {exact: true}).waitFor();
  const saved = await call(document);
  assert.equal(saved.values.order_paid_amount, '99.00');
  assert.equal(saved.detected.order_paid_amount, null);

  const closed = review.waitForEvent('close');
  await button(review, '关闭').click();
  await closed;
  await app.close();
  app = await launch();
  page = await app.firstWindow();
  await choose(page).waitFor();
  await page.waitForFunction(() => {
    const workbench = document.querySelector('.workbench');
    return workbench && getComputedStyle(workbench).backgroundColor === 'rgb(253, 244, 229)';
  });
  await app.close();
  await fs.writeFile(appearanceFile, '{"corrupt":true}');
  app = await launch();
  page = await app.firstWindow();
  await choose(page).waitFor();
  assert.equal(await choose(page).inputValue(), 'system');
  await page.waitForFunction(async () => (await window.desktop.getTheme()).activeId === 'classic');
  assert.equal(await fs.readFile(appearanceFile, 'utf8'), '{"corrupt":true}');
  await choose(page).selectOption('light');
  await waitUntil(async () => (await fs.readdir(profile)).some(name => name.startsWith('appearance.json.corrupt-')));
  const list = await page.evaluate(() => window.desktop.listThemes());
  const imported = list.find(item => item.theme.meta.name === 'Synthetic Theme v2');
  assert.ok(imported && !imported.builtIn);
  await page.evaluate(id => window.desktop.applyTheme(id, 'light'), imported.id);
  await paper(page, '#fdf4e5');
  await page.evaluate(id => window.desktop.deleteTheme(id), imported.id);
  await paper(page, '#e4e0d6');
  assert.ok(!(await page.evaluate(() => window.desktop.listThemes())).some(item => item.id === imported.id));
  console.log('Theme API v2 migration, edit, preview, 100–200% zoom, forced colors, restart and recovery passed.');
  console.log('Screenshots: ' + output);
  console.log('Synthetic VLM transport, privacy, stale page and draft protection passed.');
} finally {
  await app.close().catch(() => {});
  await new Promise(resolve => { server.close(resolve); server.closeAllConnections(); });
}
