// The shelf card's three-way switch names states (off queue / in queue / farm now). Its middle step said "В очередь",
// translated "Add to queue", so in English a queued game showed a highlighted "Add to queue" (live 2026-11-29).
// Run: node --test tools/engine_tests/shelf_rocker_label.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

test('the queue step of the shelf switch is a state', async () => {
  const shelf = await readFile(path.join(ROOT, 'src', 'components', 'GameShelf.tsx'), 'utf8');
  const step = shelf.slice(shelf.indexOf('data-state="QUEUE"'), shelf.indexOf('data-state="FORCE #1"'));
  assert.match(step, />\s*В очереди\s*</);
  const dash = await readFile(path.join(ROOT, 'src', 'i18n', 'en', 'dashboard.ts'), 'utf8');
  assert.match(dash, /'В очереди': 'In queue'/);
});
