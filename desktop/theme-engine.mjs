import schema from './theme.schema.json' with {type: 'json'};
import standard from './Endfield-Standard-v2.json' with {type: 'json'};
import nightshift from './Endfield-Nightshift-v2.json' with {type: 'json'};
import {contrast, defaultPalettes, readAppearance} from './palette.mjs';

export {schema};
export const THEME_LIMIT = 65536;
export const LIBRARY_LIMIT = 2 * 1024 * 1024;
export const MODES = ['light', 'dark'];
export const CHOICES = ['system', ...MODES];
export const DEFAULT_ID = 'classic';
const USER_ID = /^user-[a-z0-9-]{1,48}$/;
const isRecord = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const encoder = new TextEncoder();
const HEX = /^#[0-9a-f]{6}$/i;
const props = schema.properties;
const fallback = (value, replacement) => HEX.test(value ?? '') ? value : replacement;
const mixes = (a, b, portion) => '#' + [1, 3, 5].map(i => {
  const from = parseInt(a.slice(i, i + 2), 16), to = parseInt(b.slice(i, i + 2), 16);
  return Math.round(from + (to - from) * portion).toString(16).padStart(2, '0');
}).join('');
const inkFor = color => contrast('#000000', color) >= contrast('#ffffff', color) ? '#000000' : '#ffffff';
const readable = (preferred, ink, background, threshold = 4.5) =>
  contrast(preferred, background) >= threshold ? preferred : ink;

const semantic = {
  light: {success: '#23563b', successBackground: '#e7f2e9', warning: '#875811', warningBackground: '#fff4d9', error: '#a03b30', errorBackground: '#fff0ed'},
  dark: {success: '#a9dfbb', successBackground: '#25392d', warning: '#eac579', warningBackground: '#3c311d', error: '#ec958c', errorBackground: '#392522'},
};

export function resolvedPalette(input, mode) {
  const {background, panel, text, accent, border} = input;
  const command = input.command ?? panel;
  const commandText = input.commandText ?? readable(text, inkFor(command), command);
  const selected = input.selected ?? accent;
  const nearPanel = amount => {
    const surface = mixes(panel, background, amount);
    return contrast(text, surface) >= 4.5 ? surface : panel;
  };
  const line = contrast(border, panel) >= 3 && contrast(border, background) >= 3 ? border : text;
  return {
    ...semantic[mode], secondary: text, command, commandText, controlBorder: line,
    commandBorder: readable(line, commandText, command, 3),
    commandHover: readable(mixes(command, commandText, .16), command, commandText),
    hover: nearPanel(.55), quiet: nearPanel(.25), selected,
    selectedText: inkFor(selected), focus: text,
    ...input,
  };
}

function check(node, value, location, issues) {
  if (node.$ref) node = schema.$defs.palette;
  if (node.type === 'object') {
    if (!isRecord(value)) { issues.push({field: location, rule: 'object'}); return; }
    for (const key of Object.keys(value)) {
      if (!Object.hasOwn(node.properties, key)) issues.push({field: location || 'theme', rule: 'unknown'});
    }
    for (const [key, child] of Object.entries(node.properties)) {
      const field = location ? location + '.' + key : key;
      if (Object.hasOwn(value, key)) check(child, value[key], field, issues);
      else if (node.required?.includes(key)) issues.push({field, rule: 'required'});
    }
    return;
  }
  const valid = node.const !== undefined ? value === node.const :
    node.type === 'string' ? typeof value === 'string' && (!node.enum || node.enum.includes(value)) &&
      (!node.minLength || value.trim().length >= node.minLength) && (!node.maxLength || value.length <= node.maxLength) &&
      (!node.pattern || new RegExp(node.pattern, 'i').test(value)) :
      Number.isFinite(value) && (node.type !== 'integer' || Number.isInteger(value)) &&
      value >= node.minimum && value <= node.maximum;
  if (!valid) issues.push({field: location, rule: 'value'});
}

function normalize(node, value) {
  if (node.$ref) node = schema.$defs.palette;
  if (node.type !== 'object') {
    const result = value ?? node.default;
    return typeof result === 'string' && HEX.test(result) && node.pattern === schema.$defs.palette.properties.background.pattern ?
      result.toLowerCase() : result;
  }
  const entries = Object.entries(node.properties).map(([key, child]) => [key, normalize(child, value?.[key])]);
  return Object.fromEntries(entries.filter(([, value]) => value !== undefined));
}

