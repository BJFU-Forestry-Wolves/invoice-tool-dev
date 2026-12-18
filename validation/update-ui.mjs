// Local-only update UI acceptance. Never enable/check/download against a live update service.
import { _electron as electron, chromium } from 'playwright';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';

const mockOnly=process.argv.includes('--mock-only');
const desktopOnly=process.argv.includes('--desktop-only');
assert.ok(!(mockOnly&&desktopOnly),'Choose at most one test mode.');
const exe=process.env.INVOICE_PACKAGED_EXE?path.resolve(process.env.INVOICE_PACKAGED_EXE):null;
if(!mockOnly){
  assert.ok(exe,'Set INVOICE_PACKAGED_EXE to the packaged candidate.');
  await fs.access(exe);
}
const version=JSON.parse(await fs.readFile('package.json','utf8')).version;
const root=await fs.mkdtemp(path.join(os.tmpdir(),'invoice-update-ui-'));
const runtime=path.join(root,'runtime');
const env={...process.env,INVOICE_DATA_ROOT:runtime};
for(const key of Object.keys(env)){
  if(/^(PYTHON|CONDA|CUDA|ELECTRON_|INVOICE_(?!DATA_ROOT))/i.test(key)) delete env[key];
}
const button=(target,name)=>target.getByRole('button',{name,exact:true});
const entry=page=>page.getByRole('button',{name:/^版本与更新（当前/});
const banner=page=>page.getByRole('region',{name:'更新提醒',exact:true});
const panel=page=>page.getByRole('region',{name:'版本与更新设置',exact:true});
const confirmNever=box=>box.getByRole('group',{name:'确认永不自动检查',exact:true});
const errors=[];
let app,desktopPage,profile,browser;
async function launchDesktop(){
  app=await electron.launch({executablePath:exe,args:['--disable-background-networking'],env,cwd:root});
  app.on('window',window=>window.on('pageerror',error=>errors.push(error.message)));
  profile=await app.evaluate(({app})=>app.getPath('userData'));
  const profileId=createHash('sha256').update(path.resolve(runtime)).digest('hex').slice(0,16);
  assert.equal(path.basename(profile),profileId,'Unexpected user data profile');
  assert.equal(path.basename(path.dirname(profile)),'InvoicePlatformSpikeProfiles');
  desktopPage=await app.firstWindow();
  desktopPage.on('pageerror',error=>errors.push(error.message));
  await desktopPage.context().route('**/*',route=>{
    const url=new URL(route.request().url());
    return (url.protocol==='http:'&&url.hostname==='127.0.0.1')||['file:','blob:','data:'].includes(url.protocol)
      ? route.continue() : route.abort();
  });
  await button(desktopPage,'＋ 新建工作区').waitFor({timeout:90000});
  await entry(desktopPage).waitFor();
  await desktopPage.waitForFunction(async()=>{
    const state=await window.desktop?.updates?.getState();
    return state?.current && document.querySelector('.update-entry')?.textContent.includes(state.current.replace(/^v/,''));
  });
  return desktopPage;
}
const state=page=>page.evaluate(()=>window.desktop.updates.getState());
async function assertPolicy(page,policy,prompt){
  await page.waitForFunction(async ({policy,prompt})=>{
    const current=await window.desktop?.updates?.getState();
    return current?.policy===policy&&current?.prompt===prompt;
  },{policy,prompt});
  const current=await state(page);
  assert.equal(current.current.replace(/^v/,''),version);
  assert.equal(current.lastCheckedAt,null,'Test must not perform live update checks');
  assert.equal(current.phase,'idle');
}
async function closeDesktop(){
  await app.close();
  app=undefined;
}
async function realDesktop(){
  let page=await launchDesktop();
  await banner(page).waitFor();
  await assertPolicy(page,'undecided','consent');
  // The startup reminder cannot block the existing workbench workflow.
  await button(page,'＋ 新建工作区').click();
  await page.getByLabel('工作区名称',{exact:true}).fill('Synthetic updater UI');
  await button(page,'创建工作区').click();
  await page.waitForFunction(()=>!!document.querySelector('select[aria-label="当前工作区"]')?.value);
  await banner(page).waitFor();
  await button(banner(page),'关闭').click();
  await banner(page).waitFor({state:'hidden'});
  await assertPolicy(page,'undecided',null);
  await entry(page).click();
  await panel(page).waitFor();
  await panel(page).getByText('策略状态：尚未决定（未启用自动检查）',{exact:true}).waitFor();
  await panel(page).getByText('上次检查：尚未检查',{exact:true}).waitFor();
  await page.keyboard.press('Escape');
  await panel(page).waitFor({state:'hidden'});
  await closeDesktop();

  // Closing the reminder is not an authorization decision.
  page=await launchDesktop();
  await banner(page).waitFor();
  await assertPolicy(page,'undecided','consent');
  await button(banner(page),'永不自动检查').click();
  await confirmNever(banner(page)).waitFor();
  await button(confirmNever(banner(page)),'取消').click();
  await confirmNever(banner(page)).waitFor({state:'hidden'});
  await assertPolicy(page,'undecided','consent');
  await button(banner(page),'永不自动检查').click();
  await button(confirmNever(banner(page)),'确认永不检查').click();
  await banner(page).waitFor({state:'hidden'});
  await assertPolicy(page,'never',null);
  await closeDesktop();

  page=await launchDesktop();
  await assertPolicy(page,'never',null);
  assert.equal(await banner(page).count(),0);
  await entry(page).click();
  await panel(page).getByText('策略状态：已设为永不自动检查',{exact:true}).waitFor();
  await panel(page).getByText('上次检查：尚未检查',{exact:true}).waitFor();
  assert.equal(await panel(page).getByRole('checkbox').isChecked(),false);
  await button(panel(page),'关闭').click();
  await panel(page).waitFor({state:'hidden'});
  await page.getByLabel('当前工作区',{exact:true}).locator('option',{hasText:'Synthetic updater UI'}).waitFor({state:'attached'});
  await closeDesktop();
  console.log('Packaged update reminder close, confirmation/cancel, never preference across restart and version entry passed.');
}

