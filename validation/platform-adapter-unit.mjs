import assert from 'node:assert/strict';
import {existsSync, readFileSync, readdirSync} from 'node:fs';
import {registerHooks} from 'node:module';
import {fileURLToPath} from 'node:url';
import test from 'node:test';

// Use the same extensionless TypeScript imports as Vite, directly in Node 22+.
registerHooks({resolve(specifier, context, nextResolve) {
  if (specifier.startsWith('.') && context.parentURL?.startsWith('file:')) {
    for (const suffix of ['.ts', '/index.ts']) {
      const file = new URL(specifier + suffix, context.parentURL);
      if (existsSync(fileURLToPath(file))) return nextResolve(file.href, context);
    }
  }
  return nextResolve(specifier, context);
}});

const windowEvents = new EventTarget();
globalThis.window = windowEvents;
window.location = {href:'http://127.0.0.1:8765/'};
globalThis.matchMedia = () => Object.assign(new EventTarget(), {matches: false});
const storage = new Map();
globalThis.localStorage = {
  getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, value),
};
const {createElectronAdapter, hasElectronBridge} = await import('../web/platform/electron.ts');
const {createWebAdapter} = await import('../web/platform/web.ts');

function bridge(overrides={}) {
  return {
    chooseInput: async()=>null,
    chooseOutput: async()=>null,
    chooseFile: async()=>null,
    connection: async()=>({base:'http://127.0.0.1:8765',token:'synthetic-token'}),
    openPreview: async()=>{},
    openReview: async()=>{},
    openResult: async()=>'/synthetic/output',
    sourceAction: async()=>{},
    setReviewWorking: ()=>{},
    getTheme: async()=>({}),
    setTheme: async()=>({}),
    listThemes: async()=>[],
    validateTheme: async()=>({issues:[]}),
    previewTheme: async()=>({}),
    cancelThemePreview: async()=>({}),
    saveTheme: async()=>'synthetic',
    applyTheme: async()=>({}),
    deleteTheme: async()=>({}),
    importTheme: async()=>({}),
    exportTheme: async()=>'{}',
    onThemeChange: ()=>()=>{},
    ...overrides,
  };
}

test('Web capabilities isolate local authorization, source actions, GPU and native windows', async()=>{
  delete window.desktop;
  assert.equal(hasElectronBridge(),false);
  assert.throws(()=>createElectronAdapter(),/bridge/i);
  const web = createWebAdapter();
  assert.equal(web.kind,'web');
  for (const name of ['localTokenAuth','localInputDirectory','localOutputDirectory','localSourceActions',
    'nativePreviewWindow','nativeReviewWindow','windowControlsOverlay','asyncThemeBootstrap','ocrGpuDiagnostics','vlm']) {
    assert.equal(web.capabilities[name],false,name);
  }
  assert.equal(web.capabilities.sessionAuth,true);
  assert.equal(web.capabilities.directoryDropUpload,true);
  assert.equal(web.vlm,null);
  assert.equal(web.ocr.supportsGpuDiagnostics,false);
  // Even if an unrelated global bridge appears after Web adapter selection,
  // the Web adapter must never obtain or send local authorization.
  let calls=0;
  window.desktop=bridge({connection:async()=>{calls++; return {base:'http://127.0.0.1:8765',token:'synthetic-token'};}});
  assert.equal(await web.auth.getConnection(),null);
  assert.equal(calls,0);
  for (const name of ['chooseInput','chooseOutput','chooseFile']) assert.equal(await web.files[name](),null);
  await assert.rejects(web.files.openResult('workspace','zip','/synthetic'),/浏览器/);
  delete window.desktop;
});

test('Web request uses cookie and CSRF without a local bearer token',async()=>{
  delete window.desktop;
  const {request,setCSRF}=await import('../web/api.ts');
  const oldFetch=globalThis.fetch;
  let sent;
  try {
    globalThis.fetch=async (path,options)=>{
      sent={path,options};
      return new Response('{}',{headers:{'Content-Type':'application/json'}});
    };
    window.desktop=bridge({connection:async()=>{throw Error('Web must not call native connection');}});
    setCSRF('synthetic-csrf');
    await request('/api/v1/workspaces',{method:'POST',body:'{}'});
    assert.equal(sent.path,'/api/v1/workspaces');
    assert.equal(sent.options.credentials,'same-origin');
    assert.equal(sent.options.headers.get('Authorization'),null);
    assert.equal(sent.options.headers.get('X-CSRF-Token'),'synthetic-csrf');
  } finally {
    globalThis.fetch=oldFetch;
    setCSRF('');
    delete window.desktop;
  }
});

