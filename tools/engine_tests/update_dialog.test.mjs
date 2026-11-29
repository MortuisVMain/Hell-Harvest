// The update dialog (live 2026-11-29): the notes showed raw markdown with the English half first in a Russian UI, the bar
// stayed at "extracting 96%" after the update was done, and the title still said "update available" once installed.
// Run: node --test tools/engine_tests/update_dialog.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const { releaseNoteLines, updateStageLabel } = await import(pathToFileURL(path.join(ROOT, 'src', 'utils', 'updateUi.mjs')).href);

const NOTES = [
  '## What\'s New',
  '- **Channel points work again:** chests come back.',
  '- Plain `code` line.',
  '',
  '<details>',
  '<summary>На русском</summary>',
  '',
  '## Что нового',
  '- **Баллы снова копятся:** сундуки вернулись.',
  '</details>',
].join('\r\n');

test('a Russian UI gets the Russian half, as heading and list lines with bold parts', () => {
  assert.deepEqual(releaseNoteLines(NOTES, 'ru'), [
    { kind: 'h', parts: [{ text: 'Что нового', bold: false }] },
    { kind: 'li', parts: [{ text: 'Баллы снова копятся:', bold: true }, { text: ' сундуки вернулись.', bold: false }] },
  ]);
});

test('an English UI gets the English half, without markdown marks', () => {
  const lines = releaseNoteLines(NOTES, 'en');
  assert.equal(lines.length, 3);
  assert.deepEqual(lines[0], { kind: 'h', parts: [{ text: "What's New", bold: false }] });
  assert.deepEqual(lines[2], { kind: 'li', parts: [{ text: 'Plain code line.', bold: false }] });
});

test('notes without a Russian half are shown as they are, and nothing is safe', () => {
  assert.deepEqual(releaseNoteLines('- one', 'ru'), [{ kind: 'li', parts: [{ text: 'one', bold: false }] }]);
  assert.deepEqual(releaseNoteLines(undefined, 'ru'), []);
});

test('every stage has a readable label', () => {
  assert.equal(updateStageLabel('downloading'), 'Загрузка обновления');
  assert.equal(updateStageLabel('extracting'), 'Распаковка файлов');
  assert.equal(updateStageLabel('done'), 'Готово');
  assert.equal(updateStageLabel('something new'), 'something new');
});

test('the dialog uses them, ends the bar at 100 % and names the installed update', async () => {
  const app = await readFile(path.join(ROOT, 'src', 'App.tsx'), 'utf8');
  assert.match(app, /releaseNoteLines\(updateInfo\.release_notes, getLang\(\)\)/);
  assert.match(app, /updateStageLabel\(updateProgress\.stage\)/);
  assert.match(app, /stage: 'done', percent: 100/);
  assert.match(app, /Обновление v\$\{updateInfo\.remote_version\} установлено/);
});
