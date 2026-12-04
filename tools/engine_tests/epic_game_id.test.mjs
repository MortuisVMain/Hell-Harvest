// The Epic game id is the page slug only: a query such as ?lang=en-US is no part of it.
// Run: node --test tools/engine_tests/epic_game_id.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ENGINE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'giveaways_engine');
const { epicGameId, migrateQueryGameIds } = await import(pathToFileURL(path.join(ENGINE, 'src', 'orders.js')).href);

test('a query is not part of the game id (it ends up in a screenshot file name)', () => {
  assert.equal(epicGameId('https://store.epicgames.com/p/mafia-hotel-eaea4c?lang=en-US'), 'mafia-hotel-eaea4c');
  assert.equal(epicGameId('https://store.epicgames.com/en-US/p/mafia-hotel-eaea4c#reviews'), 'mafia-hotel-eaea4c');
  assert.equal(epicGameId('https://store.epicgames.com/p/strange-antiquities-e37660'), 'strange-antiquities-e37660');
});

test('old ids saved with a query move to the plain id', () => {
  const data = {
    'mafia-hotel-eaea4c?lang=en-US': { title: 'MAFIA HOTEL', status: 'claimed' },
    'strange-antiquities-e37660': { title: 'Strange Antiquities', status: 'claimed' },
  };
  assert.equal(migrateQueryGameIds(data), 1);
  assert.deepEqual(Object.keys(data).sort(), ['mafia-hotel-eaea4c', 'strange-antiquities-e37660']);
  assert.equal(data['mafia-hotel-eaea4c'].status, 'claimed');
});

test('an old id never overwrites an entry already saved under the plain id', () => {
  const data = {
    'contractor-1b1b57': { status: 'claimed' },
    'contractor-1b1b57?lang=en-US': { status: 'failed' },
  };
  assert.equal(migrateQueryGameIds(data), 0);
  assert.equal(data['contractor-1b1b57'].status, 'claimed');
  assert.ok('contractor-1b1b57?lang=en-US' in data);
});
