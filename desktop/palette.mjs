export const paletteKeys = ['background', 'panel', 'text', 'accent', 'border'];

export const defaultPalettes = {
  light: {background: '#e4e0d6', panel: '#eeebe3', text: '#161616', accent: '#c4b482', border: '#858580'},
  dark: {background: '#20211d', panel: '#282a24', text: '#ededed', accent: '#525943', border: '#808080'},
};

export function defaultAppearance(choice = 'system') {
  return {version: 1, choice, color: 'default', palettes: defaultPalettes};
}

const hex = /^#[0-9a-f]{6}$/i;
const modes = ['system', 'light', 'dark'];

function channels(color) {
  return [1, 3, 5].map(index => parseInt(color.slice(index, index + 2), 16));
}

function luminance(color) {
  const [r, g, b] = channels(color).map(value => {
    const v = value / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a, b) {
  const values = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (values[0] + 0.05) / (values[1] + 0.05);
}

function hasKeys(value, keys) {
  return value !== null && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
}

export function readAppearance(value) {
  if (modes.includes(value)) return defaultAppearance(value);
  if (!hasKeys(value, ['version', 'choice', 'color', 'palettes']) || value.version !== 1 ||
      !modes.includes(value.choice) || !['default', 'custom'].includes(value.color) ||
      !hasKeys(value.palettes, ['light', 'dark'])) throw new Error('format');

  const palettes = {};
  for (const mode of ['light', 'dark']) {
    const palette = value.palettes[mode];
    if (!hasKeys(palette, paletteKeys) || !paletteKeys.every(key => typeof palette[key] === 'string' && hex.test(palette[key]))) {
      throw new Error('format');
    }
    if (contrast(palette.text, palette.background) < 4.5 || contrast(palette.text, palette.panel) < 4.5) {
      throw new Error('contrast');
    }
    palettes[mode] = Object.fromEntries(paletteKeys.map(key => [key, palette[key].toLowerCase()]));
  }
  return {version: 1, choice: value.choice, color: value.color, palettes};
}

const bestText = color => contrast('#000000', color) >= contrast('#ffffff', color) ? '#000000' : '#ffffff';

function blend(base, target, fraction) {
  const a = channels(base), b = channels(target);
  return '#' + a.map((value, i) => Math.round(value + (b[i] - value) * fraction).toString(16).padStart(2, '0')).join('');
}

export function paletteTokens(config, mode) {
  if (config.color !== 'custom') return {};
  const {background, panel, text, accent, border} = config.palettes[mode];
  const surface = fraction => {
    const color = blend(panel, background, fraction);
    return contrast(text, color) >= 4.5 ? color : panel;
  };
  const hover = surface(0.55);
  const quiet = surface(0.25);
  const command = panel;
  return {
    paper: background, panel, ink: text, secondary: text, rule: border, 'control-rule': border,
    quiet, accent, 'on-accent': bestText(accent), hover, 'command-hover': hover, command,
    'focus-ring': accent, 'focus-outline': bestText(accent),
  };
}
