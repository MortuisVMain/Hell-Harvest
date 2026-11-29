// Before the giveaways state arrived the scheduler button said "paused" (live 2026-11-29: "Paused" flashed, then
// "Active (Tue,Fri)"), and a click then would have sent "enable" blind. While the state is unknown it says so and is off.
// Run: node --test tools/engine_tests/giveaways_scheduler_loading.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

test('the scheduler button waits for the state', async () => {
  const src = await readFile(path.join(ROOT, 'src', 'components', 'GiveawaysView.tsx'), 'utf8');
  assert.match(src, /const isSchedulerLoading = !data\?\.scheduler;/);
  assert.match(src, /const schedulerButtonLabel = isSchedulerLoading\s*\?\s*'Проверяем планировщик…'/);
  const button = src.slice(src.indexOf("className={`tactile-btn ${isSchedulerActive ? 'active-mint' : ''}`}") - 400, src.indexOf("className={`tactile-btn ${isSchedulerActive ? 'active-mint' : ''}`}") + 500);
  assert.match(button, /disabled=\{isSchedulerLoading\}/);
});