export function validateTheme(value) {
  const issues = [];
  let serialized;
  try { serialized = JSON.stringify(value); } catch { return {issues: [{field: 'theme', rule: 'format'}]}; }
  if (!serialized || encoder.encode(serialized).length > THEME_LIMIT) return {issues: [{field: 'theme', rule: 'size'}]};
  check(schema, value, '', issues);
  if (issues.length) return {issues};
  const theme = normalize(schema, value);
  for (const mode of MODES) {
    const palette = resolvedPalette(theme.palettes[mode], mode);
    const verify = (field, surfaces, minimum) => {
      for (const surface of surfaces) {
        if (contrast(palette[field], palette[surface]) < minimum) {
          issues.push({field: 'palettes.' + mode + '.' + field, against: surface, rule: 'contrast', minimum});
        }
      }
    };
    verify('text', ['background', 'panel', 'hover', 'quiet'], 4.5);
    verify('secondary', ['background', 'panel'], 4.5);
    verify('commandText', ['command', 'commandHover'], 4.5);
    verify('selectedText', ['selected'], 4.5);
    for (const status of ['success', 'warning', 'error']) verify(status, [status + 'Background'], 4.5);
    verify('controlBorder', ['background', 'panel'], 3);
    verify('commandBorder', ['command'], 3);
    verify('focus', ['background', 'panel'], 3);
  }
  return issues.length ? {issues} : {theme, issues};
}

function requireTheme(value) {
  const {theme} = validateTheme(value);
  if (!theme) throw new Error('无效的主题，请检查字段和对比度');
  return theme;
}

const classic = {
  version: 2, meta: {name: 'Classic', description: '原有票据工作台配色。'},
  palettes: {
    light: {...defaultPalettes.light, border: '#d9d9d6', controlBorder: '#787873',
      command: '#d6d1c5', commandText: '#161616', commandBorder: '#71716e', commandHover: '#c8c2b4',
      secondary: '#5c5c5c', quiet: '#dedad0', hover: '#e2e0d8', selectedText: '#161616'},
    dark: {...defaultPalettes.dark, border: '#414141', controlBorder: '#808080', command: '#282a24',
      commandText: '#ededed', commandBorder: '#808080', commandHover: '#393b34',
      secondary: '#aaaaaa', quiet: '#34362f', hover: '#393b34', selectedText: '#f1f0e7'},
  },
};
const builtIns = Object.freeze({
  classic: requireTheme(classic),
  'endfield-standard': requireTheme(standard),
  'endfield-nightshift': requireTheme(nightshift),
});

export function migrateTheme(input, name = '自定义配色（已迁移）') {
  const previous = readAppearance(input);
  return requireTheme({version: 2, meta: {name}, palettes: previous.palettes});
}

export function importTheme(source) {
  if (typeof source !== 'string' || encoder.encode(source).length > THEME_LIMIT) throw new Error('主题文件不得超过 64 KiB');
  let value;
  try { value = JSON.parse(source); } catch { throw new Error('主题文件不是有效的 JSON'); }
  return value?.version === 1 ? migrateTheme(value, '导入的旧版配色') : requireTheme(value);
}

export function exportTheme(theme) { return JSON.stringify(requireTheme(theme), null, 2) + '\n'; }

export function defaultLibrary() { return {version: 2, themes: {}}; }
export function defaultPreference() { return {version: 2, choice: 'system', activeId: DEFAULT_ID}; }

export function listThemes(library) {
  return [...Object.entries(builtIns).map(([id, theme]) => ({id, theme, builtIn: true})),
    ...Object.entries(library.themes).map(([id, theme]) => ({id, theme, builtIn: false}))];
}

export function findTheme(library, id) {
  if (typeof id !== 'string') return undefined;
  return (Object.hasOwn(builtIns, id) ? builtIns[id] : Object.hasOwn(library.themes, id) ? library.themes[id] : undefined);
}

export function readLibrary(data) {
  if (!isRecord(data) || data.version !== 2 || !isRecord(data.themes) ||
      Object.keys(data.themes).length > 60) throw new Error('无效的主题库');
  const themes = Object.fromEntries(Object.entries(data.themes).map(([id, theme]) => {
    if (!USER_ID.test(id)) throw new Error('无效的主题编号');
    return [id, requireTheme(theme)];
  }));
  return {version: 2, themes};
}

export function readSettings(value, library) {
  if (isRecord(value) && value.version === 2 && CHOICES.includes(value.choice) && typeof value.activeId === 'string') {
    return {library, preference: {version: 2, choice: value.choice, activeId: findTheme(library, value.activeId) ? value.activeId : DEFAULT_ID}};
  }
  const stored = readAppearance(value);
  const preference = {...defaultPreference(), choice: stored.choice};
  if (stored.color === 'custom') {
    const id = 'user-v1-migrated';
    preference.activeId = id;
    if (!Object.hasOwn(library.themes, id)) library = putTheme(library, id, migrateTheme(stored));
  }
  return {library, preference};
}

