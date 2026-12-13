// No WebView2 or invoice data required.
const assert=require('node:assert/strict');
const path=require('node:path');
const fs=require('node:fs');
const vm=require('node:vm');
const app=path.resolve(__dirname,'../app');
const load=id=>JSON.parse(fs.readFileSync(path.join(app,'themes',id+'.json'),'utf8'));
const palettes=['classic','graphite'].map(load);
function luminance(hex) {
  return hex.slice(1).match(/../g).reduce((sum,c,i)=>{
    const v=parseInt(c,16)/255;
    return sum+[.2126,.7152,.0722][i]*(v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
  },0);
}
for(const {colors:c} of palettes) {
  for(const [fg,bg,target] of [
    ['text','background',4.5],['muted','surface',4.5],['primary','surface',4.5],
    ['onPrimary','primary',4.5],['danger','dangerBg',4.5],['warning','warningBg',4.5],
    ['sidebarText','sidebar',4.5],['focus','surface',3],['control','surface',3]
  ]) {
    const [a,b]=[luminance(c[fg]),luminance(c[bg])].sort((a,b)=>a-b);
    assert.ok((b+.05)/(a+.05)>=target,fg+' on '+bg);
  }
}
const store=new Map();
let change;
const media={matches:true,addEventListener:(_,f)=>{change=f;}};
function start(legacyLibrary=false) {
  const window={legacyLibrary,piaojianPalettes:palettes};
  const ctx=vm.createContext({window,matchMedia:()=>media,
    document:{documentElement:{style:{setProperty(){}},dataset:{}}},
    localStorage:{getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v)}});
  vm.runInContext(fs.readFileSync(path.join(app,'theme.js'),'utf8'),ctx);
  const t=window.ThemeManager;
  assert.equal(t.list().length,3);
  return {t,ctx};
}
const {t,ctx}=start();
assert.equal(t.getCurrent().effective,'graphite');
media.matches=false;change();
assert.equal(t.getCurrent().effective,'classic');
t.preview('graphite');t.rollback();assert.equal(t.getCurrent().choice,'system');
t.preview('graphite');t.commit();assert.equal(start(true).t.getCurrent().choice,'graphite');
const sample=load('example-ocean');
const register=obj=>vm.runInContext('window.ThemeManager.register('+JSON.stringify(obj)+')',ctx);
for(const update of [{id:'system'},{id:'classic'},{schemaVersion:2},{base:sample.id},
  {colors:{evil:'#222222'}},{colors:{primary:'url(x)'}},{colors:{primary:'red;position:fixed'}}])
  assert.throws(()=>register({...sample,...update}));
register(sample);assert.throws(()=>register(sample));
assert.equal(t.apply(sample.id).effective,sample.id);
assert.equal(t.list()[3].colors.text,palettes[0].colors.text);
store.set('appearance.v1','{bad');assert.equal(start().t.getCurrent().choice,'classic');
store.clear();assert.equal(start(true).t.getCurrent().choice,'classic');
console.log('Theme registration, contrast pairs, system changes, rollback and persistence passed.');
