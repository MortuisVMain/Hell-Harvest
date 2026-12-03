// One Epic game page that never shows its button must not end the whole run: retry once, save diagnostics, go on.
// Every page here is a fake object: no browser, no store, no account.
// Run: node --test tools/engine_tests/epic_claim_resilience.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const ENGINE = path.join(ROOT, 'giveaways_engine');
const read = file => readFileSync(path.join(ENGINE, file), 'utf8');
const { waitForClaimButton, describePage, saveClaimDiagnostics, locatePurchaseButton, claimFailureLine, isBrowserGone } =
  await import(pathToFileURL(path.join(ENGINE, 'src', 'epic_page.js')).href);

const timeoutError = () => Object.assign(new Error('page.waitForFunction: Timeout 60000ms exceeded.'), { name: 'TimeoutError' });

/** `waits` lists what each waitForFunction call does: 'ok' resolves, anything else rejects. */
const fakePage = ({ waits = ['ok'], buttons = [], url = 'https://store.epicgames.com/en-US/p/x', title = 'Challenge', shot } = {}) => {
  const calls = [];
  let i = 0;
  return {
    calls,
    waitForFunction: async (fn, arg, opts) => {
      calls.push(`wait:${opts?.timeout ?? 'default'}`);
      if (waits[Math.min(i++, waits.length - 1)] !== 'ok') throw timeoutError();
    },
    reload: async () => { calls.push('reload'); },
    url: () => url,
    title: async () => title,
    evaluate: async () => buttons,
    screenshot: shot ?? (async opts => { calls.push(`shot:${opts.path}`); }),
  };
};

test('waitForClaimButton: the first wait works, no reload', async () => {
  const page = fakePage();
  await waitForClaimButton(page, { warn: () => {} });
  assert.deepEqual(page.calls, ['wait:default']);
});

test('waitForClaimButton: one reload and a shorter second wait save a transient failure', async () => {
  const page = fakePage({ waits: ['timeout', 'ok'] });
  const warned = [];
  await waitForClaimButton(page, { retryTimeout: 15000, warn: m => warned.push(m) });
  assert.deepEqual(page.calls, ['wait:default', 'reload', 'wait:15000']);
  assert.equal(warned.length, 1);
  assert.match(warned[0], /reload/i);
});

test('waitForClaimButton: a second failure is thrown, after exactly one reload', async () => {
  const page = fakePage({ waits: ['timeout'] });
  await assert.rejects(() => waitForClaimButton(page, { retryTimeout: 15000, warn: () => {} }), /Timeout/);
  assert.deepEqual(page.calls, ['wait:default', 'reload', 'wait:15000']);
});

test('waitForClaimButton: a failing reload is an error of this game too', async () => {
  const page = fakePage({ waits: ['timeout'] });
  page.reload = async () => { throw new Error('net::ERR_CONNECTION_RESET'); };
  await assert.rejects(() => waitForClaimButton(page, { warn: () => {} }), /ERR_CONNECTION_RESET/);
});

test('describePage: url, title and at most 15 visible button texts', async () => {
  const texts = Array.from({ length: 40 }, (_, n) => `Button ${n}`);
  const page = fakePage({ buttons: texts });
  const info = await describePage(page);
  assert.equal(info.url, 'https://store.epicgames.com/en-US/p/x');
  assert.equal(info.title, 'Challenge');
  assert.equal(info.buttons.length, 15);
  assert.equal(info.buttons[0], 'Button 0');
});

test('describePage: an unreadable page gives a reason, never throws', async () => {
  const page = fakePage();
  page.title = async () => { throw new Error('Target closed'); };
  page.evaluate = async () => { throw new Error('Target closed'); };
  const info = await describePage(page);
  assert.equal(info.url, 'https://store.epicgames.com/en-US/p/x');
  assert.deepEqual(info.buttons, []);
  assert.match(info.title, /Target closed/);
});

test('saveClaimDiagnostics: logs url, title, buttons and saves the screenshot', async () => {
  const page = fakePage({ buttons: ['Sign in', 'Get'] });
  const lines = [];
  await saveClaimDiagnostics(page, { screenshotPath: 'C:/s/epic-games/failed/x.png', log: m => lines.push(m), warn: m => lines.push(m) });
  assert.ok(page.calls.includes('shot:C:/s/epic-games/failed/x.png'));
  const all = lines.join('\n');
  assert.match(all, /store\.epicgames\.com\/en-US\/p\/x/);
  assert.match(all, /Challenge/);
  assert.match(all, /Sign in/);
});

test('saveClaimDiagnostics: a screenshot that fails is reported and does not throw', async () => {
  const page = fakePage({ shot: async () => { throw new Error('disk full'); } });
  const lines = [];
  await saveClaimDiagnostics(page, { screenshotPath: 'x.png', log: m => lines.push(m), warn: m => lines.push(m) });
  assert.match(lines.join('\n'), /disk full/);
});

test('claimFailureLine: the line the UI and the log show, with the title or the url', () => {
  assert.equal(claimFailureLine('MAFIA HOTEL', 'u', new Error('Timeout 60000ms exceeded')),
    '  Could not open the claim button for MAFIA HOTEL: Timeout 60000ms exceeded');
  assert.equal(claimFailureLine(undefined, 'https://store.epicgames.com/p/x', new Error('boom\nstack line')),
    '  Could not open the claim button for https://store.epicgames.com/p/x: boom');
});

