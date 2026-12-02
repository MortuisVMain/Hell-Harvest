// Itch.io on-sale page parser: pure, fixture based (no browser, no network).
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';
import { readFileSync } from 'node:fs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const { parseItchSaleCards } = await import(pathToFileURL(path.join(ROOT, 'giveaways_engine', 'src', 'itch_parse.js')).href);
const html = readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures', 'itch_on_sale.html'), 'utf8');

test('parseItchSaleCards returns only -100% cards, attribute order independent, entities decoded', () => {
  assert.deepEqual(parseItchSaleCards(html), [
    { id: '1455767', url: 'https://emika-games.itch.io/fathers-day', title: "Father's Day & Co" },
    { id: '3000003', url: 'https://free-dev.itch.io/free-one', title: 'Free One' },
  ]);
});

test('a -50% card is never paired with the -100% tag of the next card', () => {
  const ids = parseItchSaleCards(html).map(g => g.id);
  assert.ok(!ids.includes('2000002'));
});

test('empty or unrelated html yields no cards', () => {
  assert.deepEqual(parseItchSaleCards(''), []);
  assert.deepEqual(parseItchSaleCards('<html></html>'), []);
});