export function putTheme(library, id, theme) {
  if (!USER_ID.test(id)) throw new Error('请选择可编辑的主题');
  if (!Object.hasOwn(library.themes, id) && Object.keys(library.themes).length >= 60) throw new Error('主题库最多保存 60 个用户主题');
  const next = {version: 2, themes: {...library.themes, [id]: requireTheme(theme)}};
  if (encoder.encode(JSON.stringify(next)).length > LIBRARY_LIMIT) throw new Error('主题库容量不足');
  return next;
}

export function removeTheme(library, id) {
  if (!Object.hasOwn(library.themes, id)) throw new Error('请选择可删除的用户主题');
  const themes = {...library.themes};
  delete themes[id];
  return {version: 2, themes};
}

const fonts = {system: 'system-ui', saira: 'Saira', mono: 'Consolas, monospace',
  yahei: '"Microsoft YaHei UI"', pingfang: '"PingFang SC"', noto: '"Noto Sans CJK SC"'};
const curves = {standard: 'ease', mechanical: 'cubic-bezier(.7,0,.2,1)', snap: 'cubic-bezier(.16,1,.3,1)', linear: 'linear'};
const cuts = {
  'bottom-right': '0 0,100% 0,100% calc(100% - var(--cut)),calc(100% - var(--cut)) 100%,0 100%',
  'bottom-left': '0 0,100% 0,100% 100%,var(--cut) 100%,0 calc(100% - var(--cut))',
  'top-right': '0 0,calc(100% - var(--cut)) 0,100% var(--cut),100% 100%,0 100%',
  'top-left': 'var(--cut) 0,100% 0,100% 100%,0 100%,0 var(--cut)',
};
const density = {compact: [26, 28, 6, 8], standard: [30, 34, 8, 10], comfortable: [39, 44, 12, 14]};

export function themeTokens(theme, mode) {
  const p = resolvedPalette(theme.palettes[mode], mode);
  const {typography: t, geometry: g, texture, motion, decoration} = theme;
  const [control, row, gap, pad] = density[theme.density];
  const spacing = texture.spacing + 'px';
  const color = 'rgb(' + [1, 3, 5].map(i => parseInt(p.text.slice(i, i + 2), 16)).join(' ') + ' / ' + texture.opacity + ')';
  const line = angle => 'repeating-linear-gradient(' + angle + 'deg,' + color + ' 0 1px, transparent 1px ' + spacing + ')';
  const patterns = {
    solid: 'none', hatch: line(texture.angle), grid: line(texture.angle) + ',' + line(texture.angle + 90),
    dots: 'radial-gradient(circle at 1px 1px,' + color + ' 1px, transparent 1.5px)',
  };
  return {
    paper: p.background, panel: p.panel, ink: p.text, secondary: p.secondary, rule: p.border,
    'control-rule': p.controlBorder, 'command-rule': p.commandBorder, quiet: p.quiet, accent: p.accent,
    'accent-ink': inkFor(p.accent), selected: p.selected, 'on-accent': p.selectedText, hover: p.hover,
    command: p.command, 'command-ink': p.commandText, 'command-hover': p.commandHover,
    'focus-ring': p.focus, 'focus-outline': inkFor(p.focus),
    'success-edge': p.success, 'success-surface': p.successBackground, 'warning-edge': p.warning,
    'warning-surface': p.warningBackground, 'error-edge': p.error, 'error-surface': p.errorBackground,
    'cjk-extra': fonts[t.cjk], 'latin-font': fonts[t.latin], 'numeric-font': fonts[t.numeric],
    'type-size': t.baseSize + 'px', 'latin-width': t.latinWidth + '%', 'latin-spacing': t.letterSpacing + 'em',
    'heading-weight': String(t.headingWeight), 'body-weight': String(t.bodyWeight),
    radius: g.radius + 'px', cut: g.cut + 'px', 'cut-shape': cuts[g.cutPosition] && g.cut ? 'polygon(' + cuts[g.cutPosition] + ')' : 'none',
    'border-width': g.borderWidth + 'px', 'texture-image': patterns[texture.pattern],
    'texture-size': texture.pattern === 'dots' ? spacing + ' ' + spacing : 'auto',
    'control-height': control + 'px', 'row-height': row + 'px', gap: gap + 'px', 'body-pad': pad + 'px',
    duration: motion.duration + 'ms', easing: curves[motion.easing], 'hover-style': motion.hover,
    'heading-prefix': decoration.headingPrefix, 'number-style': decoration.numberStyle, 'section-marker': decoration.sectionMarker,
  };
}
