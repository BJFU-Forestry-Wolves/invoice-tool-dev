'use strict';
const api = window.studio,
  $ = (s) => document.querySelector(s),
  $$ = (s) => [...document.querySelectorAll(s)];
const esc = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
const icon = (k, cl = '') =>
  `<svg class="${cl}" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">${(
    glyphs[k] || []
  )
    .map(
      ([tag, a]) =>
        `<${tag} ${Object.entries(a)
          .map(([key, v]) => `${key}="${esc(v)}"`)
          .join(' ')}/>`,
    )
    .join('')}</svg>`;
$$('[data-i]').forEach((e) => (e.outerHTML = icon(e.dataset.i)));
const btn = (action, text, ic = '', cl = '', extra = '') =>
  `<button data-action="${action}" class="${cl}" ${extra}>${ic ? icon(ic) : ''}${esc(text)}</button>`;
const ib = (action, title, ic, extra = '') =>
  btn(action, '', ic, 'icon', `title="${esc(title)}" aria-label="${esc(title)}" ${extra}`);
const statusNames = { pending: '待识别', ready: '已识别', review: '待核对', failed: '识别失败' };
const pages = {
  all: '我的发票',
  pending: '待识别',
  review: '待核对',
  failed: '识别失败',
  exported: '已导出',
  archive: '回收站',
  history: '导出记录',
};
const defaultFilter = () => ({ from: '', to: '', sort: 'recent', type: '', ext: '' });
const state = {
  view: 'all',
  tab: 'all',
  rows: [],
  history: [],
  q: '',
  picked: new Set(),
  page: 1,
  filter: defaultFilter(),
  busy: false,
  loaded: false,
};
const fmt = (v) =>
  v !== '' && v != null && Number.isFinite(+v)
    ? '¥' + Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : '—';
const total = (rs) => rs.reduce((n, r) => n + Math.round(Number(r.fields.amount || 0) * 100), 0) / 100;
const hasFilter = () => JSON.stringify(state.filter) !== JSON.stringify(defaultFilter());
const disabled = (b) => (b ? 'disabled' : '');
const checked = (b) => (b ? 'checked' : '');
const PAGE_SIZE = 50,
  modal = $('#modal');
let info,
  review,
  previewSeq = 0,
  zoom = 1,
  pageNo = 0,
  previewCount = 1,
  dirty = false;