// ---------- the product page in Epic's new design ----------
/** A page: a CTA locator (count `cta`) and the texts of its buttons, which filter() narrows by the given regex. */
const locatorPage = ({ cta = 0, buttons = [] }) => ({
  locator: sel => {
    if (sel !== 'button') return { first: () => ({ kind: 'cta-or-wide', count: async () => cta }) };
    return {
      filter: f => {
        const hits = buttons.filter(t => f.hasText.test(t));
        const first = () => ({ kind: 'button', text: hits[0], count: async () => hits.length });
        return { count: async () => hits.length, first };
      },
    };
  },
});

test('locatePurchaseButton: the old CTA selector wins when it matches', async () => {
  const btn = await locatePurchaseButton(locatorPage({ cta: 1, buttons: ['Get'] }));
  assert.equal(btn.kind, 'cta-or-wide');
});

test('locatePurchaseButton: new design with ONE exact Get (the live MAFIA HOTEL shape) -> that button', async () => {
  const btn = await locatePurchaseButton(locatorPage({ buttons: ['Get', 'Wishlist', 'Share', 'Report', 'Get Epic Games Launcher'] }));
  assert.equal(btn.kind, 'button');
  assert.equal(btn.text, 'Get');
  const ru = await locatePurchaseButton(locatorPage({ buttons: ['Получить', 'Поделиться'] }));
  assert.equal(ru.text, 'Получить');
});

test('locatePurchaseButton: a state button is the main button even when another card has a Get', async () => {
  for (const state of ['In Library', 'В библиотеке', 'Requires Base Game', 'Buy Now', 'Купить', '$9.99', '₹69.00', '9,99 €']) {
    const btn = await locatePurchaseButton(locatorPage({ buttons: ['Wishlist', 'Get', state] }));
    assert.equal(btn.text, state, `${state} must be chosen over the separate Get`);
  }
});

test('locatePurchaseButton: Add to Cart beside a free Get is no state (live new-design page, 2026-12-03)', async () => {
  for (const cart of ['Add to Cart', 'В корзину']) {
    const btn = await locatePurchaseButton(locatorPage({ buttons: ['Get', cart, 'Wishlist'] }));
    assert.equal(btn.text, 'Get', `${cart} must not hide the Get`);
  }
});

test('locatePurchaseButton: two exact Get buttons are ambiguous -> nothing is chosen (throws, no click possible)', async () => {
  await assert.rejects(() => locatePurchaseButton(locatorPage({ buttons: ['Get', 'Wishlist', 'Get'] })), /2 buttons say "Get".*nothing was clicked/);
});

test('locatePurchaseButton: no Get and no state button -> the wide fallback to read the page', async () => {
  const btn = await locatePurchaseButton(locatorPage({ buttons: ['Wishlist', 'Share'] }));
  assert.equal(btn.kind, 'cta-or-wide');
});

test('isBrowserGone: a closed page, context or browser ends the run; a timeout does not', () => {
  for (const m of ['page.goto: Target page, context or browser has been closed', 'Target closed', 'Browser closed']) assert.equal(isBrowserGone(new Error(m)), true, m);
  for (const m of ['Timeout 60000ms exceeded', 'net::ERR_CONNECTION_RESET']) assert.equal(isBrowserGone(new Error(m)), false, m);
  assert.equal(isBrowserGone(undefined), false);
});

// ---------- wiring in the engine script and the committed bundle ----------
test('epic-games.js and dist handle one failing game page and keep going', () => {
  for (const file of ['epic-games.js', 'dist/epic-games.mjs']) {
    const code = read(file);
    assert.ok(code.includes('waitForClaimButton'), `${file}: the guarded wait is used (rebuild dist?)`);
    assert.ok(code.includes('claimFailureLine'), `${file}: the failure line is logged`);
    assert.ok(code.includes('saveClaimDiagnostics'), `${file}: diagnostics are saved`);
    assert.ok(code.includes('locatePurchaseButton'), `${file}: the new-design button lookup is used`);
    assert.ok(!/await page\.waitForFunction\(\(\) => \{\s*\/\/ eslint-disable-next-line no-undef\s*const btn = document\.querySelector\('button\[data-testid="purchase-cta-button"\], button\[class\*="sidebarBuyButton"\]'\) \|\|\s*Array\.from\(document\.querySelectorAll\('button'\)\)\.find\(b => \/\(get\|получить/.test(code),
      `${file}: the bare, unguarded first wait is gone`);
  }
  const src = read('epic-games.js');
  const gone = src.indexOf('if (isBrowserGone(err)) throw err;');
  assert.ok(gone > 0 && gone < src.indexOf('console.error(claimFailureLine'), 'a gone browser is rethrown before the failure is logged');
  assert.ok(read('dist/epic-games.mjs').includes('isBrowserGone(err)'), 'dist carries the rethrow');
  assert.ok(/process\.exitCode \|\|= 1;[\s\S]{0,400}continue;/.test(src.slice(src.indexOf('claimFailureLine'))), 'a failed game sets the exit code and continues with the next url');
});
