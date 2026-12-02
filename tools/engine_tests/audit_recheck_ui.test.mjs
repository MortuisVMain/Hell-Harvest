// Source-level guards for the audit-recheck UI fixes (there is no React test runner).
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { readFileSync } from 'node:fs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const read = rel => readFileSync(path.join(ROOT, rel), 'utf8').replace(/\r\n/g, '\n');

test('item 36: handleClaimNow returns after the "still farming" toast', () => {
  const src = read('src/hooks/useSentinelState.ts');
  const m = /Дроп еще фармится[^\n]*\n(\s*)return;\n/.exec(src);
  assert.ok(m, 'return; must follow the farming toast');
});

test('item 37: GiveawaysView seeds logs with a functional update, not the stale closure', () => {
  const src = read('src/components/GiveawaysView.tsx');
  assert.ok(!/&& logs\.length === 0\)/.test(src), 'stale logs.length check is still there');
  assert.ok(/setLogs\(\(prev\) => \(?prev\.length === 0 \? state\.recentLogs : prev\)?\)/.test(src));
});

test('item 35: saveSettingsChange tracks pending keys and applyStateData merges through the helper', () => {
  const src = read('src/hooks/useSentinelState.ts');
  assert.ok(/mergeIncomingSettings\(prev\.settings, data\.settings, pendingSettingsRef\.current\)/.test(src));
  const save = src.slice(src.indexOf('const saveSettingsChange'), src.indexOf('const handleUpdateSettings'));
  assert.ok(/pendingSettingsRef/.test(save) && /finally/.test(save), 'pending keys must be released in finally');
});

test('item 40a: only SettingsStudio posts game-directories/add for FOLDER_SELECTED', () => {
  const app = read('src/App.tsx');
  assert.ok(!app.includes('game-directories/add'), 'App.tsx must not add the directory');
  const studio = read('src/components/SettingsStudio.tsx');
  const handler = studio.slice(studio.indexOf("data.type === 'FOLDER_SELECTED'"));
  assert.ok(/data\.type === 'FOLDER_SELECTED' && !data\.cancelled && data\.path/.test(studio));
  assert.ok(handler.slice(0, 400).includes('game-directories/add'));
});

test('item 40b: showToast clears the previous timer and unmount clears it too', () => {
  const app = read('src/App.tsx');
  const fn = app.slice(app.indexOf('const showToast'), app.indexOf('const showToast') + 400);
  assert.ok(/clearTimeout\(toastTimerRef\.current\)/.test(fn));
  assert.ok(/toastTimerRef\.current = setTimeout/.test(fn));
  assert.ok(/return \(\) => \{[^}]*clearTimeout\(toastTimerRef\.current\)/.test(app), 'unmount cleanup missing');
});

test('item 40c: search responses are applied only for the latest request', () => {
  const live = read('src/components/LiveDashboard.tsx');
  assert.ok(/searchSeqRef/.test(live) && /seq !== searchSeqRef\.current/.test(live));
  const auto = read('src/components/GameSearchAutocomplete.tsx');
  assert.ok(/new AbortController\(\)/.test(auto) && /controller\.abort\(\)/.test(auto) && /AbortError/.test(auto));
});