test('HTTP credentials are restricted to same-origin API paths',async()=>{
  const {requestWithAuth,setCSRF}=await import('../web/platform/http.ts');
  const oldFetch=globalThis.fetch;
  let calls=0,sent;
  const auth={getConnection:async()=>{
    calls++;
    return {base:'http://127.0.0.1:8765',token:'synthetic-token'};
  }};
  try {
    globalThis.fetch=async (path,options)=>{
      sent={path,options};
      return new Response('{}',{headers:{'Content-Type':'application/json'}});
    };
    setCSRF('synthetic-csrf');
    for (const path of ['/api/v1/options','http://127.0.0.1:8765/api/v1/tasks']) {
      await requestWithAuth(auth,path);
      assert.equal(sent.options.headers.get('Authorization'),'Bearer synthetic-token');
      assert.equal(sent.options.headers.get('X-CSRF-Token'),'synthetic-csrf');
      assert.equal(sent.options.credentials,'same-origin');
    }
    assert.equal(calls,2);
    for (const path of ['https://example.invalid/api/v1/options','//example.invalid/api/v1/options',
      'http://127.0.0.1:8766/api/v1/options','/index.html','/api','/api/../index.html',
      'http://synthetic:mock@127.0.0.1:8765/api/v1/options']) {
      await requestWithAuth(auth,path,{
        headers:{Authorization:'Bearer synthetic-provided','X-CSRF-Token':'synthetic-provided'},
        credentials:'include',
      });
      assert.equal(sent.options.headers.get('Authorization'),null,path);
      assert.equal(sent.options.headers.get('X-CSRF-Token'),null,path);
      assert.equal(sent.options.credentials,'omit',path);
    }
    assert.equal(calls,2,'Untrusted requests must not ask the auth adapter for a token');
  } finally {
    globalThis.fetch=oldFetch;
    setCSRF('');
  }
});

test('Electron advertises native capabilities and preserves file selection cancellation',async()=>{
  const calls=[];
  window.desktop=bridge({
    chooseInput:async()=>{calls.push('input');return null;},
    chooseOutput:async()=>{calls.push('output');return null;},
    chooseFile:async()=>{calls.push('file');return null;},
  });
  assert.equal(hasElectronBridge(),true);
  const electron=createElectronAdapter();
  assert.equal(electron.kind,'electron');
  for (const name of ['localTokenAuth','localInputDirectory','localOutputDirectory','localSourceActions',
    'nativePreviewWindow','nativeReviewWindow','windowControlsOverlay','asyncThemeBootstrap','ocrGpuDiagnostics']) {
    assert.equal(electron.capabilities[name],true,name);
  }
  assert.equal(electron.capabilities.sessionAuth,false);
  assert.equal(electron.capabilities.vlm,false);
  for (const name of ['chooseInput','chooseOutput','chooseFile']) assert.equal(await electron.files[name](),null);
  assert.deepEqual(calls,['input','output','file']);
  delete window.desktop;
});

test('Upload collection handles cancelled file selection and browser-relative paths',async()=>{
  const adapter=createWebAdapter();
  assert.deepEqual(await adapter.files.collectFiles(null),[]);
  assert.deepEqual(await adapter.files.collectFiles([]),[]);
  const direct=new File(['synthetic'],'direct.png');
  const nested=new File(['synthetic'],'nested.png');
  Object.defineProperty(nested,'webkitRelativePath',{value:'selected-folder/child/nested.png'});
  const selected=await adapter.files.collectFiles([direct,nested]);
  assert.deepEqual(selected,[{file:direct,relativePath:'direct.png'},{file:nested,relativePath:'child/nested.png'}]);
  const dropped=await adapter.files.collectFiles({items:[],files:[direct]});
  assert.deepEqual(dropped,[{file:direct,relativePath:'direct.png'}]);
});

test('Incomplete native bridge disables unavailable operations without falling back to session auth',async()=>{
  window.desktop=bridge({connection:undefined});
  assert.equal(hasElectronBridge(),false);
  assert.throws(()=>createElectronAdapter(),/bridge/i);
  window.desktop=bridge({chooseInput:undefined,chooseOutput:undefined,openResult:undefined,openPreview:undefined});
  try {
    const adapter=createElectronAdapter();
    assert.equal(adapter.capabilities.sessionAuth,false);
    assert.equal(adapter.capabilities.localTokenAuth,true);
    assert.equal(adapter.capabilities.localInputDirectory,false);
    assert.equal(adapter.capabilities.localOutputDirectory,false);
    assert.equal(adapter.capabilities.nativePreviewWindow,false);
    assert.equal(await adapter.files.chooseInput(),null);
    assert.equal(await adapter.files.chooseOutput(),null);
    await assert.rejects(adapter.files.openResult('workspace','zip','/synthetic'),/桥接|IPC|unavailable/i);
  } finally {delete window.desktop;}
});