let prefs = { uploader: '', copies: true, extended: false };
try {
  Object.assign(prefs, JSON.parse(localStorage.getItem('prefs') || '{}'));
} catch {}
function persist() {
  localStorage.setItem('prefs', JSON.stringify(prefs));
}
function toast(msg, bad = false) {
  const node = document.createElement('div');
  node.textContent = msg;
  node.className = bad ? 'error' : '';
  $('#toasts').append(node);
  setTimeout(() => node.remove(), bad ? 6600 : 3300);
}
function message(text, kind = '', actions = '', details = []) {
  const banner = $('#banner');
  banner.hidden = !text;
  banner.className = kind;
  banner.innerHTML = `<div class="notice">${icon(kind === 'error' ? 'CircleAlert' : kind === 'warn' ? 'TriangleAlert' : 'CircleCheck')}<div class="wide">${esc(text)}${details.length ? `<details><summary>查看详情</summary>${details.map((v) => `<p>${esc(v)}</p>`).join('')}</details>` : ''}</div>${actions}${ib('dismiss', '关闭提示', 'X')}</div>`;
}
function onError(e) {
  const txt = String(e.message || e).replace(/^Error:\s*/, '');
  if (modal.open && $('.formerror')) $('.formerror').textContent = txt;
  else message(txt, 'error', !state.loaded ? btn('refresh', '重试', 'RefreshCcw', 'small') : '');
}
async function guard(fn) {
  try {
    await fn();
  } catch (e) {
    onError(e);
  }
}
function busy(v) {
  state.busy = v;
  document.body.classList.toggle('busy', v);
  $$('#drop button').forEach((b) => (b.disabled = v));
  if (!v) $('#progress').hidden = true;
  render();
}
async function refresh() {
  const [rows, history] = await Promise.all([api.list(), api.history()]);
  state.rows = rows;
  state.history = history;
  state.loaded = true;
  render();
}
function switchView(view, tab = 'all') {
  Object.assign(state, { view, tab, page: 1, q: '', filter: defaultFilter() });
  state.picked.clear();
  $('#search').value = '';
  $('#banner').hidden = true;
  $('#grid').scrollTop = 0;
  render();
}
function viewRows() {
  return state.rows.filter((r) =>
    state.view === 'archive'
      ? r.archived
      : !r.archived &&
        (state.view === 'all' || (state.view === 'exported' ? !!r.exported : r.state === state.view)),
  );
}
function shownRows() {
  const f = state.filter,
    q = state.q.trim().toLowerCase();
  const rows = viewRows().filter((r) => {
    if (state.tab !== 'all' && state.tab !== r.state) return false;
    if (q && ![r.name, ...Object.values(r.fields)].join('\n').toLowerCase().includes(q)) return false;
    const day = r.fields.date;
    if ((f.from && (!day || day < f.from)) || (f.to && (!day || day > f.to))) return false;
    if (f.type && r.fields.type !== f.type) return false;
    if (f.ext && (f.ext === 'pdf') !== /\.pdf$/i.test(r.name)) return false;
    return true;
  });
  if (f.sort === 'date') rows.sort((a, b) => (b.fields.date || '').localeCompare(a.fields.date || ''));
  if (f.sort === 'amount') rows.sort((a, b) => Number(b.fields.amount || 0) - Number(a.fields.amount || 0));
  if (f.sort === 'old') rows.reverse();
  return rows;
}
function nav() {
  const active = state.rows.filter((r) => !r.archived);
  const count = (k) =>
    k === 'archive'
      ? state.rows.length - active.length
      : k === 'history'
        ? state.history.length
        : k === 'all'
          ? active.length
          : k === 'exported'
            ? active.filter((r) => r.exported).length
            : active.filter((r) => r.state === k).length;
  const item = (k, ic) =>
    `<button data-action="view" data-view="${k}" class="${k === state.view ? 'active' : ''}">${icon(ic)}${pages[k]}<small>${count(k) || ''}</small></button>`;
  $('#nav').innerHTML =
    `<h3>发票管理</h3>${item('all', 'ReceiptText')}${item('pending', 'Clock3')}${item('review', 'ScanLine')}${count('failed') ? item('failed', 'CircleAlert') : ''}<h3>归档与记录</h3>${item('exported', 'FileCheck2')}${item('history', 'History')}${item('archive', 'Archive')}`;
}
function empty(title, body, action = '') {
  return `<div class="empty"><div class="emptybox">${icon('ReceiptText')}</div><h3>${esc(title)}</h3><p>${esc(body)}</p>${action}</div>`;
}
function render() {
  nav();
  const all = viewRows(),
    rows = shownRows(),
    archive = state.view === 'archive',
    history = state.view === 'history';
  const nums = new Map();
  for (const r of state.rows)
    if (!r.archived && r.fields.number) nums.set(r.fields.number, (nums.get(r.fields.number) || 0) + 1);
  state.filtered = rows;
  const ids = new Set(rows.map((r) => r.id));
  state.picked.forEach((id) => {
    if (!ids.has(id)) state.picked.delete(id);
  });
  const selected = rows.filter((r) => state.picked.has(r.id)),
    canRead = (selected.length ? selected : rows).filter((r) => ['pending', 'failed'].includes(r.state));
  state.toRead = canRead.map((r) => r.id);
  state.selected = selected;
  $('#heading').textContent = $('#crumb').textContent = pages[state.view];
  $('#drop').hidden = archive || history || state.view === 'exported';
  $('#drop').classList.toggle('compact', all.length > 0);
  $('#tools').hidden = history;
  $('#foot').hidden = history;
  const eligible = rows.filter((r) => r.state === 'ready' && r.fields.amount);
  const seen = new Set();
  const confirmed = eligible.filter((r) => {
    if (seen.has(r.fields.number)) return false;
    seen.add(r.fields.number);
    return true;
  });
  $('#stats').innerHTML = history
    ? `已导出 <b>${state.history.length}</b> 批次`
    : `共 <b>${rows.length}</b> 张<i></i>${archive ? '已移入回收站，可随时恢复' : `已识别合计 <b class="money" title="只统计已识别的发票，重复票号仅计一次">${fmt(total(confirmed))}</b>`}`;
  $('#actions').innerHTML = history
    ? ''
    : archive
      ? btn('restore', '恢复所选', 'ArchiveRestore', 'primary', disabled(!selected.length || state.busy))
      : (selected.length ? ib('archive', '移入回收站', 'Archive', disabled(state.busy)) : '') +
        (canRead.length || (!rows.length && state.view === 'all')
          ? btn(
              'read',
              canRead.length ? `一键识别 (${canRead.length})` : '一键识别',
              'ScanLine',
              canRead.length ? 'primary' : '',
              disabled(!canRead.length || state.busy),
            )
          : '') +
        btn(
          'export',
          selected.length ? `导出所选 (${selected.length})` : '导出所选',
          'ArrowDownToLine',
          selected.length && !canRead.length ? 'primary' : '',
          disabled(!selected.length || state.busy),
        );
  if (history) {
    $('#grid').innerHTML = state.history.length
      ? state.history
          .map(
            (r) =>
              `<div class="historyrow"><div class="file">${icon('FolderOpen')}</div><div class="wide truncate" style="flex:1"><div class="name">${esc(r.created.replace('T', ' '))}　${r.count} 张</div><div title="${esc(r.path)}" class="sub truncate">${esc(r.path)}</div></div><div class="price numeric">${fmt(r.total)}</div><div class="toolset">${btn('showBook', '打开表格', 'FileText', 'small ghost', `data-id="${r.id}"`)}${btn('showBatch', '打开目录', 'FolderOpen', 'small', `data-id="${r.id}"`)}</div></div>`,
          )
          .join('')
      : empty(
          '暂无导出记录',
          '导出的每一批文件都会在这里留下记录。',
          btn('home', '回到我的发票', 'ArrowLeft', 'small'),
        );
    return;
  }
  $('#filter').classList.toggle('on', hasFilter());
  $('#tabs').innerHTML =
    state.view === 'all'
      ? ['all', 'pending', 'review', 'ready']
          .map(
            (k) =>
              `<button data-action="tab" data-view="${k}" class="${state.tab === k ? 'on' : ''}">${k === 'all' ? '全部' : statusNames[k]}<small>${k === 'all' ? all.length : all.filter((r) => r.state === k).length}</small></button>`,
          )
          .join('')
      : `<strong>${pages[state.view]}</strong>`;
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  state.page = Math.min(pageCount, state.page);
  const visible = rows.slice((state.page - 1) * PAGE_SIZE, state.page * PAGE_SIZE);
  const header = `<thead><tr><th><input type="checkbox" aria-label="全选筛选结果" id="checkAll" ${checked(rows.length && selected.length === rows.length)} ${disabled(!rows.length || state.busy)}></th><th class="filecol">发票信息</th><th class="typecol">用途 / 类型</th><th class="datecol">开票日期</th><th class="amountcol right">价税合计</th><th class="statuscol">状态</th><th class="endcol"></th></tr></thead>`;
  const body = visible
    .map((r) => {
      const f = r.fields,
        pdf = /\.pdf$/i.test(r.name),
        name = f.seller || r.name,
        dup = nums.get(f.number) > 1;
      const sub = f.number || r.issues[0] || r.added.replace('T', ' ').slice(0, 16) + ' 导入';
      return `<tr data-id="${r.id}" class="item ${state.picked.has(r.id) ? 'selected' : ''}" tabindex="0"><td><input class="choose" type="checkbox" aria-label="选择 ${esc(name)}" ${checked(state.picked.has(r.id))} ${disabled(state.busy)}></td><td><div class="row"><div class="file ${pdf ? '' : 'photo'}">${icon(pdf ? 'FileText' : 'FileImage')}<small>${pdf ? 'PDF' : 'IMG'}</small></div><div class="truncate"><div class="name" title="${esc(name)}">${esc(name)}</div><div class="sub truncate numeric" title="${esc(sub)}">${esc(sub)}${dup ? '<span class="duplicate">同票号</span>' : ''}</div></div></div></td><td class="typecol" title="${esc(f.purpose)}">${esc(f.purpose || '—')}<div class="sub truncate">${esc(f.type || '')}</div></td><td class="datecol numeric">${esc(f.date || '—')}</td><td class="right price numeric amountcol">${fmt(f.amount)}</td><td><div class="chip ${r.state}" title="${esc(r.issues.join(' · '))}">${statusNames[r.state]}</div>${r.exported ? '<div class="sub">已导出</div>' : ''}</td><td class="endcol">${ib('detail', '查看发票', 'ChevronRight', `data-id="${r.id}"`)}</td></tr>`;
    })
    .join('');
  let blank = '';
  if (!rows.length) {
    if (!state.loaded) blank = empty('正在打开本地票夹', '正在准备离线识别服务…');
    else if (state.q || hasFilter())
      blank = empty('没有匹配的发票', '换个关键词或清除筛选条件。', btn('reset', '清除筛选', '', 'small'));
    else if (state.view === 'all' && state.tab === 'all')
      blank = empty('还没有发票', '识别结果会保存在票夹里，勾选后可导出报销表。');
    else
      blank = empty(
        archive ? '回收站是空的' : '这里暂时没有发票',
        '你可以返回全部发票查看更多记录。',
        btn('home', '回到我的发票', 'ArrowLeft', 'small'),
      );
  }
  const grid = $('#grid'),
    top = grid.scrollTop;
  grid.innerHTML = `<table>${header}<tbody>${body}</tbody></table>` + blank;
  grid.scrollTop = top;
  $('#checkAll').indeterminate = !!selected.length && selected.length !== rows.length;
  $('#foot').hidden = !rows.length;
  $('#foot').innerHTML =
    `<div class="cluster">${selected.length ? `<span>已选 <b>${selected.length}</b> 张</span><span>合计 <b class="numeric">${fmt(total(selected))}</b></span>${btn('none', '取消选择', '', 'link')}` : `<span>共 ${rows.length} 张</span><span>${archive ? '恢复后可重新查看' : rows.length ? '点击发票查看详情' : ''}</span>`}</div><div class="paging" ${pageCount === 1 ? 'hidden' : ''}>${ib('prev', '上一页', 'ChevronLeft', disabled(state.page === 1))}<span class="page">${state.page}</span><span>/ ${pageCount}</span>${ib('next', '下一页', 'ChevronRight', disabled(state.page === pageCount))}</div>`;
}
async function bring(source, files) {
  if (state.busy || modal.open) return;
  busy(true);
  try {
    const result = source === 'drop' ? await api.drop(files) : await api.choose(source === 'folder');
    if (!result) return;
    switchView('all');
    await refresh();
    const { added, existing, rejected } = result;
    const recent = new Set([...added, ...existing]);
    state.picked = new Set(
      state.rows.filter((r) => recent.has(r.id) && ['pending', 'failed'].includes(r.state)).map((r) => r.id),
    );
    render();
    const text = [
      added.length ? `已导入 ${added.length} 张` : '',
      existing.length ? `${existing.length} 份已在票夹中，未重复添加` : '',
      rejected.length ? `${rejected.length} 份无法导入` : '',
      result.stopped ? '已停止' : '',
    ]
      .filter(Boolean)
      .join('，');
    message(
      text + (state.picked.size ? '。点击「一键识别」开始处理。' : ''),
      rejected.length ? 'warn' : '',
      '',
      rejected,
    );
  } finally {
    busy(false);
  }
}
async function recognize(ids, force = false) {
  if (!ids.length || state.busy) return;
  busy(true);
  message('');
  try {
    const results = await api.read(ids, force);
    await refresh();
    switchView('all');
    state.picked = new Set(
      state.rows.filter((r) => ids.includes(r.id) && r.state === 'ready').map((r) => r.id),
    );
    const reviewRow = state.rows.find((r) => ids.includes(r.id) && r.state === 'review');
    const fail = state.rows.find((r) => ids.includes(r.id) && r.state === 'failed');
    const text = [
      results.stopped ? '已停止' : '',
      results.ready ? `${results.ready} 张已识别并保存` : '',
      results.review ? `${results.review} 张待核对` : '',
      results.failed ? `${results.failed} 张失败` : '',
    ]
      .filter(Boolean)
      .join('，');
    const details = [
      ...results.errors,
      ...state.rows
        .filter((r) => ids.includes(r.id) && r.state === 'failed')
        .map((r) => r.name + ' · ' + r.issues.join('，')),
    ];
    message(
      text,
      results.failed ? 'error' : reviewRow ? 'warn' : '',
      reviewRow
        ? btn('detail', '立即核对', 'ScanLine', 'small', `data-id="${reviewRow.id}"`)
        : fail
          ? btn('detail', '查看原因', 'CircleAlert', 'small', `data-id="${fail.id}"`)
          : '',
      details,
    );
  } finally {
    busy(false);
  }
}
api.onProgress((p) => {
  const bar = $('#progress');
  bar.hidden = !p;
  if (!p) return;
  const writing = $('#exportStatus');
  if (writing && state.busy) {
    bar.hidden = true;
    writing.textContent = p.stage + (p.pages > 1 ? ` · ${p.page} / ${p.pages}` : '…');
    return;
  }
  if (p.row) {
    let i = state.rows.findIndex((r) => r.id === p.row.id);
    if (i >= 0) state.rows[i] = p.row;
    if (p.index % 5 === 0 || p.index === p.total) render();
  }
  const name = p.name || state.rows.find((r) => r.id === p.id)?.name || '';
  bar.innerHTML = `<div class="notice">${icon('LoaderCircle')}<b>${esc(p.stage)}</b><span class="wide truncate">${esc(name)}</span>${p.page ? `第 ${p.page}/${p.pages} 页　` : ''}${p.index} / ${p.total}${p.total > 1 ? btn('stop', '停止后续', '', 'small') : ''}</div><div class="meter"><div style="width:${Math.min(100, (100 * (p.index - (p.row ? 0 : 0.5))) / p.total)}%"></div></div>`;
});
function openBox(title, body, footer = '', cls = '') {
  dirty = false;
  modal.className = cls;
  modal.setAttribute('aria-label', title);
  modal.innerHTML = `<div class="dialoghead"><h2 class="truncate">${esc(title)}</h2>${ib('cancel', '关闭', 'X')}</div><div class="dialogbody ${cls === 'guide' ? 'help' : ''}">${body}<div class="formerror" role="alert"></div></div>${footer ? `<div class="dialogfoot">${footer}</div>` : ''}`;
  if (!modal.open) modal.showModal();
}
function dismiss(force = false) {
  if (modal.classList.contains('preferences')) ThemeManager.rollback();
  if (!force && dirty && !window.confirm('放弃尚未保存的修改？')) return false;
  dirty = false;
  review = null;
  previewSeq++;
  modal.close();
  modal.innerHTML = '';
  return true;
}
modal.addEventListener('cancel', (e) => {
  e.preventDefault();
  if (!state.busy) review ? guard(()=>moveReview(0,'close')) : dismiss();
});
function entry(k, title, value = '', type = 'text', full = false, placeholder = '', length = 240) {
  return `<label class="field ${full ? 'full' : ''}"><span>${esc(title)}</span><input data-field="${k}" type="${type}" value="${esc(value)}" placeholder="${esc(placeholder)}" maxlength="${length}" ${['amount', 'paid', 'tax', 'net'].includes(k) ? 'inputmode="decimal"' : ''}></label>`;
}
function option(v, txt, match) {
  return `<option value="${esc(v)}" ${v === match ? 'selected' : ''}>${esc(txt)}</option>`;
}
function fieldValues() {
  return Object.fromEntries($$('[data-field]').map((el) => [el.dataset.field, el.value.trim()]));
}
function showFilters() {
  const f = state.filter,
    types = [
      ...new Set(
        viewRows()
          .map((r) => r.fields.type)
          .filter(Boolean),
      ),
    ];
  openBox(
    '筛选与排序',
    `<div class="form">${entry('from', '开票起始日期', f.from, 'date')}${entry('to', '开票截止日期', f.to, 'date')}<label class="field">发票类型<select data-field="type">${option('', '全部类型', f.type) + types.map((t) => option(t, t, f.type)).join('')}</select></label><label class="field">原件格式<select data-field="ext">${option('', '全部格式', f.ext) + option('pdf', 'PDF 文档', f.ext) + option('image', '图片', f.ext)}</select></label><label class="field full">排序方式<select data-field="sort">${[
      ['recent', '最近导入优先'],
      ['old', '最早导入优先'],
      ['amount', '金额从高到低'],
      ['date', '开票日期从新到旧'],
    ]
      .map(([v, t]) => option(v, t, f.sort))
      .join('')}</select></label></div>`,
    btn('reset', '重置', '', 'ghost left') + btn('cancel', '取消') + btn('apply', '应用筛选', '', 'primary'),
  );
}
function settings(exporting) {
  return `<div class="form">${entry('uploader', exporting ? '本次默认上传人（选填）' : '默认上传人（选填）', prefs.uploader, 'text', true, '仅补充未填写上传人的发票', 60)}</div>
 <div class="exportChoices">
 <label class="checklabel"><input id="copies" type="checkbox" ${checked(prefs.copies)}><span>附带发票副本和汇总清单<small class="sub">按月份整理副本，统一命名并生成 summary.csv</small></span></label>
 <label class="checklabel"><input id="extended" type="checkbox" ${checked(prefs.extended)}><span>在表格中增加价税合计和完整票号<small class="sub">默认使用七列表格，未填写的付款日期和实付款留空</small></span></label>
 </div>`;
}
function getSettings() {
  return {
    uploader: fieldValues().uploader || '',
    copies: $('#copies').checked,
    extended: $('#extended').checked,
  };
}
function help() {
  openBox(
    '使用帮助',
    `<section><h3>1　选择或拖入</h3><p>把 PDF、JPG、PNG、BMP、WebP 或 TIFF 拖进窗口，或按 Ctrl + O 选择发票。支持多选和文件夹，无需 CSV 或改名。同一文件只保留一份。</p></section><section><h3>2　一键识别</h3><p>电子发票先读取 PDF 文本，图片和扫描件使用内置中文 OCR。结果自动保存在票夹里。图片、缺失字段及异常项需要打开原件核对。</p></section><section><h3>3　核对与导出</h3><p>点击一行修改字段。核对后勾选要导出的记录，点击「导出所选」。每次创建独立文件夹。默认保存到「下载」，该位置不可写时会提示改用本地目录。重复票号不能在同一批中导出。</p></section><section><h3>本地处理</h3><p>文件夹会读取子目录。单文件不超过 100 MB，每份最多 50 页，建议每张发票单独保存。本工具不验证发票真伪。</p></section>`,
    btn('cancel', '知道了', '', 'primary'),
    'guide',
  );
}
async function viewDetail(id,continuing=false) {
  if (state.busy) return;
  if(!continuing){
    const ids=state.filtered.filter(r=>!state.picked.has(id)||state.picked.has(r.id)).map(r=>r.id);
    queue=ids.includes(id)&&state.view!=='archive'?await api.review('queue',{ids}):[id];
    if(!queue.includes(id))queue=[id];
  }
  position=queue.indexOf(id);
  const r = await api.detail(id);
  review = r;
  dirty = false;
  zoom = 1;
  pageNo = 0;
  previewCount = r.pages;
  const f = r.fields;
  const status = r.state,
    hideRead = status === 'ready' || status === 'review';
  const issues = [...r.issues];
  if(!f.paid || !f.paid_date) issues.push('付款信息未填全，导出时相应栏留空');
  if(Object.values(r.sources).includes('legacy'))issues.push('历史记录缺少部分来源');
  if (f.number && state.rows.some((o) => o.id !== id && !o.archived && o.fields.number === f.number))
    issues.push('票夹中还有相同票号，请留意重复报销');
  const severity=i=>/缺少(?!部分来源)|不等于|失败|格式错误|丢失/.test(i)?'阻断':/未填全|历史记录|相同票号/.test(i)?'提醒':'待核对';
  modal.className = 'reviewer';
  modal.setAttribute('aria-label', '核对发票');
  modal.innerHTML = `<div class="dialoghead"><div class="row"><h2 class="truncate" title="${esc(r.name)}">${esc(r.name)}</h2><span class="chip ${status}">${statusNames[status]}</span><span class="dim">${position+1} / ${queue.length}　待核对 ${state.rows.filter(x=>queue.includes(x.id)&&x.state==='review').length}</span></div>${ib('cancel', '关闭', 'X')}</div>
 <div class="reviewbody"><div class="docpane"><div class="doctools"><div class="toolset">${ib('pageBack', '上一页', 'ChevronLeft')}<span id="docPage">1 / ${r.pages}</span>${ib('pageNext', '下一页', 'ChevronRight')}</div><div class="toolset">${ib('zoomOut', '缩小', 'Minus')}${btn('zoomReset', '100%', '', 'small ghost', 'id="scale" title="适应宽度"')}${ib('zoomIn', '放大', 'Plus')}${ib('rotate', '顺时针旋转', 'RotateCw')}</div></div><div class="docimg" id="docimg"><b>正在加载原件…</b></div></div>
 <div class="editpane"><h3>发票详情<span class="dim">${esc(r.method || '尚未识别')}${r.duration ? ' · ' + (r.duration / 1000).toFixed(2) + ' 秒' : ''}</span></h3>
 ${issues.length ? `<div class="hint ${status === 'failed' ? 'error' : 'warn'}">${issues.map((i) => `<p data-level="${severity(i)}">${icon(severity(i)==='提醒'?'CircleHelp':'TriangleAlert')} ${severity(i)} · ${esc(i)}</p>`).join('')}</div>` : ''}
 <div id="evidence" hidden></div><div class="form">${entry('number', '发票号码', f.number, 'text', true)}${entry('date', '开票日期', f.date, 'date')}${entry('amount', '价税合计（元）', f.amount)}${entry('seller', '销售方', f.seller, 'text', true)}${entry('buyer', '购买方', f.buyer, 'text', true)}${entry('purpose', '用途', f.purpose, 'text', true)}${entry('type', '发票类型', f.type, 'text', true)}${entry('net', '不含税金额', f.net)}${entry('tax', '税额', f.tax)}${entry('uploader', '上传人', f.uploader, 'text', true, prefs.uploader || '可选')}${entry('paid_date', '付款日期', f.paid_date, 'date')}${entry('paid', '实付款（元）', f.paid, 'text', false, '可选，按实际支付填写')}<label class="field full">备注<textarea data-field="remarks" maxlength="1600">${esc(f.remarks)}</textarea></label></div>
 ${r.raw ? `<details><summary>查看识别原文</summary><pre>${esc(r.raw)}</pre></details>` : ''}</div></div>
 <div class="dialogfoot">${!r.archived ? btn('repeat',hideRead?'重新识别':'开始识别','RefreshCcw','small ghost') + btn('draft','保存草稿','','small') + btn('discard','放弃草稿','','small') : ''}
 <span class="sub" id="draftState">${r.hasDraft?'已恢复草稿':r.reviewed?'已人工确认':''}</span>
 <div class="sub formerror" role="alert"></div>${!r.archived ? btn('prior','上一张','','small',disabled(!position))+btn('skip','跳过','','small')+btn('save',position+1===queue.length?'保存并确认':'确认并下一张','Check','primary') : btn('restoreOne','恢复到票夹','ArchiveRestore','primary')}</div>`;
  setupFields();
  if (r.archived) $('.editpane [data-field]').forEach((e) => (e.disabled = true));
  if (!modal.open) modal.showModal();
  await loadImage(0);
}
let angle = 0;
async function loadImage(page) {
  const ticket = ++previewSeq;
  const target = $('#docimg');
  boxes={};
  target.innerHTML = '<b>正在载入原件…</b>';
  angle = 0;
  try {
    const r = await api.preview(review.id, page);
    if (previewSeq !== ticket || !review) return;
    previewCount = r.count;
    pageNo = page;
    $('#docPage').textContent = `${page + 1} / ${r.count}`;
    target.innerHTML = '<div id="paper"><img id="sheet" alt="票据原件预览" draggable="false" data-action="toggleZoom"><i hidden id="highlight"></i></div>';
    boxes=r.boxes||{};
    $('#sheet').onload=()=>{applyZoom(zoom);drawMarker();};
    $('#sheet').src = r.image;
    applyZoom(1);
    $('[data-action=pageBack]').disabled = page <= 0;
    $('[data-action=pageNext]').disabled = page >= r.count - 1;
  } catch (e) {
    if (previewSeq === ticket)
      target.innerHTML = `<span class="hint error">原件预览失败。${esc(e.message)}</span>`;
  }
}
function applyZoom(value) {
  const sheet = $('#sheet');
  if (!sheet) return;
  zoom = Math.max(0.4, Math.min(4, value));
  const paper=$('#paper');
  const rotated=angle%180!==0;
  const ratio=sheet.naturalWidth?sheet.naturalHeight/sheet.naturalWidth:1;
  const w=($('#docimg').clientWidth-40)*zoom/(rotated?ratio:1);
  paper.style.width=w+'px';
  paper.style.margin=rotated?((w-w*ratio)/2)+'px '+((w*ratio-w)/2)+'px':'0';
  paper.style.transform='rotate('+angle+'deg)';
  sheet.style.cursor = zoom > 1 ? 'zoom-out' : 'zoom-in';
  $('#scale').textContent = Math.round(zoom * 100) + '%';
}
async function showExport() {
  const rows = state.selected;
  if (!rows.length) return;
  const pending = rows.find((r) => r.state !== 'ready');
  if (pending) {
    const pendingRead = rows.some((r) => ['pending', 'failed'].includes(r.state));
    openBox(
      '导出前需要处理',
      `<div class="hint warn">所选发票中还有 ${rows.filter((r) => r.state !== 'ready').length} 张需要识别或核对。全部确认后即可导出。</div>`,
      btn('cancel', '取消') +
        btn(
          pendingRead ? 'readSelected' : 'detail',
          pendingRead ? '一键识别' : '去核对',
          pendingRead ? 'ScanLine' : 'FileSearch',
          'primary',
          `data-id="${pending.id}"`,
        ),
    );
    return;
  }
  if (new Set(rows.map((r) => r.fields.number)).size !== rows.length) {
    message('所选发票中有重复票号，每个票号只选择一份再导出。', 'warn');
    return;
  }
  if (exportOpening || modal.open || state.busy) return;
  exportOpening = true;
  const button = $('[data-action=export]');
  const original = button.innerHTML;
  button.disabled = true;
  button.innerHTML = icon('LoaderCircle', 'spin') + '检查位置…';
  try {
    const destination = await api.destination(true);
    if (
      modal.open ||
      state.busy ||
      rows.length !== state.selected.length ||
      rows.some((r, i) => r.id !== state.selected[i].id)
    )
      return;
    info.exportDir = destination.path;
    openBox(
      '导出所选发票',
      `
   <div class="batchSummary">
     <span class="batchIcon">${icon('FileCheck2')}</span>
     <div class="wide"><strong>已选 ${rows.length} 张发票</strong><span>报销顺序表.xlsx</span></div>
     <div class="batchSum"><span>价税合计</span><strong class="numeric">${fmt(total(rows))}</strong></div>
   </div>
   <div class="field full destField"><label for="dest">导出位置</label>
     <div class="row exportPath">${icon('FolderOpen')}<textarea id="dest" rows="1" spellcheck="false" readonly aria-describedby="destNotice"></textarea>${btn('location', '更改', '', 'small')}</div>
     <p id="destNotice" role="status"></p>
   </div>
   ${settings(true)}`,
      `<div id="writing" class="row left" hidden role="status">${icon('LoaderCircle', 'spin')}<span id="exportStatus"></span><span id="elapsed" class="numeric"></span></div>` +
        btn('cancel', '取消') +
        btn('write', '确认导出', 'Download', 'primary'),
      'exportDialog',
    );
    displayDestination(destination);
    $('[data-action=write]').focus({ preventScroll: true });
  } finally {
    exportOpening = false;
    button.innerHTML = original;
    button.disabled = false;
  }
}
let exportOpening = false;
function displayDestination(dest) {
  info.exportDir = dest.path;
  const node = $('#dest');
  node.value = node.title = dest.path;
  node.style.height = 'auto';
  node.style.height = Math.min(node.scrollHeight, 75) + 'px';
  const note = $('#destNotice');
  note.className = dest.fallback ? 'fallbackNote' : 'sub';
  note.innerHTML = dest.fallback
    ? icon('CircleAlert') + '下载目录不可写，已选用本地「票笺导出」，可更改。'
    : '每次新建一个文件夹，保留原件和历史导出。';
  $('.formerror').textContent = '';
}
function showExportResult(r, opts) {
  const files = [['FileText', '报销顺序表', opts.extended ? 'Excel · 9 列' : 'Excel · 7 列']];
  if (opts.copies)
    files.push(['Files', '发票副本', `${r.count} 份 · 按月归档`], ['ListFilter', '汇总清单', 'summary.csv']);
  openBox(
    '导出完成',
    `<div class="exportdone">
  <div class="successMark">${icon('Check')}</div>
  <h2>已导出 ${r.count} 张发票</h2>
  <p>价税合计 <strong class="numeric">${fmt(r.total)}</strong></p>
  <div class="resultFiles">${files.map(([glyph, title, detail]) => `<div>${icon(glyph)}<b>${title}</b><span>${detail}</span></div>`).join('')}</div>
  <div class="resultPath">${icon('FolderOpen')}<div class="pathText">${esc(r.path)}</div></div>
 </div>`,
    btn('cancel', '完成', '', 'ghost left') +
      btn('showBook', '打开表格', 'FileText', '', `data-id="${r.id}"`) +
      btn('showBatch', '打开文件夹', 'FolderOpen', 'primary', `data-id="${r.id}"`),
    'exportResult',
  );
}
async function writeFiles() {
  if (state.busy) return;
  const opts = getSettings(),
    ids = state.selected.map((r) => r.id),
    started = Date.now();
  const controls = $$('dialog button,dialog input');
  const writing = $('#writing'),
    elapsed = $('#elapsed'),
    writeButton = $('[data-action=write]');
  $('.formerror').textContent = '';
  busy(true);
  controls.forEach((e) => (e.disabled = true));
  writing.hidden = false;
  $('#exportStatus').textContent = '准备导出…';
  writeButton.textContent = '正在导出';
  modal.setAttribute('aria-busy', 'true');
  const timer = setInterval(() => {
    elapsed.textContent = Math.floor((Date.now() - started) / 1000) + ' 秒';
  }, 1000);
  let result;
  try {
    result = await api.export(ids, opts);
  } catch (error) {
    onError(error);
    $('.formerror').scrollIntoView({ block: 'nearest' });
    return;
  } finally {
    clearInterval(timer);
    writing.hidden = true;
    elapsed.textContent = '';
    modal.removeAttribute('aria-busy');
    controls.forEach((e) => (e.disabled = false));
    writeButton.innerHTML = icon('Download') + '确认导出';
    busy(false);
  }
  state.picked.clear();
  message('');
  showExportResult(result, opts);
  try {
    await refresh();
  } catch {
    onError(new Error('文件已保存。票夹列表刷新失败，重新打开应用即可查看记录。'));
  }
}
async function archive(ids, archive) {
  await api.archive(ids, archive);
  state.picked.clear();
  await refresh();
  message(
    archive ? `已将 ${ids.length} 张发票移入回收站，原件未删除。` : `已恢复 ${ids.length} 张发票。`,
    '',
    btn(archive ? 'goArchive' : 'home', archive ? '查看回收站' : '查看发票', '', 'small'),
  );
}
async function handle(el) {
  const action = el.dataset.action,
    id = Number(el.dataset.id);
  switch (action) {
    case 'view':
      switchView(el.dataset.view);
      break;
    case 'home':
      switchView('all');
      break;
    case 'goArchive':
      switchView('archive');
      break;
    case 'tab':
      state.tab = el.dataset.view;
      state.page = 1;
      state.picked.clear();
      $('#grid').scrollTop = 0;
      render();
      break;
    case 'minimize':
    case 'maximize':
    case 'close':
      await api[action]();
      break;
    case 'pick':
    case 'folder':
      await bring(action);
      break;
    case 'refresh':
      info = await api.info();
      await refresh();
      message('');
      break;
    case 'settings':
      showSettings();
      break;
    case 'savePrefs':
      ThemeManager.commit();
      prefs = getSettings();
      persist();
      dismiss(true);
      toast('偏好设置已保存');
      break;
    case 'help':
      help();
      break;
    case 'readSelected':
      dismiss(true);
    case 'read':
      await recognize(state.toRead);
      break;
    case 'prefTab': return prefTab(id);
    case 'defaultTheme': return ThemeManager.reset();
    case 'repeat': return moveReview(0,'repeat');
    case 'draft': await flushDraft(); return toast('草稿已保存');
    case 'discard': if(confirm('放弃未确认的修改？'))await moveReview(0,'discard'); return;
    case 'prior': return moveReview(-1);
    case 'skip': return moveReview(1);
    case 'locate': return locate(id);
    case 'adopt': return changeField(evidenceKey,'set',review.candidates[evidenceKey][id].value);
    case 'clearField': return changeField(evidenceKey,'clear');
    case 'resetField': return changeField(evidenceKey,'reset',review.automatic[evidenceKey]);
    case 'stop':
      await api.stop();
      el.disabled = true;
      el.textContent = '正在停止';
      break;
    case 'dismiss':
      message('');
      break;
    case 'filters':
      showFilters();
      break;
    case 'apply': {
      const f = fieldValues();
      if (f.from && f.to && f.from > f.to) throw Error('起始日期不能晚于截止日期');
      state.filter = f;
      state.page = 1;
      dismiss(true);
      render();
      break;
    }
    case 'reset':
      state.filter = defaultFilter();
      state.q = '';
      $('#search').value = '';
      state.page = 1;
      if (modal.open) dismiss(true);
      render();
      break;
    case 'none':
      state.picked.clear();
      render();
      break;
    case 'prev':
    case 'next':
      state.page += action === 'next' ? 1 : -1;
      $('#grid').scrollTop = 0;
      render();
      break;
    case 'archive':
    case 'restore':
      await archive([...state.picked], action === 'archive');
      break;
    case 'restoreOne': {
      const i = review.id;
      dismiss(true);
      await archive([i], false);
      break;
    }
    case 'cancel':
      if(review)return moveReview(0,'close');
      dismiss();
      break;
    case 'detail':
      await viewDetail(id);
      break;
    case 'save':
      await moveReview(1,'confirm');
      break;
    case 'pageBack':
    case 'pageNext':
      await loadImage(Math.min(previewCount - 1, Math.max(0, pageNo + (action === 'pageBack' ? -1 : 1))));
      break;
    case 'zoomReset':
      applyZoom(1);
      break;
    case 'zoomIn':
      applyZoom(zoom + 0.25);
      break;
    case 'zoomOut':
      applyZoom(zoom - 0.25);
      break;
    case 'toggleZoom':
      applyZoom(zoom > 1 ? 1 : 1.85);
      break;
    case 'rotate':
      angle = (angle + 90) % 360;
      applyZoom(zoom);
      break;
    case 'export':
      await showExport();
      break;
    case 'location': {
      const dest = await api.destination(false);
      if (!dest || !$('#dest')) break;
      displayDestination(dest);
      break;
    }
    case 'write':
      await writeFiles();
      break;
    case 'showBatch':
    case 'showBook':
      await api.reveal(id, action === 'showBook');
      break;
  }
}
document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-action]');
  if (el) return guard(() => handle(el));
  const tr = e.target.closest('tr.item');
  if (!tr) return;
  if (e.target.closest('td:first-child')) {
    if (e.target.tagName !== 'INPUT' && !state.busy) tr.querySelector('input').click();
    return;
  }
  guard(() => viewDetail(Number(tr.dataset.id)));
});
document.addEventListener('change', (e) => {
  if (e.target.id === 'checkAll') {
    state.picked = new Set(e.target.checked ? state.filtered.map((r) => r.id) : []);
    render();
  } else if (e.target.matches('.choose')) {
    const id = Number(e.target.closest('tr').dataset.id);
    if (e.target.checked) state.picked.add(id);
    else state.picked.delete(id);
    render();
  }
});
$('#search').addEventListener('input', (e) => {
  state.q = e.target.value;
  state.page = 1;
  render();
});
modal.addEventListener('wheel',e=>{
  if(e.ctrlKey&&e.target.closest('#docimg')){
    e.preventDefault();applyZoom(zoom+(e.deltaY<0?.15:-.15));
  }
},{passive:false});
document.addEventListener('keydown', (e) => {
  if (modal.open) {
    if(!review||review.archived||e.isComposing||e.repeat)return;
    const key=e.key.toLowerCase();
    if(e.ctrlKey&&(key==='s'||key==='enter')){
      e.preventDefault();
      guard(()=>key==='s'?flushDraft():moveReview(1,'confirm'));
    }else if(e.altKey&&['ArrowLeft','ArrowRight'].includes(e.key)){
      e.preventDefault();
      const delta=e.key==='ArrowLeft'?-1:1;
      if(queue[position+delta])guard(()=>moveReview(delta));
    }
    return;
  }
  if (e.ctrlKey) {
    switch (e.key.toLowerCase()) {
      case 'k':
        e.preventDefault();
        $('#search').focus();
        break;
      case 'o':
        e.preventDefault();
        guard(() => bring('pick'));
        break;
      case 'e':
        e.preventDefault();
        if (state.view !== 'archive' && !state.busy) guard(showExport);
        break;
    }
  }
  if (e.key === 'Enter' && e.target.matches('tr.item')) guard(() => viewDetail(Number(e.target.dataset.id)));
});
let depth = 0;
document.addEventListener('dragenter', (e) => {
  e.preventDefault();
  if (!modal.open && !state.busy && e.dataTransfer.types.includes('Files')) {
    depth++;
    $('#drag').hidden = false;
  }
});
document.addEventListener('dragover', (e) => {
  e.preventDefault();
  e.dataTransfer.dropEffect = state.busy || modal.open ? 'none' : 'copy';
});
document.addEventListener('dragleave', (e) => {
  e.preventDefault();
  if (--depth <= 0) {
    depth = 0;
    $('#drag').hidden = true;
  }
});
document.addEventListener('drop', (e) => {
  e.preventDefault();
  depth = 0;
  $('#drag').hidden = true;
  const files = Array.from(e.dataTransfer.files);
  if (files.length) guard(() => bring('drop', files));
});
window.addEventListener('blur', () => {
  depth = 0;
  $('#drag').hidden = true;
});
ThemeManager.subscribe(updateTheme);
updateTheme(ThemeManager.getCurrent());
render();
guard(async () => {
  info = await api.info();
  if (info.portable) $('.brand span').textContent = '便携版';
  await refresh();
  if (info.limited) message('当前程序所在目录限制了导出权限。请从发行页重新下载，在普通目录安装或解压。', 'warn');
});
