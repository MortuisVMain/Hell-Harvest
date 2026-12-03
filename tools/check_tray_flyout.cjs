// Tray flyout render check in headless Edge (same engine as WebView2), against the offline fixture's ?flyout= scenarios.
// Usage: node tools/build_ui_harness.mjs <dir>
//        NODE_PATH=<node_modules with playwright> node tools/check_tray_flyout.cjs <dir> [--shots <png-dir>]
// The window size is read from desktop/TrayFlyoutLayout.cs (WidthDip / HeightDip), so the test cannot drift from the host.
// Matrix: lang ru,en x text scale 100,130 x theme titanium,light x scenario default,full,login,idle,notab. Exit 1 on any failure.
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const args = process.argv.slice(2);
const flag = (name) => { const i = args.indexOf(name); return i < 0 ? null : args.splice(i, 2)[1]; };
const shotsDir = flag('--shots');
const dir = args[0];
if (!dir) { console.error('usage: node tools/check_tray_flyout.cjs <harness-dir> [--shots <dir>]'); process.exit(2); }

const src = fs.readFileSync(path.join(__dirname, '..', 'desktop', 'TrayFlyoutLayout.cs'), 'utf8');
const w = /WidthDip\s*=\s*(\d+)/.exec(src), h = /HeightDip\s*=\s*(\d+)/.exec(src);
if (!w || !h) { console.error('WidthDip / HeightDip not found in desktop/TrayFlyoutLayout.cs'); process.exit(2); }
const size = { w: +w[1], h: +h[1] };

const root = path.resolve(dir);
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json' };
const server = http.createServer((req, res) => {
  const rel = decodeURIComponent(req.url.split('?')[0]).replace(/^\/+/, '') || 'index.html';
  const file = path.resolve(root, rel);
  if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' });
  fs.createReadStream(file).pipe(res);
});

// scenario: query, expected notice kind, expected number of "next" rows, expected footer buttons
const SCENARIOS = {
  default: { q: 'flyout=1', notice: 'link', rows: 1, buttons: 4 },
  full: { q: 'flyout=full', notice: null, rows: 3, buttons: 4 },
  login: { q: 'flyout=login', notice: 'login', rows: 1, buttons: 4 },
  idle: { q: 'flyout=1&pip=idle', notice: 'link', rows: 2, buttons: 4 },
  notab: { q: 'flyout=1&tabsoff=giveaways', notice: 'link', rows: 1, buttons: 3 },
};

// Runs in the page. Returns problems[].
function measure(expect) {
  const problems = [];
  const vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
  const tf = document.querySelector('.tf');
  if (!tf) return ['.tf missing (the flyout view did not render)'];
  if (document.querySelector('.console-header')) problems.push('the full shell is rendered next to the flyout');
  if (document.documentElement.scrollWidth > vw + 0.5 || document.documentElement.scrollHeight > vh + 0.5) problems.push('page scrolls: ' + document.documentElement.scrollWidth + 'x' + document.documentElement.scrollHeight + ' > ' + vw + 'x' + vh);
  const tr = tf.getBoundingClientRect();
  if (tr.bottom > vh + 0.5 || tr.right > vw + 0.5) problems.push('.tf outside the viewport');
  const foot = [...document.querySelectorAll('.tf-foot .tactile-btn')];
  if (foot.length !== expect.buttons) problems.push('expected ' + expect.buttons + ' footer buttons, found ' + foot.length);
  foot.forEach((b, i) => {
    const r = b.getBoundingClientRect();
    if (r.left < -0.5 || r.top < -0.5 || r.right > vw + 0.5 || r.bottom > vh + 0.5) problems.push('footer button ' + i + ' outside the viewport');
    if (r.height < 36 - 0.01) problems.push('footer button ' + i + ' ' + r.height + ' px high');
    if (b.scrollWidth > b.clientWidth + 1) problems.push('footer button ' + i + ' label is clipped');
    const hit = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
    if (!hit || !b.contains(hit)) problems.push('footer button ' + i + ' centre hits ' + (hit ? hit.tagName + '.' + hit.className : 'nothing'));
  });
  const notice = document.querySelector('.tf-notice');
  const kind = notice ? (notice.querySelector('a') ? 'link' : 'login') : null;
  if (kind !== expect.notice) problems.push('notice ' + kind + ', expected ' + expect.notice);
  const rows = document.querySelectorAll('.tf-next-row').length;
  if (rows !== expect.rows) problems.push('next rows ' + rows + ', expected ' + expect.rows);
  const sw = document.querySelector('.tf-farm[role="switch"]');
  if (!sw || sw.getAttribute('aria-checked') !== 'true') problems.push('farm switch missing or off');
  const foots = document.querySelector('.tf-foot').getBoundingClientRect();
  const nextBlock = document.querySelector('.tf-next').getBoundingClientRect();
  if (nextBlock.bottom > foots.top + 0.5) problems.push('the queue overlaps the footer');
  if (typeof window.checkOverflow !== 'function') problems.push('window.checkOverflow missing (harness not built?)');
  else window.checkOverflow().forEach((v) => problems.push('overflow ' + v.kind + ' ' + v.el + ' ' + v.detail));
  return problems;
}

