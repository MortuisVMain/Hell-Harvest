// The stage pills under the current target show the game's real drops, not fixed placeholders.
// Run: node --test tools/engine_tests/campaign_stages_ui.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const { campaignStages } = await import(pathToFileURL(path.join(ROOT, 'src', 'utils', 'campaignStages.mjs')).href);

test('nothing claimed yet: the first pill is not ticked', () => {
  assert.deepEqual(campaignStages(2, 0), { claimed: '0/2', claimedDone: false, left: '1' });
});

test('the last drop leaves nothing after it', () => {
  assert.deepEqual(campaignStages(4, 3), { claimed: '3/4', claimedDone: true, left: '0' });
});

test('no drop data shows dashes, never a tick', () => {
  assert.deepEqual(campaignStages(0, 0), { claimed: '—', claimedDone: false, left: '—' });
  assert.deepEqual(campaignStages(undefined, undefined), { claimed: '—', claimedDone: false, left: '—' });
});

test('claimed above total (stale poll) never goes negative', () => {
  assert.deepEqual(campaignStages(2, 5), { claimed: '2/2', claimedDone: true, left: '0' });
});

test('the dashboard has no placeholder stage names left', async () => {
  const { readFile } = await import('node:fs/promises');
  const src = await readFile(path.join(ROOT, 'src', 'components', 'LiveDashboard.tsx'), 'utf8');
  assert.ok(!src.includes('Начальная награда') && !src.includes('Финальный трофей'));
});
