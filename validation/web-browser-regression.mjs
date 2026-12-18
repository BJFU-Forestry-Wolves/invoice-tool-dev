// Real browser Web regression over a local test-only API server and real CPU OCR.
import assert from 'node:assert/strict';
import {spawn, spawnSync} from 'node:child_process';
import {randomBytes} from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {chromium} from 'playwright';

const models = process.env.INVOICE_WEB_TEST_MODELS;
assert.ok(models, 'Set INVOICE_WEB_TEST_MODELS to a verified local Paddle model directory.');
const python = process.env.INVOICE_WEB_TEST_PYTHON || path.resolve('.platform-venv/Scripts/python.exe');
const helper = path.resolve('validation/web-browser-fixture.py');
await fs.access(path.resolve('dist/web/index.html'));
const root = await fs.mkdtemp(path.join(os.tmpdir(), 'invoice-web-regression-'));
const password = randomBytes(24).toString('hex');
// Remove application overrides so no existing runtime or credentials are selected.
const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^INVOICE_/i.test(name)));
env.PYTHONUTF8 = '1';
env.PYTHONDONTWRITEBYTECODE = '1';
const child = spawn(python, ['-B', helper, 'serve', root, path.resolve(models)], {env, windowsHide:true, stdio:['pipe','pipe','pipe']});
child.stdin.end(password+'\n');
let serverOutput = '';
child.stderr.on('data', bytes => {serverOutput += bytes.toString();});
let browser;
try {
 const origin = await new Promise((resolve, reject) => {
  let buffer = '';
  const timer = setTimeout(() => reject(new Error('Test server startup timed out')), 120000);
  child.once('error', error => {clearTimeout(timer); reject(error);});
  child.once('exit', code => {clearTimeout(timer); reject(new Error('Test server exited: '+code));});
  child.stdout.on('data', bytes => {
   buffer += bytes.toString();
   const matches = buffer.match(/\{"origin":\s*"(http:\/\/127\.0\.0\.1:\d+)"\}/);
   if (matches) {clearTimeout(timer); resolve(matches[1]);}
  });
 });
 browser = await chromium.launch({headless:true, ...(process.env.INVOICE_WEB_TEST_BROWSER ? {executablePath:process.env.INVOICE_WEB_TEST_BROWSER} : {})});
 const context = await browser.newContext({acceptDownloads:true, viewport:{width:1440,height:1000}});
 await context.route('**/*', route => {
  const url = new URL(route.request().url());
  return url.origin === origin || ['blob:','data:'].includes(url.protocol) ? route.continue() : route.abort();
 });
 const page = await context.newPage();
 const errors = [];
 const serverErrors = [];
 page.on('pageerror', error => errors.push(error.message));
 page.on('response', response => {
  if (response.status() >= 500) serverErrors.push({route:new URL(response.url()).pathname,status:response.status()});
 });
 const button = (name, target=page) => target.getByRole('button',{name,exact:true});
 const task = async (operation, label) => {
  const submitted = page.waitForResponse(response => response.request().method()==='POST' && response.url().endsWith('/tasks'));
  await button(label).click();
  const response = await submitted;
  assert.equal(response.status(),202,await response.text());
  assert.equal((await response.json()).operation,operation);
  await page.waitForFunction(operation => {
   const status = document.querySelector('.task-status');
   return status?.textContent.includes(operation+' · ') &&
     ['completed','failed','interrupted','cancelled'].includes(status.dataset.taskResult);
  }, operation, {timeout:300000});
  assert.equal(await page.locator('.task-status').getAttribute('data-task-result'),'completed',await page.locator('main').innerText());
 };
 await page.goto(origin);
 await page.getByLabel('账号',{exact:true}).fill('synthetic-web');
 await page.getByLabel('密码',{exact:true}).fill(password);
 await button('登录').click();
 await button('＋ 新建工作区').waitFor();
 assert.equal(await page.evaluate(()=>Boolean(window.desktop)),false);
 const cookies = await context.cookies();
 assert.ok(cookies.some(cookie=>cookie.name==='invoice_session' && cookie.httpOnly && cookie.secure && cookie.sameSite==='Strict'));
 console.log('Web login and secure session cookie passed.');
 await page.getByText('模型已就绪（校验通过）',{exact:true}).waitFor({timeout:60000});
 await button('＋ 新建工作区').click();
 await page.getByLabel('工作区名称',{exact:true}).fill('Synthetic Web regression');
 await button('创建工作区').click();
 await page.waitForFunction(()=>!!document.querySelector('select[aria-label="当前工作区"]')?.value);
 const chooser = page.waitForEvent('filechooser');
 const refreshed = page.waitForResponse(r=>r.request().method()==='GET' && /\/workspaces\/[a-f0-9]+$/.test(r.url()) && r.ok());
 const upload = page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/files'));
 await button('上传附件').click();
 await (await chooser).setFiles(path.join(root,'synthetic-invoice.png'));
 assert.equal((await upload).status(),200);
 await refreshed;
 await task('scan','扫描识别');
 const row = page.locator('[data-row]').filter({hasText:'synthetic-invoice.png'});
 await row.waitFor();
 assert.match(await row.innerText(),/123\.45/);
 await row.click();
 await button('修改字段').click();
 const review = page.getByRole('dialog',{name:'OCR 核验'});
 await review.getByAltText('票据原件预览').waitFor();
 assert.equal(await review.getByLabel('文档类型',{exact:true}).inputValue(),'invoice');
 const amount=review.getByLabel('发票价税合计',{exact:true});
 assert.equal(await amount.inputValue(),'123.45');
 await amount.fill('124.45');
 await button('保存字段修正',review).click();
 await review.getByText('字段修正已保存',{exact:true}).waitFor({timeout:60000});
 await button('确认核验',review).click();
 await review.getByText('核验已确认',{exact:true}).waitFor({timeout:60000});
 await button('关闭',review).click();
 await row.getByText('已确认',{exact:true}).waitFor();
 assert.match(await row.innerText(),/124\.45/);
 console.log('Upload, real CPU OCR, preview, field correction and confirmation passed.');
 await button('报销表设置与预览').click();
 const settings = page.getByRole('dialog',{name:'报销表设置与预览'});
 await settings.getByRole('checkbox',{name:'发票价税合计',exact:true}).check();
 await settings.getByText('124.45',{exact:true}).waitFor();
 await task('settings','保存设置');
 await button('关闭',settings).click();
 await task('organize','自动关联并一键导出');
 const downloading = page.waitForEvent('download');
 await button('下载结果').click();
 const download = await downloading;
 assert.equal(download.suggestedFilename(),'invoice-results.zip');
 await download.saveAs(path.join(root,'invoice-results.zip'));
 const verify = spawnSync(python,['-B',helper,'verify',root],{env, encoding:'utf8', windowsHide:true});
 assert.equal(verify.status,0,verify.stderr || verify.stdout);
 console.log('ZIP and workbook verified:',verify.stdout.trim());
 await page.reload();
 await button('退出').click();
 await button('登录').waitFor();
 assert.equal((await context.request.get(origin+'/api/v1/auth/me')).status(),401);
 assert.deepEqual(errors,[]);
 console.log('Session persistence, logout and browser errors passed.');
 assert.deepEqual(serverErrors,[], 'HTTP server errors during browser workflow');
} catch (error) {
 if (serverOutput) console.error(serverOutput);
 throw error;
} finally {
 await browser?.close();
 child.kill();
 await new Promise(resolve => {
  if (child.exitCode!==null || child.signalCode!==null) resolve();
  else child.once('exit', resolve);
 });
 await fs.rm(root,{recursive:true,force:true,maxRetries:5,retryDelay:200});
}
