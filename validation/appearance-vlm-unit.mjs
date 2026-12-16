import assert from 'node:assert/strict';
import test from 'node:test';
import {defaultAppearance, contrast, readAppearance, paletteTokens} from '../desktop/palette.mjs';
import adapter from '../desktop/vlm-adapter.cjs';

test('appearance validates both palettes, upgrades mode, and round trips', () => {
  assert.deepEqual(readAppearance('dark'), defaultAppearance('dark'));
  const custom = {...defaultAppearance('light'), color: 'custom'};
  assert.deepEqual(readAppearance(JSON.parse(JSON.stringify(custom))), custom);
  const tokens = paletteTokens(custom, 'light');
  assert.ok(contrast(tokens.accent, tokens['on-accent']) >= 4.5);
  assert.deepEqual(paletteTokens(defaultAppearance(), 'dark'), {});
  assert.throws(() => readAppearance({...custom, add: true}), /format/);
  const invalid = structuredClone(custom);
  invalid.palettes.light.accent = 'url(https://example.invalid)';
  assert.throws(() => readAppearance(invalid), /format/);
  invalid.palettes.light = {...custom.palettes.light, text: custom.palettes.light.panel};
  assert.throws(() => readAppearance(invalid), /contrast/);
});

test('VLM accepts loopback HTTP and HTTPS, rejects unsafe endpoints', () => {
  const suffix = '/v1/chat/completions';
  assert.deepEqual(adapter.endpoint('http://localhost:9000' + suffix),
    {url: 'http://127.0.0.1:9000' + suffix, remote: false});
  assert.equal(adapter.endpoint('http://[::1]:9000' + suffix).remote, false);
  assert.equal(adapter.endpoint('https://example.invalid' + suffix).remote, true);
  const withCredentials = new URL('https://example.invalid' + suffix);
  withCredentials.username = 'unit-user';
  withCredentials.password = 'mock';
  for (const url of ['http://example.invalid' + suffix, 'file:///tmp' + suffix, withCredentials.href,
    'https://example.invalid' + suffix + '?key=secret', 'https://example.invalid' + suffix + '#part']) {
    assert.throws(() => adapter.endpoint(url), /settings/);
  }
});

test('VLM only emits evidence from the matching order and suppresses unverified fields', () => {
  const evidence = value => ({page: 0, value, evidence: value, bbox: null});
  const group = (number, amount) => ({number: [evidence(number)], amount: [evidence(amount)], payment: [], purchase: []});
  const groups = [group('12345678', '99.00'), group('87654321', '88.00')];
  const row = {number: '12345678', amount: '99', payment: '2026-04-02T11:00', purchase: null};
  assert.equal(adapter.verifyOrders([row], groups)[0].amount.value, '99.00');
  assert.equal(adapter.verifyOrders([row], groups)[0].payment, null);
  assert.equal(adapter.verifyOrders([{...row, amount: '88.00'}], groups)[0].amount, null);
  assert.throws(() => adapter.verifyOrders([row, row], groups), /evidence/);
  assert.throws(() => adapter.verifyOrders([{...row, number: null}], groups), /evidence/);
});
