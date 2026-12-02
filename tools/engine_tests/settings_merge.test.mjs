// mergeIncomingSettings: a push or poll must not clobber an optimistic change whose POST is still in flight.
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const { mergeIncomingSettings } = await import(pathToFileURL(path.join(ROOT, 'src', 'utils', 'settingsMerge.mjs')).href);

test('incoming values win for keys that are not pending', () => {
  const out = mergeIncomingSettings({ a: 1, b: 2 }, { a: 10, c: 3 }, new Set());
  assert.deepEqual(out, { a: 10, b: 2, c: 3, ignored_channels: [] });
});

test('pending keys keep the optimistic value from prev', () => {
  const out = mergeIncomingSettings({ volume: 80, theme: 'dark' }, { volume: 30, theme: 'light' }, new Set(['volume']));
  assert.equal(out.volume, 80);
  assert.equal(out.theme, 'light');
});

test('a missing or null incoming object leaves prev untouched', () => {
  assert.deepEqual(mergeIncomingSettings({ a: 1 }, undefined, new Set(['a'])), { a: 1, ignored_channels: [] });
  assert.deepEqual(mergeIncomingSettings({ a: 1 }, null, new Set()), { a: 1, ignored_channels: [] });
});

test('ignored_channels: array from the service wins, anything else falls back to prev, pending keeps prev', () => {
  assert.deepEqual(mergeIncomingSettings({ ignored_channels: ['x'] }, { ignored_channels: ['y'] }, new Set()).ignored_channels, ['y']);
  assert.deepEqual(mergeIncomingSettings({ ignored_channels: ['x'] }, { ignored_channels: 'bad' }, new Set()).ignored_channels, ['x']);
  assert.deepEqual(mergeIncomingSettings({ ignored_channels: ['x'] }, { ignored_channels: ['y'] }, new Set(['ignored_channels'])).ignored_channels, ['x']);
});

test('accepts a Map of counters as pendingKeys (has() only)', () => {
  const out = mergeIncomingSettings({ a: 1 }, { a: 2 }, new Map([['a', 1]]));
  assert.equal(out.a, 1);
});
