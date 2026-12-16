import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import test from 'node:test';
import {contrast, defaultAppearance} from '../desktop/palette.mjs';
import {defaultLibrary, exportTheme, importTheme, listThemes, putTheme, removeTheme, readLibrary, readSettings,
  resolvedPalette, themeTokens, validateTheme, THEME_LIMIT} from '../desktop/theme-engine.mjs';

const classic = listThemes(defaultLibrary())[0].theme;
const minimal = {version: 2, meta: {name: 'Synthetic theme'}, palettes: structuredClone(defaultAppearance().palettes)};

test('fills optional values and round-trips both built-ins and minimal v2 themes', () => {
  for (const candidate of [minimal, ...listThemes(defaultLibrary()).map(entry => entry.theme)]) {
    const result = validateTheme(candidate);
    assert.deepEqual(result.issues, []);
    assert.deepEqual(importTheme(exportTheme(result.theme)), result.theme);
    assert.equal(result.theme.geometry.borderWidth, 1);
  }
});

test('v1 strings and custom palettes migrate independently of the active mode', () => {
  const empty = defaultLibrary();
  assert.equal(readSettings('dark', empty).preference.choice, 'dark');
  const previous = {...structuredClone(defaultAppearance('light')), color: 'custom'};
  previous.palettes.light = {...previous.palettes.light, border: '#d9d9d6'};
  const {library, preference} = readSettings(previous, empty);
  assert.equal(preference.choice, 'light');
  const converted = listThemes(library).find(entry => entry.id === preference.activeId).theme;
  assert.equal(converted.palettes.light.border, '#d9d9d6');
  assert.ok(contrast(resolvedPalette(converted.palettes.light, 'light').controlBorder, '#eeebe3') >= 3);
  assert.equal(importTheme(JSON.stringify(previous)).version, 2);
});

test('strict validation rejects unsafe values, unknown fields, invalid types and oversize files', () => {
  for (const invalid of [
    {...minimal, style: 'color: red'},
    {...minimal, meta: {name: 'https://invalid.example/theme'}},
    {...minimal, geometry: {cut: 100}},
    {...minimal, texture: {pattern: 'url(file:local)'}},
    {...minimal, typography: {numeric: 'file:local.ttf'}},
    {...minimal, motion: {duration: '1s'}},
    {...minimal, palettes: {...minimal.palettes, light: {...minimal.palettes.light, text: '#123'}}},
  ]) assert.ok(validateTheme(invalid).issues.length);
  assert.throws(() => importTheme(' '.repeat(THEME_LIMIT + 1)), /64 KiB/);
  assert.throws(() => importTheme(''), /JSON/);
});

test('indicates the palette, failing field and minimum ratio', () => {
  const changed = structuredClone(minimal);
  changed.palettes.light.controlBorder = '#fdfdfd';
  changed.palettes.light.focus = '#eeebe3';
  changed.palettes.dark.text = '#222222';
  const problems = validateTheme(changed).issues;
  for (const [field, minimum] of [['light.controlBorder', 3], ['light.focus', 3], ['dark.text', 4.5]]) {
    assert.ok(problems.some(issue => issue.field === 'palettes.' + field && issue.minimum === minimum));
  }
});

test('data controls fonts, geometry, density, textures, motion and decoration through shared tokens', () => {
  const modified = {...classic, density: 'comfortable',
    typography: {...classic.typography, numeric: 'mono', baseSize: 16},
    geometry: {...classic.geometry, radius: 8, borderWidth: 3, cutPosition: 'top-left'},
    texture: {pattern: 'dots', angle: 0, spacing: 12, opacity: .1},
    motion: {duration: 280, easing: 'mechanical', hover: 'wipe'},
    decoration: {headingPrefix: 'slashes', numberStyle: 'record', sectionMarker: 'bar'}};
  const {theme} = validateTheme(modified);
  const tokens = themeTokens(theme, 'dark');
  assert.equal(tokens['numeric-font'], 'Consolas, monospace');
  assert.equal(tokens['type-size'], '16px');
  assert.equal(tokens['row-height'], '44px');
  assert.equal(tokens['border-width'], '3px');
  assert.equal(tokens.radius, '8px');
  assert.match(tokens['cut-shape'], /^polygon\(var\(--cut\) 0/);
  assert.match(tokens['texture-image'], /^radial-gradient/);
  assert.equal(tokens.duration, '280ms');
  assert.equal(tokens['hover-style'], 'wipe');
  assert.equal(tokens['number-style'], 'record');
});

test('library entries are independent of preferences and built-in themes are read-only', async () => {
  const original = defaultLibrary();
  const next = putTheme(original, 'user-unit-test', classic);
  assert.notEqual(next, original);
  assert.deepEqual(readLibrary(JSON.parse(JSON.stringify(next))), next);
  assert.deepEqual(removeTheme(next, 'user-unit-test'), original);
  assert.throws(() => putTheme(original, 'classic', classic));
  assert.throws(() => removeTheme(original, 'classic'));
  const schema = JSON.parse(await fs.readFile(new URL('../desktop/theme.schema.json', import.meta.url)));
  assert.equal(schema.properties.version.const, 2);
});
