'use strict';
// Shared by the review dialog and the native close handshake.
const sourceNames = {pdf:'PDF 文本',ocr:'OCR 识别',rule:'规则推断',manual:'人工修改',cleared:'人工清空',unset:'未识别',legacy:'历史数据'};
let queue=[], position=0, patch={}, draftTimer, saving=Promise.resolve(), switching=false;
let boxes={}, marker='', evidenceKey='', generation=0;
function showSettings() {
  const themes=ThemeManager.list();
  const cards=themes.map(t=>`<label class="palette">
    <input type="radio" name="theme" value="${t.id}">
    <span class="mini" style="--paper:${t.colors?.background||'linear-gradient(115deg,var(--lightPaper) 50%,var(--darkPaper) 50%)'};--rail:${t.colors?.sidebar||'var(--color-sidebar)'};--accent:${t.colors?.primary||'var(--color-primary)'}"><i></i></span>
    ${esc(t.name)}</label>`).join('');
  const opts=settings(false);
  const cut=opts.indexOf('<div class="exportChoices">');
  openBox('偏好设置',`<div class="prefLayout"><nav>${['常规','外观','导出设置','关于'].map((t,i)=>btn('prefTab',t,'','', 'data-id="'+i+'"')).join('')}</nav>
    <div><section>${opts.slice(0,cut)}<div class="hint"><b>本地票夹</b><p class="pathText">${esc(info.storage)}</p>
    ${info.portable?'便携版数据保存在程序旁，移动前请备份整个数据目录。':'卸载后保留本地数据。'}</div></section>
    <section hidden><h3>外观主题</h3><div class="palettes" style="--lightPaper:${themes[1].colors.background};--darkPaper:${themes[2].colors.background}">${cards}</div>
    <p id="resolved"></p>${btn('defaultTheme','恢复默认','','small')}</section>
    <section hidden><h3>默认导出选项</h3>${opts.slice(cut)}</section>
    <section hidden><h3>票笺 ${esc(info.version)}</h3><p>本地发票助手 · 内置离线识别</p><p>在核对页选择字段查看来源，按 Ctrl + S 保存草稿，按 Ctrl + Enter 确认并继续。</p></section></div></div>`,
    btn('cancel','取消')+btn('savePrefs','保存偏好','','primary'),'preferences');
  prefTab(0);
  updateTheme(ThemeManager.getCurrent());
  for(const el of $$('[name=theme]')) el.onchange=()=>ThemeManager.preview(el.value);
}
let initialAppearance=true;
function updateTheme({choice,effective}) {
  api.appearance(choice,effective,initialAppearance).catch(()=>{});
  initialAppearance=false;
  if(!$('#resolved')) return;
  for(const el of $$('[name=theme]')) el.checked=el.value===choice;
  $('#resolved').textContent='当前显示 · '+ThemeManager.list().find(t=>t.id===effective).name;
}
function prefTab(index){
  $$('.prefLayout section').forEach((s,i)=>s.hidden=i!==index);
  $$('.prefLayout nav button').forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
}
function changeField(k,op,value=''){
  if(!review||review.archived||switching)return;
  const input=$('[data-field="'+k+'"]');
  input.value=value;
  patch[k]=op==='set'?{op,value}:{op};
  dirty=true;
  generation++;
  $('#draftState').textContent='尚未保存';
  clearTimeout(draftTimer);
  draftTimer=setTimeout(()=>guard(()=>flushDraft()),800);
  labelSource(input);
}
function labelSource(input){
  const key=input.dataset.field;
  const source=({set:'manual',clear:'cleared',reset:review.candidates[key]?.find(c=>c.value===review.automatic[key])?.source||
      (review.automatic[key]?'rule':'unset')})[patch[key]?.op]||review.sources[key];
  const badge=input.parentElement.querySelector('.origin');
  badge.textContent=sourceNames[source];
  badge.classList.toggle('manual',source==='manual'||source==='cleared');
}
function setupFields(){
  patch=structuredClone(review.draft);
  evidenceKey=marker='';
  boxes={};
  for(const input of $$('.editpane [data-field]')){
    const k=input.dataset.field, op=patch[k];
    if(op) input.value=op.op==='reset'?review.automatic[k]||'':op.value||'';
    const caption=input.parentElement.querySelector('span');
    if(caption)caption.insertAdjacentHTML('beforeend','<small class="origin"></small>');
    else input.insertAdjacentHTML('beforebegin','<small class="origin"></small>');
    labelSource(input);
    input.onfocus=()=>guard(()=>evidence(k));
    input.onclick=()=>{if(evidenceKey!==k)guard(()=>evidence(k));};
    input.oninput=()=>{
      const v=input.value.trim();
      if(!review.archived&&!switching){
        patch[k]=v?{op:'set',value:v}:{op:'clear'};
        dirty=true;
        generation++;
        labelSource(input);
        $('#draftState').textContent='尚未保存';
        clearTimeout(draftTimer);
        draftTimer=setTimeout(()=>guard(()=>flushDraft()),800);
      }
    };
  }
}
async function evidence(key) {
  evidenceKey=key;
  const options=review.candidates[key]||[];
  const old=review.previous[key], now=review.automatic[key];
  const controls=!review.archived;
  $('#evidence').innerHTML=`<div class="row"><b>字段来源 · ${esc($('[data-field="'+key+'"]').parentElement.innerText.split('\n')[0])}</b>
    ${controls&&now!==undefined?btn('resetField','恢复自动','','small'):''}
    ${controls?btn('clearField','人工清空','','small'):''}</div>
    <p>原识别值　${esc(old??'暂无')}　　本次识别　${esc(now??'暂无')}</p>
    <p>当前生效　${esc(review.fields[key]||'空白')}</p>
    ${options.length?options.map((c,i)=>`<div class="candidate"><span>${sourceNames[c.source]} · 第 ${c.page+1} 页<br>${esc(c.evidence)}</span>
      ${btn('locate','定位','','small','data-id="'+i+'"')}${controls?btn('adopt','采用 '+c.value,'','small','data-id="'+i+'"'):''}</div>`).join(''):'<p>暂无可靠的原件定位信息</p>'}
    <small id="anchorStatus"></small>`;
  const field=$('[data-field="'+key+'"]').parentElement;
  const right=field.nextElementSibling;
  const end=right?.matches('.field:not(.full)')&&right.offsetTop===field.offsetTop?right:field;
  end.after($('#evidence'));
  $('#evidence').hidden=false;
  $('#evidence').scrollIntoView({block:'nearest'});
  marker='';
  drawMarker();
  const idx=options.findIndex(c=>c.value===now);
  if(options.length) await locate(Math.max(0,idx));
}
async function locate(i){
  const key=evidenceKey, c=review.candidates[key][i];
  marker=key+':'+i;
  if(pageNo!==c.page || !$('#sheet'))await loadImage(c.page);
  if(!review||key!==evidenceKey)return;
  drawMarker();
  $('#anchorStatus').textContent=boxes[marker]?'':'仅能定位到页面，请核对原文';
}
function drawMarker(){
  const el=$('#highlight');
  if(!el)return;
  const b=boxes[marker];
  el.hidden=!b;
  if(!b)return;
  const [x,y,r,t]=b;
  Object.assign(el.style,{left:x*100+'%',top:y*100+'%',width:(r-x)*100+'%',height:(t-y)*100+'%'});
  el.scrollIntoView({block:'nearest',inline:'nearest'});
}
function flushDraft(){
  clearTimeout(draftTimer);
  const row=review;
  saving=saving.catch(()=>{}).then(async()=>{
    if(!row||row!==review||row.archived||!dirty)return;
    const gen=generation;
    const res=await api.review('draft.save',{id:row.id,revision:row.revision,patch});
    row.revision=res.revision;
    row.hasDraft=true;
    if(gen===generation && review===row){
      dirty=false;
      $('#draftState').textContent='草稿已保存';
    }
  });
  return saving;
}
function flushBeforeExit(){
  if(!review)return false;
  if(switching){setTimeout(()=>{if(!flushBeforeExit())api.readyToClose();},100);return true;}
  guard(async()=>{
    await flushDraft();
    if(!dirty)await api.readyToClose();
  });
  return true;
}
async function moveReview(step,action='move'){
  if(!review||switching)return;
  switching=true;
  const row=review;
  modal.inert=true;
  try{
    if(action==='confirm'){
      for(const [k,v] of Object.entries(fieldValues())){
        if(!(k in patch)&&v!==(row.fields[k]||'')){
          patch[k]=v?{op:'set',value:v}:{op:'clear'};
          dirty=true;
        }
      }
    }
    await flushDraft();
    if(action==='confirm'){
      await api.review('save',{id:row.id,revision:row.revision,patch,confirm:true});
      if(state.tab==='all'&&state.view==='all')state.picked.add(row.id);
      toast('已确认并保存到本地票夹');
    }
    if(action==='discard')await api.review('draft.discard',{id:row.id,revision:row.revision});
    if(action==='repeat'){
      const res=await api.read([row.id],['ready','review'].includes(row.state));
      if(res.errors.length)throw Error(res.errors[0]);
    }
    await refresh();
    const next=position+step;
    if(action==='close'||next<0||next>=queue.length){dismiss(true);return;}
    await viewDetail(queue[next],true);
  }finally{modal.inert=false;switching=false;}
}

window.addEventListener('resize',()=>{
  if(document.getElementById('sheet'))applyZoom(zoom);
});
