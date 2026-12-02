// Steam claimer must mark 'claimed' only after the app page shows .game_area_already_owned (source-level check).
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { readFileSync } from 'node:fs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const src = readFileSync(path.join(ROOT, 'giveaways_engine', 'steam.js'), 'utf8');
const afterClick = src.slice(src.indexOf('await claimBtn.click()'));

test('claim wait no longer uses the always-present #account_pulldown', () => {
  assert.ok(!/waitForSelector\('#add_to_cart_dialog[^)]*#account_pulldown/.test(src));
  assert.ok(/newmodal/.test(afterClick.slice(0, 600)));
});

test("'claimed' is set only after a post-click .game_area_already_owned check", () => {
  const owned = afterClick.indexOf('.game_area_already_owned');
  const claimed = afterClick.indexOf("status = 'claimed'");
  assert.ok(owned > 0, 'ownership re-check missing after the click');
  assert.ok(claimed > owned, "'claimed' must come after the ownership check");
  assert.ok(afterClick.slice(0, claimed).includes('page.goto(url'), 'app page must be re-opened before the check');
});
