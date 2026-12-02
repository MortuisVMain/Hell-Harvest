// The shelf catalog comes from the user's own Twitch data: before the first sign-in it is empty, and a TV (device-code)
// login sees almost nothing. The shelf must say why and offer the sign-in, not look broken (friend's report, 2026-12).
// Run: node --test tools/engine_tests/catalog_hint.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const { catalogHint } = await import(pathToFileURL(path.join(ROOT, 'src', 'utils', 'catalogHint.ts')).href);

const base = { stateLoaded: true, signedIn: false, authClient: null, gamesCount: 0, codePending: false };

test('an empty catalog before sign-in asks to sign in', () => {
  assert.equal(catalogHint(base), 'sign_in');
});

test('no hint before the first service state arrives: a signed-in user must not see "sign in" flash', () => {
  assert.equal(catalogHint({ ...base, stateLoaded: false }), null);
  assert.equal(catalogHint({ ...base, stateLoaded: false, signedIn: true, authClient: 'tv' }), null);
});

test('a pending device code is not asked twice: the dashboard already shows it', () => {
  assert.equal(catalogHint({ ...base, codePending: true }), null);
});

test('a TV login recommends the Android (window) sign-in, with or without games', () => {
  for (const gamesCount of [0, 3]) {
    assert.equal(catalogHint({ ...base, signedIn: true, authClient: 'tv', gamesCount }), 'tv_login');
  }
});

test('an Android login or a cached catalog needs no hint', () => {
  assert.equal(catalogHint({ ...base, signedIn: true, authClient: 'android' }), null);
  assert.equal(catalogHint({ ...base, gamesCount: 12 }), null);
});

test('the shelf shows the hint with its sign-in action, in RU with EN translations', async () => {
  const shelf = await readFile(path.join(ROOT, 'src', 'components', 'GameShelf.tsx'), 'utf8');
  assert.match(shelf, /catalogHint\(/);
  assert.match(shelf, /onBrowserLogin/);
  const app = await readFile(path.join(ROOT, 'src', 'App.tsx'), 'utf8');
  const shelfProps = app.slice(app.indexOf('<GameShelf'), app.indexOf('/>', app.indexOf('<GameShelf')));
  for (const prop of ['stateLoaded=', 'authClient=', 'signedIn=', 'onBrowserLogin=']) assert.ok(shelfProps.includes(prop), `GameShelf gets ${prop}`);
  const en = await readFile(path.join(ROOT, 'src', 'i18n', 'en', 'shelf.ts'), 'utf8');
  for (const ru of [
    'Каталог появится после входа в Twitch',
    'Войти в Twitch',
    'Вход через ТВ-клиент: Twitch не отдаёт ему список кампаний',
    'Войти через окно Twitch (Android)',
  ]) {
    assert.ok(shelf.includes(ru), `GameShelf says "${ru}"`);
    assert.ok(en.includes(`'${ru}`), `EN translation for "${ru}"`);
  }
});