// Fulfill every request using built assets and synthetic local API responses.
// No socket listener or real service is needed for these browser checks.
const origin='http://127.0.0.1:43191';
const assetRoot=path.resolve(process.env.INVOICE_UPDATE_WEB_DIST||'dist/web');
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.ttf':'font/ttf',
  '.woff2':'font/woff2','.svg':'image/svg+xml','.png':'image/png'};
const apis={
  '/api/v1/auth/me':{username:'synthetic',role:'user',csrf:'synthetic-csrf'},
  '/api/v1/workspaces':[],
  '/api/v1/models':{ready:true,embedded:false,can_install:false,devices:[{id:'cpu',label:'CPU',available:true}]},
  '/api/v1/options':{name_template:'',columns:[],template_fields:[]},
  '/api/v1/preferences':{tab:'standalone',device:'cpu'},
};
async function mockBrowserContext(withUpdates){
  const context=await browser.newContext({viewport:{width:1440,height:1000}});
  await context.route('**/*',async route=>{
    const url=new URL(route.request().url());
    if(url.origin!==origin) return route.abort();
    if(url.pathname.startsWith('/api/')){
      assert.ok(Object.hasOwn(apis,url.pathname),'Unexpected synthetic API '+url.pathname);
      return route.fulfill({json:apis[url.pathname]});
    }
    const asset=path.resolve(assetRoot,'.'+(url.pathname==='/'?'/index.html':decodeURIComponent(url.pathname)));
    assert.ok(asset.startsWith(assetRoot+path.sep),'Invalid asset path');
    return route.fulfill({path:asset,contentType:mime[path.extname(asset)]||'application/octet-stream'});
  });
  if(withUpdates) await context.addInitScript(({current,origin})=>{
    const mb=1024*1024;
    const target='99.0.0';
    const listeners=new Set(),calls=[];
    let state={
      current,policy:'automatic',skippedVersion:null,lastCheckedAt:null,phase:'available',prompt:'update',
      version:target,notes:'Synthetic release notes',size:20*mb,fullSize:100*mb,received:0,speed:0,installed:true,
    };
    const snapshot=()=>structuredClone(state);
    const emit=changes=>{
      state={...state,...changes};
      for(const listener of listeners) listener(snapshot());
      return snapshot();
    };
    const action=(name,changes)=>async arg=>{
      calls.push({name,arg});
      return emit(typeof changes==='function'?changes(arg):changes);
    };
    window.__updateMock={emit,snapshot,calls};
    window.desktop={
      connection:async()=>({base:origin,token:'synthetic-token'}),
      updates:{
        getState:async()=>snapshot(),
        ready:action('ready',{}),
        check:action('check',{phase:'available',prompt:'update',lastCheckedAt:'2026-12-18T00:00:00Z'}),
        setPolicy:action('setPolicy',policy=>({policy,prompt:null})),
        dismiss:action('dismiss',{prompt:null}),
        skipVersion:action('skipVersion',skippedVersion=>({skippedVersion,phase:'idle',prompt:null})),
        clearSkippedVersion:action('clearSkippedVersion',{skippedVersion:null}),
        download:action('download',{phase:'downloading',prompt:'update',received:5*mb,speed:2*mb}),
        cancel:action('cancel',{phase:'paused',speed:0}),
        install:action('install',{phase:'installing',prompt:null}),
        openRelease:action('openRelease',{}),
        onChange:listener=>{listeners.add(listener);return()=>listeners.delete(listener);},
      },
    };
  },{current:version,origin});
  const page=await context.newPage();
  page.on('pageerror',error=>errors.push(error.message));
  await page.goto(origin);
  await button(page,'＋ 新建工作区').waitFor();
  await page.getByText('模型已就绪（校验通过）',{exact:true}).waitFor();
  return {page,context};
}
async function assertMockAction(page,name,arg){
  await page.waitForFunction(({name,arg})=>window.__updateMock.calls.some(call=>call.name===name&&(arg===undefined||call.arg===arg)),{name,arg});
}
async function mockUpdateUI(){
  let {page,context}=await mockBrowserContext(false);
  assert.equal(await entry(page).count(),0);
  assert.equal(await banner(page).count(),0);
  assert.equal(await panel(page).count(),0);
  await context.close();
  console.log('Web update entry and prompts are hidden.');

  ({page,context}=await mockBrowserContext(true));
  await banner(page).getByText(/发现新版本/).waitFor();
  await banner(page).getByText(/80%/).waitFor();
  await button(banner(page),'跳过此版本').click();
  await assertMockAction(page,'skipVersion','99.0.0');
  await banner(page).waitFor({state:'hidden'});
  await entry(page).click();
  try {
    await panel(page).getByText('已跳过版本：v99.0.0',{exact:true}).waitFor({timeout:10000});
  } catch(error) {
    console.error(await page.evaluate(()=>({
      state:window.__updateMock.snapshot(),
      entry:document.querySelector('.update-entry')?.outerHTML,
      panel:document.querySelector('.update-panel')?.innerText,
    })));
    throw error;
  }
  await button(panel(page),'取消跳过').click();
  await assertMockAction(page,'clearSkippedVersion');
  await panel(page).getByText('已跳过版本：v99.0.0',{exact:true}).waitFor({state:'hidden'});
  await button(panel(page),'立即检查更新').click();
  await panel(page).getByText('Synthetic release notes',{exact:true}).waitFor();
  await button(panel(page),'下载更新').click();
  await panel(page).getByText('5.0 MB / 20.0 MB (25%)',{exact:true}).waitFor();
  await panel(page).getByText('2.0 MB/s',{exact:true}).waitFor();
  await panel(page).getByText('预计剩余 8 秒',{exact:true}).waitFor();
  assert.equal(await panel(page).locator('progress').evaluate(el=>el.value/el.max),0.25);
  await button(panel(page),'取消下载').click();
  await panel(page).getByText('已保留进度，可随时继续下载',{exact:true}).waitFor();
  assert.equal(await panel(page).locator('progress').evaluate(el=>el.value/el.max),0.25);
  await button(panel(page),'继续下载').click();
  await panel(page).getByText('2.0 MB/s',{exact:true}).waitFor();
  await page.evaluate(()=>window.__updateMock.emit({phase:'error',error:'Synthetic connection error'}));
  await panel(page).getByText('Synthetic connection error',{exact:true}).waitFor();
  await button(panel(page),'继续下载').click();
  await panel(page).getByText('2.0 MB/s',{exact:true}).waitFor();
  await page.evaluate(()=>window.__updateMock.emit({phase:'ready',received:20*1024*1024,speed:0}));
  await button(panel(page),'重启并更新').waitFor();
  await button(page,'＋ 新建工作区').click();
  await page.getByRole('dialog',{name:'新建工作区'}).waitFor();
  await panel(page).getByText(/暂无法重启更新/).waitFor();
  assert.ok(!(await page.evaluate(()=>window.__updateMock.calls.some(call=>call.name==='install'))));
  await button(page.getByRole('dialog',{name:'新建工作区'}),'关闭').click();
  await panel(page).getByText(/暂无法重启更新/).waitFor({state:'hidden'});
  await button(panel(page),'重启并更新').click();
  await assertMockAction(page,'install');
  await panel(page).getByText(/正在重启并安装更新/).waitFor();
  await page.keyboard.press('Escape');
  await panel(page).waitFor({state:'hidden'});
  await context.close();
  console.log('Mocked update skip/undo, check, delta savings, progress/speed/ETA, pause/resume, error, busy modal and install UI passed.');
}

try {
  if(!mockOnly) await realDesktop();
  if(!desktopOnly){
    browser=await chromium.launch({
      headless:true,args:['--disable-background-networking'],
      ...(process.env.INVOICE_WEB_TEST_BROWSER?{executablePath:process.env.INVOICE_WEB_TEST_BROWSER}:{}),
    });
    await mockUpdateUI();
  }
  assert.deepEqual(errors,[]);
} finally {
  await browser?.close();
  await app?.close();
  if(profile){
    const profileId=createHash('sha256').update(path.resolve(runtime)).digest('hex').slice(0,16);
    if(path.basename(profile)===profileId&&path.basename(path.dirname(profile))==='InvoicePlatformSpikeProfiles'){
      await fs.rm(profile,{recursive:true,force:true,maxRetries:5,retryDelay:200});
    }
  }
  assert.equal(path.dirname(root),path.resolve(os.tmpdir()));
  await fs.rm(root,{recursive:true,force:true,maxRetries:5,retryDelay:200});
}