test('Electron IPC rejection is visible and connection retries after a failure',async()=>{
  let attempts=0;
  const connection={base:'http://127.0.0.1:8765',token:'synthetic-token'};
  window.desktop=bridge({
    connection:async()=>{
      attempts++;
      if(attempts===1) throw new Error('synthetic backend unavailable');
      return connection;
    },
    chooseOutput:async()=>{throw new Error('synthetic selection failure');},
    getTheme:async()=>{throw new Error("Error invoking remote method 'theme:get': Error: synthetic theme failure");},
  });
  try {
    const adapter=createElectronAdapter();
    await assert.rejects(adapter.files.chooseOutput(),/synthetic selection failure/);
    await assert.rejects(adapter.theme.getTheme(),{message:'synthetic theme failure'});
    await assert.rejects(adapter.auth.getConnection(),/synthetic backend unavailable/);
    assert.deepEqual(await Promise.all([adapter.auth.getConnection(),adapter.auth.getConnection()]),[connection,connection]);
    assert.equal(attempts,2);
  } finally {delete window.desktop;}
});

test('Electron connection retries a null startup response',async()=>{
  let attempts=0;
  const connection={base:'http://127.0.0.1:8765',token:'synthetic-token'};
  window.desktop=bridge({connection:async()=>++attempts===1?null:connection});
  try {
    const adapter=createElectronAdapter();
    assert.equal(await adapter.auth.getConnection(),null);
    assert.deepEqual(await adapter.auth.getConnection(),connection);
    assert.equal(attempts,2);
  } finally {delete window.desktop;}
});

test('Web theme and Electron theme subscriptions stop invoking callbacks after cleanup',async()=>{
  const web=createWebAdapter();
  let webCalls=0;
  const unlisten=web.theme.onThemeChange(()=>webCalls++);
  await web.theme.setTheme('dark');
  assert.equal(webCalls,1);
  unlisten();
  await web.theme.setTheme('light');
  assert.equal(webCalls,1);

  let listener, removed=0, nativeCalls=0;
  window.desktop=bridge({onThemeChange:callback=>{
    listener=callback;
    return ()=>{removed++;listener=undefined;};
  }});
  try {
    const electron=createElectronAdapter();
    const off=electron.theme.onThemeChange(()=>nativeCalls++);
    listener({});
    assert.equal(nativeCalls,1);
    off();
    listener?.({});
    assert.equal(nativeCalls,1);
    assert.equal(removed,1);
  } finally {delete window.desktop;}
});

test('Electron workspace/review preference broadcasts clean up and isolate listeners',async()=>{
  const original=globalThis.BroadcastChannel;
  const channels=new Set();
  class Channel {
    constructor(name){this.name=name;channels.add(this);}
    postMessage(payload){
      for(const peer of channels) if(peer!==this&&peer.name===this.name) peer.onmessage?.({data:payload});
    }
    close(){channels.delete(this);}
  }
  globalThis.BroadcastChannel=Channel;
  window.desktop=bridge();
  try {
    const adapter=createElectronAdapter();
    let a=0,b=0,preferences=[];
    const closeA=adapter.windows.onWorkspaceSync('a',()=>a++);
    const closeB=adapter.windows.onWorkspaceSync('b',()=>b++);
    const closePref=adapter.windows.onReviewPreferenceSync(value=>preferences.push(value));
    adapter.windows.publishWorkspaceSync('a');
    adapter.windows.publishReviewPreferenceSync({full_source_check:true});
    assert.equal(a,1);
    assert.equal(b,0);
    assert.deepEqual(preferences,[{full_source_check:true}]);
    closeA();
    closePref();
    adapter.windows.publishWorkspaceSync('a');
    adapter.windows.publishReviewPreferenceSync({full_source_check:false});
    assert.equal(a,1);
    assert.equal(preferences.length,1);
    closeB();
    assert.equal(channels.size,0);
  } finally {
    globalThis.BroadcastChannel=original;
    delete window.desktop;
  }
});

test('Business modules do not directly access window.desktop',()=>{
  const web=new URL('../web/',import.meta.url);
  for(const name of readdirSync(web,{recursive:true})){
    const normalized=name.replaceAll('\\','/');
    if(normalized.startsWith('platform/')||! /\.tsx?$/.test(normalized)) continue;
    const source=readFileSync(new URL(normalized,web),'utf8');
    assert.doesNotMatch(source,/\b(?:window|globalThis)\s*(?:(?:\?\.)?\s*\[\s*['"]desktop['"]\s*\]|(?:\?\.|\.)\s*desktop\b)/,normalized);
  }
});

test('platform provider selection is ordered, lazy, and fails closed', async () => {
  const {selectPlatform} = await import('../web/platform/index.ts');
  const custom = {kind:'synthetic'};
  const broken = {available:()=>true, create:()=>{throw new Error('unavailable bridge')}};
  assert.equal(selectPlatform([]).kind,'web');
  assert.equal(selectPlatform([{...broken,available:()=>false}, {available:()=>true,create:()=>custom}, broken]),custom);
  assert.throws(()=>selectPlatform([broken]),/unavailable bridge/);
});