// Evaluates in the page's own JS world through the DevTools protocol: patchright (a playwright fork) runs page.evaluate in an
// isolated world where the fixture's window.__hostMessages / checkOverflow are not visible; playwright works the same way here.
const cdp = new WeakMap();
async function ev(page, fn, arg) {
  if (!cdp.has(page)) cdp.set(page, await page.context().newCDPSession(page));
  const res = await cdp.get(page).send('Runtime.evaluate', { expression: '(' + fn.toString() + ')(' + (arg === undefined ? '' : JSON.stringify(arg)) + ')', returnByValue: true, awaitPromise: true });
  if (res.exceptionDetails) throw new Error('page script failed: ' + (res.exceptionDetails.exception && res.exceptionDetails.exception.description || res.exceptionDetails.text));
  return res.result.value;
}

async function loadPlaywright() {
  for (const name of ['playwright', 'patchright']) { try { return require(name); } catch (e) { /* try the next */ } }
  console.error('INVALID TEST: neither playwright nor patchright is on NODE_PATH');
  process.exit(2);
}

(async () => {
  const { chromium } = await loadPlaywright();
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const base = 'http://127.0.0.1:' + server.address().port;
  if (shotsDir) fs.mkdirSync(shotsDir, { recursive: true });
  console.log('flyout size ' + size.w + 'x' + size.h + ' (desktop/TrayFlyoutLayout.cs)');
  let failed = 0, total = 0;
  const open = async (query) => {
    const ctx = await browser.newContext({ viewport: { width: size.w, height: size.h }, deviceScaleFactor: 1 });
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.goto(base + '/index.html?' + query);
    await page.waitForSelector('.tf', { timeout: 10000 });
    await page.waitForTimeout(400);
    return { ctx, page, errors };
  };

  for (const lang of ['ru', 'en']) for (const scale of [100, 130]) for (const theme of ['titanium', 'light']) for (const name of Object.keys(SCENARIOS)) {
    const sc = SCENARIOS[name];
    const tag = lang + '/' + scale + '/' + theme + '/' + name;
    total++;
    let session;
    try {
      session = await open('lang=' + lang + '&scale=' + scale + '&theme=' + theme + '&' + sc.q);
      const problems = await ev(session.page, measure, sc);
      if (session.errors.length) problems.push('page errors: ' + session.errors.join(' | '));
      if (shotsDir && scale === 100 && (name === 'default' || name === 'full' || (name === 'login' && theme === 'titanium') || (name === 'idle' && theme === 'titanium'))) {
        await session.page.screenshot({ path: path.join(shotsDir, 'flyout_' + name + '_' + theme + '_' + lang + '.png') });
      }
      if (problems.length) { failed++; console.log('FAIL ' + tag + '\n  ' + problems.join('\n  ')); } else console.log('ok   ' + tag);
    } catch (e) {
      failed++;
      console.log('FAIL ' + tag + ' ' + e.message);
    }
    if (session) await session.ctx.close();
  }

  // behaviour: messages to the host, the switch, and the way back to the shell
  const behaviour = async (tag, query, fn) => {
    total++;
    let session;
    try {
      session = await open(query);
      const problem = await fn(session.page);
      if (session.errors.length) throw new Error('page errors: ' + session.errors.join(' | '));
      if (problem) throw new Error(problem);
      console.log('ok   ' + tag);
    } catch (e) { failed++; console.log('FAIL ' + tag + ' ' + e.message); }
    if (session) await session.ctx.close();
  };
  const sent = (page) => ev(page, () => window.__hostMessages.filter((m) => m.type !== 'APP_READY' && m.type !== 'WINDOW_CONTROL'));
  const labelled = (page, text) => page.locator('.tf-foot .tactile-btn', { hasText: text }).first();

  await behaviour('Open sends FLYOUT_OPEN', 'flyout=1', async (page) => {
    await labelled(page, 'Открыть').click();
    const m = await sent(page);
    return JSON.stringify(m.at(-1)) === JSON.stringify({ type: 'FLYOUT_OPEN' }) ? null : 'sent ' + JSON.stringify(m);
  });
  await behaviour('Giveaways sends FLYOUT_OPEN with the tab', 'flyout=1', async (page) => {
    await labelled(page, 'Раздачи').click();
    const m = await sent(page);
    return JSON.stringify(m.at(-1)) === JSON.stringify({ type: 'FLYOUT_OPEN', tab: 'giveaways' }) ? null : 'sent ' + JSON.stringify(m);
  });
  await behaviour('Next posts skip_game to the service', 'flyout=1', async (page) => {
    await labelled(page, 'Следующая').click();
    const posts = await ev(page, () => window.__fixturePosts.filter((p) => p.path === '/api/switch-streamer'));
    return posts.length === 1 && posts[0].body.skip_game === true ? null : 'posts ' + JSON.stringify(posts);
  });
  await behaviour('Esc sends FLYOUT_CLOSE', 'flyout=1', async (page) => {
    await page.keyboard.press('Escape');
    const m = await sent(page);
    return m.some((x) => x.type === 'FLYOUT_CLOSE') ? null : 'sent ' + JSON.stringify(m);
  });
  await behaviour('Ctrl+M does not start the mini window from the flyout', 'flyout=1', async (page) => {
    await page.keyboard.press('Control+m');
    const m = await sent(page);
    return m.some((x) => x.type === 'SET_PIP_MODE') ? 'SET_PIP_MODE was sent' : null;
  });
  await behaviour('the sign-in button asks the host to open the window and sign in', 'flyout=login', async (page) => {
    await page.locator('.tf-notice button').click();
    const m = await sent(page);
    return JSON.stringify(m.at(-1)) === JSON.stringify({ type: 'FLYOUT_OPEN', then: 'twitch_login' }) ? null : 'sent ' + JSON.stringify(m);
  });
  await behaviour('the link button opens the account link in a new window', 'flyout=1', async (page) => {
    const a = page.locator('.tf-notice a');
    const ok = (await a.getAttribute('target')) === '_blank' && /^https:\/\//.test((await a.getAttribute('href')) || '');
    return ok ? null : 'the link is not an https _blank anchor';
  });
  await behaviour('Pause flips the switch and the button', 'flyout=1', async (page) => {
    await labelled(page, 'Пауза').click();
    await page.waitForTimeout(300);
    const state = await ev(page, () => ({ on: document.querySelector('.tf-farm').getAttribute('aria-checked'), label: document.querySelector('.tf-foot .tactile-btn').textContent.trim() }));
    if (state.on !== 'false' || state.label !== 'Продолжить') return 'paused state ' + JSON.stringify(state);
    await page.locator('.tf-farm').click();
    await page.waitForTimeout(300);
    if ((await page.locator('.tf-farm').getAttribute('aria-checked')) !== 'true') return 'the switch did not turn farming back on';
    const posts = await ev(page, () => window.__fixturePosts.filter((p) => p.path === '/api/toggle-daemon').length);
    return posts === 2 ? null : 'toggle-daemon posted ' + posts + ' times, expected 2';
  });
  await behaviour('FLYOUT_MODE false brings the shell back on the Giveaways tab', 'flyout=1', async (page) => {
    await ev(page, () => window.__hostSend({ type: 'FLYOUT_MODE', enabled: false, tab: 'giveaways' }));
    await page.waitForSelector('.console-header', { timeout: 5000 });
    const title = (await page.locator('.tab-btn.active').first().getAttribute('title')) || '';
    return /Бесплатные раздачи|Free giveaways/.test(title) ? null : 'active tab: ' + title;
  });
  await behaviour('FLYOUT_MODE false without a tab keeps the dashboard', 'flyout=1', async (page) => {
    await ev(page, () => window.__hostSend({ type: 'FLYOUT_MODE', enabled: false }));
    await page.waitForSelector('.console-header', { timeout: 5000 });
    return (await page.locator('.tf').count()) === 0 ? null : 'the flyout is still rendered';
  });

  await browser.close();
  server.close();
  console.log(failed ? failed + ' of ' + total + ' checks failed' : 'all ' + total + ' checks passed');
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
