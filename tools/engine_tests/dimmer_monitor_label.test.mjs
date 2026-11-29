// The laptop screen's name comes from the host in Russian ("Встроенный дисплей ноутбука"), so an English UI showed it
// untranslated (live 2026-11-29). A built-in display is always labelled with the UI's own translatable text.
// Run: node --test tools/engine_tests/dimmer_monitor_label.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

test('a built-in display gets the translatable label whatever the host calls it', async () => {
  const src = await readFile(path.join(ROOT, 'src', 'components', 'ScreenDimmerView.tsx'), 'utf8');
  const fn = src.slice(src.indexOf('const monitorLabel'), src.indexOf('};', src.indexOf('const monitorLabel')));
  assert.match(fn, /if \(mon\.is_laptop_internal\) return 'Встроенный дисплей';/);
});
