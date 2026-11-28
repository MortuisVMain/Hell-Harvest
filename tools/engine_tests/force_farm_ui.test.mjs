// "Farm now" on a game with no running campaign stopped every real farm: the engine watched a stream with no drops and never
// returned to the queue by itself (twitch.py: the "all finished" exit needs at least one campaign). The button is off for it.
// Run: node --test tools/engine_tests/force_farm_ui.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const { forceFarmBlock } = await import(pathToFileURL(path.join(ROOT, 'src', 'utils', 'forceFarm.mjs')).href);

test('a game with a running campaign can be farmed now', () => {
  assert.equal(forceFarmBlock({ name: 'Albion Online', has_drops: true }), null);
});

test('a game without a campaign cannot, and says why', () => {
  assert.match(forceFarmBlock({ name: 'Hunt: Showdown 1896', has_drops: false }), /нет кампании/i);
  assert.match(forceFarmBlock({ name: 'X' }), /нет кампании/i);
});

test('both shelf views use it', async () => {
  const shelf = await readFile(path.join(ROOT, 'src', 'components', 'GameShelf.tsx'), 'utf8');
  assert.equal((shelf.match(/forceFarmBlock\(game\)/g) || []).length, 2);
});
