'use strict';
window.ThemeManager = (() => {
  const registry = new Map(), watchers = new Set();
  const media = matchMedia('(prefers-color-scheme: dark)');
  const supplied = window.piaojianPalettes;
  const intact = Array.isArray(supplied) && supplied.length===2 &&
    supplied.every((t,i)=>t?.id===['classic','graphite'][i] && t.schemaVersion===1 &&
      t.mode===['light','dark'][i] && t.colors?.primary &&
      Object.values(t.colors).every(v=>typeof v==='string' && /^#[0-9a-f]{6}$/i.test(v)));
  const builtins = intact ? supplied : [
    {id:'classic', name:'经典青绿', mode:'light', colors:{background:'#F5F7F9',primary:'#076F5D',sidebar:'#122F31'}},
    {id:'graphite', name:'深色石墨（不可用）', mode:'light', colors:{background:'#F5F7F9',primary:'#076F5D',sidebar:'#122F31'}}
  ];
  const keys = Object.keys(builtins[0].colors);
  const allowed = ['id','name','author','schemaVersion','mode','base','colors'];
  const key = 'appearance.v1';
  let saved = window.legacyLibrary ? 'classic' : 'system', choice, effective;
  try {
    const raw = localStorage.getItem(key);
    if (raw !== null) saved = JSON.parse(raw).id;
    else if(localStorage.getItem('prefs')) saved = 'classic';
  } catch { saved = 'classic'; }

  function validate(t) {
    return !!(t && t.schemaVersion === 1 && Object.keys(t).every(k=>allowed.includes(k)) &&
      typeof t.id==='string' && /^[a-z][a-z0-9-]{0,47}$/.test(t.id) &&
      t.id!=='system' && !registry.has(t.id) && ['classic','graphite'].includes(t.base) &&
      t.mode===registry.get(t.base)?.mode && typeof t.name==='string' && t.name.trim() && t.name.length<=40 &&
      (t.author===undefined || (typeof t.author==='string' && t.author.length<=80)) &&
      t.colors && Object.getPrototypeOf(t.colors)===Object.prototype &&
      Object.entries(t.colors).every(([k,v])=>keys.includes(k)&&typeof v==='string'&&/^#[0-9a-f]{6}$/i.test(v)));
  }
  function add(t) {
    registry.set(t.id,Object.freeze({...t,colors:Object.freeze({...registry.get(t.base)?.colors,...t.colors})}));
  }
  builtins.forEach(add);
  function register(t) {
    if(!validate(t)) throw Error('主题标识、基础主题或配色无效');
    add(t);
  }
  function getCurrent(){ return {choice,effective,mode:registry.get(effective).mode}; }
  function apply(id) {
    choice = intact && (id==='system'||registry.has(id))?id:'classic';
    effective = choice==='system'?(media.matches?'graphite':'classic'):choice;
    const t=registry.get(effective), root=document.documentElement;
    root.dataset.theme=t.id;
    root.style.colorScheme=t.mode;
    for(const [k,v] of Object.entries(t.colors)) root.style.setProperty('--color-'+k,v);
    for(const fn of watchers) fn(getCurrent());
    return getCurrent();
  }
  function commit() {
    localStorage.setItem(key,JSON.stringify({id:choice}));
    saved=choice;
    window.studio?.appearance(choice,effective,true).catch(()=>{});
  }
  media.addEventListener('change',()=>{if(choice==='system')apply(choice);});
  apply(saved);
  // Remember the choice even for a fresh profile before a library is created.
  try { localStorage.setItem(key,JSON.stringify({id:choice})); } catch {}
  return Object.freeze({validate,register,getCurrent,apply,preview:apply,commit,
    list:()=>[{id:'system',name:'跟随系统'},...registry.values()],
    rollback:()=>apply(saved),reset:()=>apply('system'),
    subscribe(fn){watchers.add(fn);return ()=>watchers.delete(fn);}});
})();
