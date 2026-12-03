// Queue reorder check in headless Edge against the offline fixture (?queue=risk): the dashboard queue shows only some of the 14 queued games,
// and drag and drop, the arrows, Alt+Arrow, the position popover and "Поднять, чтобы успеть" must change the SAVED order (POST /api/settings priority_games)
// the way the pure helpers (src/utils/queueOrder.mjs) say. Usage: node tools/build_ui_harness.mjs <dir>
//        NODE_PATH=<node_modules with playwright> node tools/check_queue_reorder.cjs <dir> [--shots <png-dir>]
// Exit 1 on any failure.
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const args = process.argv.slice(2);
const flag = (name) => { const i = args.indexOf(name); return i < 0 ? null : args.splice(i, 2)[1]; };
const shotsDir = flag('--shots');
const dir = args[0];
if (!dir) { console.error('usage: node tools/check_queue_reorder.cjs <harness-dir> [--shots <dir>]'); process.exit(2); }

const root = path.resolve(dir);
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json' };
const server = http.createServer((req, res) => {
  const rel = decodeURIComponent(req.url.split('?')[0]).replace(/^\/+/, '') || 'index.html';
  const file = path.resolve(root, rel);
  if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' });
  fs.createReadStream(file).pipe(res);
});

const cdp = new WeakMap();
async function ev(page, fn, arg) {
  if (!cdp.has(page)) cdp.set(page, await page.context().newCDPSession(page));
  const res = await cdp.get(page).send('Runtime.evaluate', { expression: '(' + fn.toString() + ')(' + (arg === undefined ? '' : JSON.stringify(arg)) + ')', returnByValue: true, awaitPromise: true });
  if (res.exceptionDetails) throw new Error('page script failed: ' + (res.exceptionDetails.exception && res.exceptionDetails.exception.description || res.exceptionDetails.text));
  return res.result.value;
}
const saved = (page) => ev(page, () => window.__fixtureSettings.priority_games.slice());
const rowsOf = (page) => ev(page, () => [...document.querySelectorAll('#queueContainer .queue-row[data-queue-entry]')].map((r) => r.getAttribute('data-queue-entry')));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
// Native drags are not produced by the automation here (no dragstart reaches the page from mouse moves), so the drag is replayed
// with DragEvents carrying one DataTransfer, in the order the browser sends them. A frame passes between the steps so React renders.
const dragOver = (page, from, over) => ev(page, async ({ from: f, over: o }) => {
  const find = (e) => [...document.querySelectorAll('[data-queue-entry]')].find((x) => x.getAttribute('data-queue-entry') === e);
  const frame = () => new Promise((r) => requestAnimationFrame(() => setTimeout(r, 30)));
  window.__dt = new DataTransfer();
  const fire = (el, type) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: window.__dt }));
  fire(find(f), 'dragstart');
  await frame();
  const target = o === '__end__' ? document.querySelector('.queue-end-zone') : find(o);
  if (!target) return { error: 'no drop target ' + o };
  const accepted = !fire(target, 'dragover');
  await frame();
  return { accepted, before: document.querySelectorAll('.queue-drop-before').length, dragging: document.querySelectorAll('.queue-dragging').length, endActive: document.querySelectorAll('.queue-end-zone.active').length };
}, { from, over });
const dropOn = (page, from, over) => ev(page, async ({ from: f, over: o }) => {
  const find = (e) => [...document.querySelectorAll('[data-queue-entry]')].find((x) => x.getAttribute('data-queue-entry') === e);
  const target = o === '__end__' ? document.querySelector('.queue-end-zone') : find(o);
  const fire = (el, type) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: window.__dt }));
  fire(target, 'drop');
  fire(find(f) || document.body, 'dragend');
  await new Promise((r) => requestAnimationFrame(() => setTimeout(r, 30)));
}, { from, over });

