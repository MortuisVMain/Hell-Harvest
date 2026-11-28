// A cover never shows another game's picture. Live 2026-11-28: while the off-queue list was rebuilt on start, cards kept
// their place (key = index), so Coin Pusher World showed BitCraft's cover until its own loaded.
// Run: node --test tools/engine_tests/cover_identity_ui.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = (p) => readFile(path.join(ROOT, 'src', 'components', p), 'utf8');

test('off-queue cards are keyed by game, not by place in the list', async () => {
  const dash = await src('LiveDashboard.tsx');
  const card = dash.slice(dash.lastIndexOf('<div', dash.indexOf('override-pill-card ')), dash.indexOf('override-pill-card '));
  assert.match(card, /key=\{g\.name\}/);
});

test('the cover image is a new element for every source', async () => {
  const cover = await src('CartridgeCover.tsx');
  assert.match(cover, /<img\s+key=\{currentSrc\}/);
});
