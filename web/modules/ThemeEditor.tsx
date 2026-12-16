import {useEffect, useMemo, useRef, useState, type CSSProperties} from 'react';
import {DEFAULT_ID, resolvedPalette, schema, themeTokens, THEME_LIMIT, validateTheme,
  type Entry, type Field, type Issue, type Mode, type Resolved, type Section, type State, type Theme} from '../../desktop/theme-engine.mjs';
import {dataTokens, themes} from '../theme-store';
import {ThemeMode} from '../theme';

const sections = [
  ['library','主题库'], ['base','基础配色'], ['control','控件配色'], ['status','状态颜色'],
  ['typography','字体排版'], ['geometry','几何形状'], ['texture','背景纹理'],
  ['density','界面密度'], ['motion','动画效果'], ['decoration','装饰元素'],
] as const;
type Tab = (typeof sections)[number][0];
type Draft = {id?: string; theme: Theme};
const metaFields = schema.properties.meta.properties;
const paletteFields = schema.$defs.palette.properties;
const colorGroups = {
  base: ['background','panel','text','secondary','accent','border'],
  control: ['command','commandText','commandBorder','commandHover','controlBorder','hover','quiet','selected','selectedText','focus'],
  status: ['success','successBackground','warning','warningBackground','error','errorBackground'],
};
const names: Record<string,string> = {
  system: '系统', saira: 'Saira', mono: '等宽', yahei: '微软雅黑', pingfang: '苹方', noto: 'Noto Sans CJK',
  'bottom-right': '右下', 'bottom-left': '左下', 'top-right': '右上', 'top-left': '左上',
  none: '无', solid: '纯色', hatch: '斜纹', grid: '网格', dots: '点阵',
  compact: '紧凑', standard: '标准', comfortable: '宽松', mechanical: '机械', snap: '快速收束', linear: '线性',
  tint: '变色', wipe: '擦入', slashes: '双斜线', plain: '普通', record: 'No. 编号', bar: '竖线', dash: '短横线',
};
const paneName = (mode: Resolved) => mode === 'light' ? '日间' : '夜间';
const fileName = (name: string) => name.replace(/[<>:"/\\|?*]+/g, '_') + '.json';
const sectionFor = (issue: Issue): Tab => {
  const [group,, key] = issue.field.split('.');
  if (group === 'palettes') return key && colorGroups.status.includes(key) ? 'status' :
    key && colorGroups.control.includes(key) ? 'control' : 'base';
  return sections.some(([name]) => name === group) ? group as Tab : 'library';
};

function issueText(issue: Issue) {
  const [group, second, key] = issue.field.split('.');
  const color = group === 'palettes';
  const properties = schema.properties as Record<string, {properties?: Record<string, Field>; title?: string}>;
  const label = color ? (paletteFields[key]?.title ?? '配色') :
    properties[group]?.properties?.[second]?.title ?? properties[group]?.title ?? '主题';
  const prefix = color && (second === 'light' || second === 'dark') ? paneName(second) + ' · ' : '';
  return prefix + label + (issue.rule === 'contrast'
    ? '与' + (paletteFields[issue.against ?? '']?.title ?? '背景') + '的对比度至少为 ' + issue.minimum + ':1'
    : '的值不符合主题格式');
}

function EditorField({field, value, reset, change}: {
  field: Field; value: string | number; reset: () => void; change: (next: string | number) => void;
}) {
  const numeric = field.type !== 'string';
  return <div className="theme-field">
    <label>{field.title}
      {field.enum ? <select value={value} onChange={e => change(e.target.value)}>
        {field.enum.map(option => <option key={option} value={option}>{names[option] ?? option}</option>)}
      </select> : <input type={numeric ? 'number' : 'text'} value={value} min={field.minimum} max={field.maximum}
        step={field.type === 'number' ? '0.01' : 1} onChange={e => change(numeric && e.target.value !== '' ? +e.target.value : e.target.value)}/>}
    </label>
    {numeric && <input type="range" aria-label={field.title + '滑块'} min={field.minimum} max={field.maximum}
      step={field.type === 'number' ? '0.01' : 1} value={value === '' ? field.default : value}
      onChange={e => change(+e.target.value)}/>}
    <button type="button" aria-label={'重置' + field.title} onClick={reset}>重置</button>
  </div>;
}

function ThemeSample({theme, mode, hidden}: {theme: Theme; mode: Resolved; hidden: boolean}) {
  const tokens = themeTokens(theme, mode);
  const styles = Object.fromEntries(Object.entries(tokens).map(([key,value]) => ['--custom-' + key,value])) as CSSProperties;
  return <aside hidden={hidden} className="theme-sample" aria-label="实时预览" data-theme={mode}
    {...dataTokens(tokens)} style={styles}>
    <header className="command-bar"><h3><span className="theme-kicker" aria-hidden="true">WORKBENCH</span>票据核验</h3>
      <button type="button" aria-pressed="true">订单</button></header>
    <div className="theme-sample-body">
      <h4 className="pane-title">核验字段</h4>
      <label>实付款 <input readOnly value="¥ 128.00" className="numeric"/></label>
      <div className="row"><button type="button" className="primary">确认</button><button type="button">取消</button></div>
      <table><thead><tr><th>附件</th><th>状态</th></tr></thead><tbody>
        <tr><td><span className="theme-record-number">01</span> 样例订单.pdf</td><td>已匹配</td></tr>
        <tr><td><span className="theme-record-number">02</span> 样例付款截图.png</td><td>待核验</td></tr>
      </tbody></table>
      <p className="success">已保存字段修正</p><p className="warning">请核对支付日期</p><p className="error">原件暂时无法读取</p>
    </div>
  </aside>;
}

export function ThemeEditor({initial, close}: {initial: State; close: () => void}) {
  const [library, setLibrary] = useState<Entry[]>([]);
  const initialDraft = {id: initial.activeId, theme: initial.theme};
  const [timeline, setTimeline] = useState({drafts: [initialDraft] as Draft[], index: 0, baseline: initialDraft as Draft});
  const [mode, setMode] = useState<Mode>(initial.choice);
  const [palette, setPalette] = useState<Resolved>(initial.resolved);
  const [tab, setTab] = useState<Tab>('library');
  const [windowPreview, setWindowPreview] = useState(false);
  const [hide, setHide] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [sample, setSample] = useState(initial.theme);
  const [systemDark, setSystemDark] = useState(() => matchMedia('(prefers-color-scheme: dark)').matches);
  const libraryInput = useRef<HTMLInputElement>(null);
  const mounted = useRef(true);
  const draft = timeline.drafts[timeline.index];
  const baseline = timeline.baseline;
  const entry = library.find(item => item.id === draft.id);
  const dirty = !draft.id || JSON.stringify(draft.theme) !== JSON.stringify(entry?.theme);
  const checked = useMemo(() => validateTheme(draft.theme), [draft.theme]);
  const refresh = () => themes.listThemes().then(list => { if (mounted.current) setLibrary(list); });

  useEffect(() => {
    mounted.current = true;
    void refresh().catch(() => { if (mounted.current) setMessage('无法读取主题库'); });
    const media = matchMedia('(prefers-color-scheme: dark)');
    const changed = ({matches}: MediaQueryListEvent) => setSystemDark(matches);
    media.addEventListener('change', changed);
    return () => {
      mounted.current = false;
      media.removeEventListener('change', changed);
      void themes.cancelThemePreview().catch(() => {});
    };
  }, []);

  useEffect(() => {
    if (checked.theme) setSample(checked.theme);
  }, [checked.theme]);

  useEffect(() => {
    if (!windowPreview || !checked.theme) return;
    const theme = checked.theme;
    const timer = window.setTimeout(() => {
      void themes.previewTheme(theme, mode).catch(() => { if (mounted.current) setMessage('无法启动全窗口预览'); });
    }, 90);
    return () => window.clearTimeout(timer);
  }, [checked.theme, windowPreview, mode]);

  useEffect(() => {
    if (mode !== 'system') setPalette(mode);
    else setPalette(systemDark ? 'dark' : 'light');
  }, [mode, systemDark]);

  function select(item: Draft) { setTimeline({drafts: [item], index: 0, baseline: item}); }
  function record(item: Draft) {
    setTimeline(old => {
      const drafts = [...old.drafts.slice(Math.max(0, old.index - 78), old.index + 1), item];
      return {...old, drafts, index: drafts.length - 1};
    });
  }
  function patch(theme: Theme) { record({...draft, theme}); }
  function step(delta: number) {
    setTimeline(old => ({...old, index: Math.max(0, Math.min(old.drafts.length - 1, old.index + delta))}));
  }
  function setColor(key: string, value?: string) {
    const next = {...draft.theme.palettes[palette]};
    if (value === undefined) delete next[key];
    else next[key] = value;
    patch({...draft.theme, palettes: {...draft.theme.palettes, [palette]: next}});
  }
  async function perform(work: () => Promise<void>) {
    setBusy(true);
    setMessage('');
    try { await work(); }
    catch (error) {
      if (mounted.current) setMessage((error as Error).message.replace(/^Error invoking remote method '[^']+': Error: /, ''));
    } finally { if (mounted.current) setBusy(false); }
  }
  async function saveCopy(apply: boolean) {
    if (!checked.theme) return;
    let id = draft.id;
    if (dirty || !entry || !apply) {
      const target = checked.theme;
      const copy = !apply || !entry || entry.builtIn;
      const title = copy && entry && target.meta.name === entry.theme.meta.name ? target.meta.name.slice(0, 57) + ' 副本' : target.meta.name;
      const data = {...target, meta: {...target.meta, name: title}};
      id = await themes.saveTheme(data, copy ? undefined : id);
      if (!apply) {
        await refresh();
        select({id, theme: data});
        setTab('library');
        setMessage('已保存用户主题');
      }
    }
    if (apply && id) { await themes.applyTheme(id, mode); close(); }
  }
  async function exportFile() {
    const source = await themes.exportTheme(draft.theme);
    const url = URL.createObjectURL(new Blob([source], {type: 'application/json'}));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = fileName(draft.theme.meta.name);
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const modeSelect = (next: Mode) => setMode(next);
  const libraryPanel = <div className="theme-library-panel">
    <label>当前编辑主题 <select aria-label="当前编辑主题" value={draft.id ?? ''} onChange={event => {
      const chosen = library.find(item => item.id === event.target.value);
      if (chosen) select(chosen);
    }}>
      {!draft.id && <option value="">导入的草稿</option>}
      {library.map(item => <option key={item.id} value={item.id}>{item.theme.meta.name}{item.builtIn ? '（内置）' : ''}</option>)}
    </select></label>
    {entry?.builtIn && <p>编辑后应用将创建用户主题。</p>}
    <div className="row">
      <button type="button" disabled={!checked.theme} onClick={() => void perform(() => saveCopy(false))}>复制主题</button>
      <button type="button" disabled={!entry || entry.builtIn} onClick={() => libraryInput.current?.focus()}>重命名</button>
      <button type="button" disabled={!entry || entry.builtIn} onClick={() => {
        if (!entry || !window.confirm('删除主题「' + entry.theme.meta.name + '」？')) return;
        void perform(async () => {
          await themes.cancelThemePreview();
          const next = await themes.deleteTheme(entry.id);
          await refresh();
          setWindowPreview(false);
          select({id: next.activeId, theme: next.theme});
        });
      }}>删除主题</button>
    </div>
    {entry && !entry.builtIn && <button type="button" disabled={!checked.theme || !dirty}
      onClick={() => void perform(async () => {
        if (!checked.theme) return;
        await themes.saveTheme(checked.theme, entry.id);
        await refresh();
        select({id: entry.id, theme: checked.theme});
        setMessage('已保存主题更改');
      })}>保存更改</button>}
    {Object.entries(metaFields).map(([key, field]) => {
      const name = key as keyof Theme['meta'];
      return <label key={key}>{field.title}<input ref={key === 'name' ? libraryInput : undefined} value={draft.theme.meta[name]}
        onChange={event => patch({...draft.theme, meta: {...draft.theme.meta, [name]: event.target.value}})}/></label>;
    })}
  </div>;
  const swatches = tab === 'base' || tab === 'control' || tab === 'status' ? <div className="theme-colors">
    <label>编辑色板 <select aria-label="编辑色板" value={palette} onChange={event => setPalette(event.target.value as Resolved)}>
      <option value="light">日间</option><option value="dark">夜间</option>
    </select></label>
    {colorGroups[tab].map(key => {
      const title = paletteFields[key].title;
      const original = draft.theme.palettes[palette][key];
      const value = original ?? resolvedPalette(sample.palettes[palette], palette)[key];
      const swatch = /^#[0-9a-f]{6}$/i.test(value) ? value : '#000000';
      return <div key={key} className="theme-field">
        <label>{title}<input aria-invalid={checked.issues.some(issue => issue.field === 'palettes.' + palette + '.' + key)}
          spellCheck={false} value={value} onChange={event => setColor(key, event.target.value)}/></label>
        <input type="color" aria-label={title + '取色器'} value={swatch} onChange={event => setColor(key, event.target.value)}/>
        <button type="button" aria-label={'重置' + title} onClick={() => setColor(key, baseline.theme.palettes[palette][key])}>重置</button>
      </div>;
    })}
  </div> : null;
  const group = !swatches && tab !== 'library' && tab !== 'density' ? tab as Section : undefined;

  return <>
    <header className="theme-editor-heading">
      <h2 id="theme-editor-title">外观与主题</h2>
      <div className="row">
        <ThemeMode label="主题显示模式" value={mode} onChange={modeSelect} disabled={busy}/>
        <button type="button" aria-expanded={!hide} onClick={() => setHide(!hide)}>{hide ? '显示预览' : '收起预览'}</button>
      </div>
    </header>
    <div className="theme-editor-grid" data-sample-hidden={hide || undefined}>
      <nav aria-label="主题参数">{sections.map(([id,name]) =>
        <button type="button" key={id} aria-pressed={tab === id} onClick={() => setTab(id)}>{name}</button>)}</nav>
      <fieldset className="theme-fields" disabled={busy} aria-label={sections.find(([key]) => key === tab)?.[1]}>
        {tab === 'library' && libraryPanel}
        {swatches}
        {tab === 'density' && <EditorField field={schema.properties.density} value={draft.theme.density}
          change={density => patch({...draft.theme, density: String(density)})} reset={() => patch({...draft.theme, density: baseline.theme.density})}/>}
        {group && Object.entries(schema.properties[group].properties).map(([key, field]) =>
          <EditorField key={key} field={field} value={draft.theme[group][key]}
            change={value => patch({...draft.theme, [group]: {...draft.theme[group], [key]: value}})}
            reset={() => patch({...draft.theme, [group]: {...draft.theme[group], [key]: baseline.theme[group][key]}})}/>)}
        {checked.issues.length > 0 && <ul className="warning theme-issues" aria-label="主题校验问题">{checked.issues.map((issue, i) =>
          <li key={i}><button type="button" onClick={() => {
            setTab(sectionFor(issue));
            const target = issue.field.split('.')[1];
            if (target === 'light' || target === 'dark') setPalette(target);
          }}>{issueText(issue)}</button></li>)}</ul>}
      </fieldset>
      <ThemeSample theme={sample} mode={palette} hidden={hide}/>
    </div>
    <footer className="theme-editor-actions">
      <div className="row">
        <button type="button" disabled={busy || !timeline.index} onClick={() => step(-1)}>撤销</button>
        <button type="button" disabled={busy || timeline.index + 1 === timeline.drafts.length} onClick={() => step(1)}>重做</button>
        <button type="button" disabled={busy || !timeline.index} onClick={() => record(baseline)}>重置所有修改</button>
        <button type="button" disabled={busy || !library.length} onClick={() => {
          const classic = library.find(item => item.id === DEFAULT_ID);
          if (classic) {record(classic); setMode('system');}
        }}>恢复默认</button>
        <label><input type="checkbox" checked={windowPreview} disabled={busy || (!checked.theme && !windowPreview)}
          onChange={e => {
            setWindowPreview(e.target.checked);
            if (!e.target.checked) void themes.cancelThemePreview().catch(() => {});
          }}/>全窗口预览</label>
      </div>
      <div className="row">
        <label className="theme-import">导入主题<input aria-label="导入主题" type="file" accept=".json,application/json" disabled={busy} onChange={event => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = '';
          if (!file) return;
          void perform(async () => {
            if (file.size > THEME_LIMIT) throw new Error('主题文件不得超过 64 KiB');
            const theme = await themes.importTheme(await file.text());
            if (mounted.current) {record({theme}); setTab('library');}
          });
        }}/></label>
        <button type="button" disabled={busy || !checked.theme} onClick={() => void perform(exportFile)}>导出主题</button>
        <button type="button" disabled={busy || !checked.theme} onClick={() => void perform(() => saveCopy(false))}>另存为</button>
        <span className="spacer"/>
        <button type="button" disabled={busy} onClick={close}>取消</button>
        <button type="button" className="primary" disabled={busy || !checked.theme || !library.length}
          onClick={() => void perform(() => saveCopy(true))}>应用</button>
      </div>
      {message && <p className="notice" role="status">{message}</p>}
    </footer>
  </>;
}