(async () => {
  let chromium;
  for (const name of ['playwright', 'patchright']) { try { ({ chromium } = require(name)); break; } catch (e) { /* next */ } }
  if (!chromium) { console.error('INVALID TEST: neither playwright nor patchright is on NODE_PATH'); process.exit(2); }
  const { moveQueueEntry, beforeIndex, afterIndex, stepIndex } = await import(pathToFileURL(path.join(__dirname, '..', 'src', 'utils', 'queueOrder.mjs')).href);
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const base = 'http://127.0.0.1:' + server.address().port;
  if (shotsDir) fs.mkdirSync(shotsDir, { recursive: true });
  let failed = 0;

  const scenario = async (tag, { filter = 'available', lang = 'ru', query = 'queue=risk' } = {}, fn) => {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 });
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.addInitScript((f) => { try { localStorage.setItem('sentinel_queue_filter', f); localStorage.setItem('sentinel_queue_waiting_open', '1'); } catch (e) { /* defaults */ } }, filter);
    try {
      await page.goto(base + '/index.html?lang=' + lang + '&' + query);
      await page.waitForSelector('#queueContainer .queue-row[data-queue-entry]', { timeout: 10000 });
      await page.waitForTimeout(300);
      const problem = await fn(page);
      if (errors.length) throw new Error('page errors: ' + errors.join(' | '));
      if (problem) throw new Error(problem);
      console.log('ok   ' + tag);
    } catch (e) { failed++; console.log('FAIL ' + tag + ' ' + e.message); }
    await ctx.close();
  };
  const settle = (page) => page.waitForTimeout(350);
  const expectOrder = async (page, expected, what) => {
    await settle(page);
    const got = await saved(page);
    return same(got, expected) ? null : what + ': saved ' + JSON.stringify(got.map((n) => n.slice(0, 12))) + ', expected ' + JSON.stringify(expected.map((n) => n.slice(0, 12)));
  };

  await scenario('the queue shows a subset, and the badge counts the visible rows', {}, async (page) => {
    const full = await saved(page), rows = await rowsOf(page);
    if (!(rows.length >= 3 && rows.length < full.length - 1)) return 'expected a visible subset of ' + full.length + ', got ' + rows.length;
    const badges = await ev(page, () => [...document.querySelectorAll('#queueContainer .queue-row[data-queue-entry] .queue-pos-badge')].map((b) => ({ text: b.textContent.trim(), label: b.getAttribute('aria-label') })));
    if (!badges.every((b, i) => b.text === '#' + (i + 1))) return 'badges are not 1..n: ' + JSON.stringify(badges.map((b) => b.text));
    const idx = full.indexOf(rows[0]) + 1;
    if (!badges[0].label.includes(idx + ' из ' + full.length)) return 'aria-label of the first badge: ' + badges[0].label;
    if (shotsDir) await page.screenshot({ path: path.join(shotsDir, 'queue_subset.png') });
    return null;
  });

  await scenario('the arrows step over hidden entries (down, then up)', {}, async (page) => {
    const before = await saved(page), rows = await rowsOf(page);
    const entry = rows[0];
    const down = moveQueueEntry(before, entry, stepIndex(before, entry, rows, 'down'));
    await page.locator('#queueContainer .queue-row[data-queue-entry] .reorder-rocker button').nth(1).click({ force: true });
    let p = await expectOrder(page, down, 'down'); if (p) return p;
    if (same(down, before)) return 'the move did nothing';
    const rowsAfter = await rowsOf(page);
    if (rowsAfter[1] !== entry) return 'the row did not move one visible step down: ' + JSON.stringify(rowsAfter);
    await page.locator('#queueContainer .queue-row[data-queue-entry]').nth(1).locator('.reorder-rocker button').nth(0).click({ force: true });
    return expectOrder(page, moveQueueEntry(down, entry, stepIndex(down, entry, rowsAfter, 'up')), 'up');
  });

  await scenario('the arrows are disabled at the visible edges', {}, async (page) => {
    const state = await ev(page, () => { const b = [...document.querySelectorAll('#queueContainer .queue-row[data-queue-entry]')].map((r) => [...r.querySelectorAll('.reorder-rocker button')].map((x) => x.disabled)); return { first: b[0], last: b[b.length - 1] }; });
    return state.first[0] === true && state.first[1] === false && state.last[0] === false && state.last[1] === true ? null : 'edges ' + JSON.stringify(state);
  });

  await scenario('drag and drop: the row lands before the row dropped on, in the full list; the insertion line shows', {}, async (page) => {
    const before = await saved(page), rows = await rowsOf(page);
    const from = rows[rows.length - 1], target = rows[1];
    const during = await dragOver(page, from, target);
    if (during.error || !during.accepted || during.before !== 1 || during.dragging !== 1) return 'during the drag: ' + JSON.stringify(during);
    const line = await ev(page, () => { const r = document.querySelector('.queue-drop-before'); const s = getComputedStyle(r, '::before'); return { content: s.content, height: s.height, bg: s.backgroundColor, hovered: r.getAttribute('data-queue-entry') }; });
    if (line.hovered !== target || line.content === 'none' || line.height === '0px') return 'no insertion line: ' + JSON.stringify(line);
    if (shotsDir) await page.screenshot({ path: path.join(shotsDir, 'queue_dragging.png') });
    await dropOn(page, from, target);
    const p = await expectOrder(page, moveQueueEntry(before, from, beforeIndex(before, from, target)), 'drop');
    if (p) return p;
    const after = await rowsOf(page);
    if (after.indexOf(from) !== 1) return 'the row is not second on screen: ' + JSON.stringify(after);
    const left = await ev(page, () => document.querySelectorAll('.queue-drop-before, .queue-dragging, .queue-end-zone').length);
    return left === 0 ? null : 'drag state left behind: ' + left;
  });

  await scenario('drag and drop onto the end zone puts the row after the last visible row', {}, async (page) => {
    const before = await saved(page), rows = await rowsOf(page);
    const from = rows[0], last = rows[rows.length - 1];
    const during = await dragOver(page, from, '__end__');
    if (during.error || !during.accepted || during.endActive !== 1) return 'during the drag: ' + JSON.stringify(during);
    await dropOn(page, from, '__end__');
    return expectOrder(page, moveQueueEntry(before, from, afterIndex(before, from, last)), 'drop at the end');
  });

  await scenario('a drag that is not a queue row (a file) is not accepted', {}, async (page) => {
    const accepted = await ev(page, () => { const row = document.querySelector('#queueContainer .queue-row[data-queue-entry]'); return !row.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: new DataTransfer() })); });
    return accepted ? 'dragover of a foreign drag was accepted' : null;
  });

  await scenario('Alt+ArrowDown / Alt+ArrowUp on a focused control of a row moves it one visible step', {}, async (page) => {
    const before = await saved(page), rows = await rowsOf(page);
    const entry = rows[0];
    await page.locator('#queueContainer .queue-row[data-queue-entry] .queue-pos-badge').first().focus();
    await page.keyboard.press('Alt+ArrowDown');
    const down = moveQueueEntry(before, entry, stepIndex(before, entry, rows, 'down'));
    let p = await expectOrder(page, down, 'Alt+ArrowDown'); if (p) return p;
    const focus = await ev(page, () => { const a = document.activeElement; return a && a.closest('.queue-row') && a.closest('.queue-row').getAttribute('data-queue-entry'); });
    if (focus !== entry) return 'the focus did not follow the moved row: ' + focus;
    const rowsDown = await rowsOf(page);
    await page.keyboard.press('Alt+ArrowUp');
    return expectOrder(page, moveQueueEntry(down, entry, stepIndex(down, entry, rowsDown, 'up')), 'Alt+ArrowUp');
  });

  await scenario('the position popover: number + Enter, Esc, В начало, В конец, Выше всех доступных', {}, async (page) => {
    const before = await saved(page), rows = await rowsOf(page);
    const entry = rows[rows.length - 1];
    const badge = () => page.locator('#queueContainer .queue-row[data-queue-entry] .queue-pos-badge').last();
    await badge().click();
    const dlg = page.getByRole('dialog');
    if ((await dlg.count()) !== 1) return 'no popover';
    if (!(await ev(page, () => document.activeElement && document.activeElement.type === 'number'))) return 'the focus did not move into the number input';
    await page.keyboard.press('Escape');
    if ((await dlg.count()) !== 0) return 'Esc did not close the popover';
    if (!(await ev(page, () => document.activeElement && document.activeElement.classList.contains('queue-pos-badge')))) return 'the focus did not return to the badge';
    // an out-of-range number is refused loudly
    await badge().click();
    await page.keyboard.press('Control+a');
    await page.keyboard.type('999');
    await page.keyboard.press('Enter');
    if ((await page.getByRole('alert').count()) !== 1) return 'no error for 999';
    if (!same(await saved(page), before)) return 'an invalid number changed the order';
    await page.keyboard.press('Control+a');
    await page.keyboard.type('3');
    await page.keyboard.press('Enter');
    let p = await expectOrder(page, moveQueueEntry(before, entry, 2), 'position 3'); if (p) return p;
    const now = await saved(page);
    const rows2 = await rowsOf(page);
    await page.locator('#queueContainer .queue-row[data-queue-entry]', { has: page.locator('.queue-pos-badge') }).nth(rows2.indexOf(entry)).locator('.queue-pos-badge').click();
    await page.getByRole('button', { name: 'В начало' }).click();
    p = await expectOrder(page, moveQueueEntry(now, entry, 0), 'В начало'); if (p) return p;
    const rows3 = await rowsOf(page);
    await page.locator('#queueContainer .queue-row[data-queue-entry] .queue-pos-badge').nth(rows3.indexOf(entry)).click();
    await page.getByRole('button', { name: 'В конец' }).click();
    const top = await saved(page);
    p = await expectOrder(page, moveQueueEntry(top, entry, top.length - 1), 'В конец'); if (p) return p;
    const end = await saved(page), rows4 = await rowsOf(page);
    await page.locator('#queueContainer .queue-row[data-queue-entry] .queue-pos-badge').nth(rows4.indexOf(entry)).click();
    if (shotsDir) await page.screenshot({ path: path.join(shotsDir, 'queue_popover.png') });
    await page.getByRole('button', { name: 'Выше всех доступных' }).click();
    return expectOrder(page, moveQueueEntry(end, entry, beforeIndex(end, entry, rows4[0])), 'Выше всех доступных');
  });

  await scenario('Поднять, чтобы успеть: the late game goes to the lowest place where it still makes it', { filter: 'all' }, async (page) => {
    const before = await saved(page);
    const late = before[6], holder = before[4]; // order from the fixture: game 4 is seventh, game 8 (200 min) fifth
    const btn = page.locator('.queue-fit-btn');
    if ((await btn.count()) !== 1) return 'expected one fit button, found ' + (await btn.count());
    await btn.click();
    await settle(page);
    const after = await saved(page);
    if (after[4] !== late || after[5] !== holder) return 'the late game should sit right before the 200 min game: ' + JSON.stringify(after.map((n) => n.slice(0, 10)));
    if (!same(after, moveQueueEntry(before, late, 4))) return 'other entries changed their relative order';
    return (await page.locator('.queue-fit-btn').count()) === 0 ? null : 'the button stays after the game fits';
  });

  // the groups of the dashboard queue as drawn: the rows before the first group toggle are live, then waiting, then finished
  const groupsOf = (page) => ev(page, () => {
    const out = [[]];
    for (const el of document.querySelectorAll('#queueContainer > *')) {
      if (el.classList.contains('queue-finished-toggle')) out.push([]);
      else if (el.hasAttribute('data-queue-entry')) out[out.length - 1].push(el.getAttribute('data-queue-entry'));
    }
    return out.filter((g) => g.length > 0);
  });
  const arrows = (page, entry) => ev(page, (e) => { const r = [...document.querySelectorAll('#queueContainer [data-queue-entry]')].find((x) => x.getAttribute('data-queue-entry') === e); const b = r.querySelectorAll('.reorder-rocker button'); return [b[0].disabled, b[1].disabled]; }, entry);

  await scenario('groups: the arrows are disabled at the top and bottom of each group, never crossing into the next one', { filter: 'all' }, async (page) => {
    const groups = await groupsOf(page);
    if (groups.length < 2) return 'expected a live and a waiting group, got ' + groups.length;
    for (const [i, g] of groups.entries()) {
      const top = await arrows(page, g[0]), bottom = await arrows(page, g[g.length - 1]);
      if (top[0] !== true) return 'group ' + i + ': the up arrow of its first row is enabled';
      if (bottom[1] !== true) return 'group ' + i + ': the down arrow of its last row is enabled';
      if (g.length > 1 && (top[1] !== false || bottom[0] !== false)) return 'group ' + i + ': inner arrows are disabled';
    }
    return null;
  });

  await scenario('groups: a drop on a row of another group is refused, and only the own group has an end zone', { filter: 'all' }, async (page) => {
    const before = await saved(page), groups = await groupsOf(page);
    if (groups.length < 2) return 'expected two groups';
    const from = groups[0][0], other = groups[1][0];
    const during = await dragOver(page, from, other);
    if (during.error || during.accepted || during.before !== 0 || during.dragging !== 1) return 'dragover on another group: ' + JSON.stringify(during);
    const zones = await ev(page, () => document.querySelectorAll('.queue-end-zone').length);
    if (zones !== 1) return 'expected the end zone of the own group only, found ' + zones;
    await dropOn(page, from, other);
    const p = await expectOrder(page, before, 'cross-group drop');
    if (p) return p;
    // inside the own group it still works
    if (groups[0].length > 1) {
      const target = groups[0][1];
      const ok = await dragOver(page, from, target);
      if (!ok.accepted || ok.before !== 1) return 'dragover inside the group: ' + JSON.stringify(ok);
      await dropOn(page, from, target);
      return expectOrder(page, moveQueueEntry(before, from, beforeIndex(before, from, target)), 'drop inside the group');
    }
    return null;
  });

  await scenario('a late game that fits nowhere (the farming game holds the first place) is flagged but has no fit button', { filter: 'all', query: 'queue=riskpin' }, async (page) => {
    const risks = await page.locator('.queue-deadline-risk').count();
    if (risks < 1) return 'the late game is not flagged';
    return (await page.locator('.queue-fit-btn').count()) === 0 ? null : 'a fit button shows although no place fits';
  });

  await scenario('the popover: Alt+Arrow inside it does not move the row, and only a scroll that moves the badge closes it', {}, async (page) => {
    const before = await saved(page);
    await page.locator('#queueContainer .queue-row[data-queue-entry] .queue-pos-badge').nth(1).click();
    await page.getByRole('button', { name: 'В конец' }).focus();
    await page.keyboard.press('Alt+ArrowUp');
    await page.keyboard.press('Alt+ArrowDown');
    let p = await expectOrder(page, before, 'Alt+Arrow in the popover'); if (p) return p;
    if ((await page.getByRole('dialog').count()) !== 1) return 'the popover closed on a key';
    await ev(page, () => { const d = document.createElement('div'); document.body.appendChild(d); d.dispatchEvent(new Event('scroll')); });
    if ((await page.getByRole('dialog').count()) !== 1) return 'a scroll elsewhere closed the popover';
    await ev(page, () => document.getElementById('queueContainer').dispatchEvent(new Event('scroll')));
    return (await page.getByRole('dialog').count()) === 0 ? null : 'a scroll of the queue did not close the popover';
  });

  await scenario('English: the popover and the fit button are translated', { filter: 'all', lang: 'en' }, async (page) => {
    if ((await page.locator('.queue-fit-btn').first().textContent()).trim() !== 'Raise to make it') return 'fit button: ' + (await page.locator('.queue-fit-btn').first().textContent());
    await page.locator('.queue-pos-badge').first().click();
    const text = await page.getByRole('dialog').innerText();
    return /To the top/.test(text) && /To the end/.test(text) && /Above all shown/.test(text) && !/[А-Яа-я]/.test(text) ? null : 'popover text: ' + text;
  });

  await scenario('Game Shelf, queue view: arrows, popover and drag use the full positions', { query: 'queue=risk' }, async (page) => {
    await page.locator('#tab-shelf, [title*="Полка"], .tab-btn').filter({ hasText: /Полка|Shelf/ }).first().click().catch(() => {});
    await page.locator('button', { hasText: /В моей очереди/ }).first().click();
    await page.waitForTimeout(300);
    const before = await saved(page);
    const rows = page.locator('#view-shelf .campaign-row[data-queue-entry], #view-shelf .cartridge-card[data-queue-entry]');
    const count = await rows.count();
    if (count < 5) return 'the shelf queue view shows ' + count + ' rows';
    const names = await ev(page, () => [...document.querySelectorAll('#view-shelf [data-queue-entry]')].map((r) => r.getAttribute('data-queue-entry')));
    if (!same(names, before.filter((n) => names.includes(n)))) return 'shelf rows are not in queue order';
    const from = names[names.length - 1], target = names[0];
    const during = await dragOver(page, from, target);
    if (during.error || !during.accepted || during.before !== 1) return 'during the shelf drag: ' + JSON.stringify(during);
    await dropOn(page, from, target);
    return expectOrder(page, moveQueueEntry(before, from, beforeIndex(before, from, target)), 'shelf drop');
  });

  await browser.close();
  server.close();
  console.log(failed ? failed + ' check(s) failed' : 'all queue reorder checks passed');
  process.exit(failed ? 1 : 0);
})();
