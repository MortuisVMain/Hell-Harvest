import { launchContext } from './src/browser.js';
import { authenticator } from 'otplib';
import chalk from 'chalk';
import path from 'path';
import { existsSync, writeFileSync } from 'fs';
import { resolve, jsonDb, datetime, filenamify, prompt, notify, html_game_list, handleSIGINT, recordClaimStat, getStatsSummary, loginHint, markSignedIn, markSignedOut } from './src/util.js';
import { cfg } from './src/config.js';
import { clickOnlyIfFree } from './src/checkout.js';
import { acceptEuAgreement, acceptEulaIfShown, clickGetIfFree, confirmEpicAccount, epicGameId, isEpicLoginPage, migrateQueryGameIds, enterParentalPin, fetchFreePromoSlugs, pageOrderTarget, slugFromUrl, promoFreeForPage, recordRefusal, settleModals } from './src/orders.js';
import { writeRunReport } from './src/runsummary.js';
import { findEpicHundredOff, scanDue } from './src/discounts.js';
import { claimFailureLine, isBrowserGone, locatePurchaseButton, saveClaimDiagnostics, waitForClaimButton } from './src/epic_page.js';

const screenshot = (...a) => resolve(cfg.dir.screenshots, 'epic-games', ...a);

const URL_CLAIM = 'https://store.epicgames.com/en-US/free-games';
const URL_LOGIN = 'https://www.epicgames.com/id/login?lang=en-US&noHostRedirect=true&redirectUrl=' + URL_CLAIM;
const lavender = chalk.hex('#b57edc'); // color for game names
const pastelGreen = chalk.hex('#77dd77'); // color for "already in library" messages
const pastelBlue = chalk.hex('#add8e6'); // color for URLs

console.log(datetime(), 'started checking epic-games');

const db = await jsonDb('epic-games.json', {});
// When the store was last searched for paid games at 100% off: the pre-flight cannot search it (Epic refuses requests from outside a browser)
const scanDb = await jsonDb('epic-games-scan.json', {});

// Pre-flight check: query Epic Games free promo catalog API before launching browser
if (!cfg.show && !process.env.FGC_FORCE) {
  try {
    const promoRes = await fetch('https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=US&allowCountries=US', {
      headers: { 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36' }
    });
    if (promoRes.ok) {
      const promoData = await promoRes.json();
      const elements = promoData.data?.Catalog?.searchStore?.elements || [];
      const activeFreeGames = elements.filter(el => {
        const promos = el.promotions?.promotionalOffers?.[0]?.promotionalOffers;
        return promos && promos.length > 0 && el.price?.totalPrice?.discountPrice === 0;
      });

      if (activeFreeGames.length > 0) {
        const knownUsers = Object.keys(db.data);
        const primaryUser = knownUsers[0];
        if (primaryUser && db.data[primaryUser]) {
          const allClaimed = activeFreeGames.every(g => {
            const slug = g.catalogNs?.mappings?.[0]?.pageSlug || g.productSlug || g.urlSlug;
            const record = db.data[primaryUser][slug] || db.data[primaryUser][g.id];
            return record && (record.status === 'claimed' || record.status === 'existed');
          });

          if (allClaimed) {
            console.log(`[Pre-Flight] All ${activeFreeGames.length} active Epic Games freebies already in library: ${activeFreeGames.map(g => `"${g.title}"`).join(', ')}.`);
            if (!scanDue(scanDb.data.lastScan)) {
              console.log('[Pre-Flight] Store searched for other 100%-off games less than 6 h ago. Skipping browser launch (fast exit in <500ms).');
              process.exit(0);
            }
            console.log('[Pre-Flight] Searching the store for other games at 100% off...');
          }
        }
      }
    }
  } catch {
    // If pre-flight network error occurs, gracefully fall through to browser launch
  }
}

if (cfg.time) console.time('startup');

// https://playwright.dev/docs/auth#multi-factor-authentication
const context = await launchContext(cfg, {
  channel: 'chrome',
  args: [
    '--ignore-gpu-blocklist',
    '--use-gl=angle',
    '--use-angle=gl-egl',
  ],
  headless: false,
  viewport: null,
  locale: 'en-US', // ignore OS locale to be sure to have english text for locators
  recordVideo: cfg.record ? { dir: 'data/record/', size: { width: cfg.width, height: cfg.height } } : undefined, // will record a .webm video for each page navigated; without size, video would be scaled down to fit 800x800
  recordHar: cfg.record ? { path: `data/record/eg-${filenamify(datetime())}.har` } : undefined, // will record a HAR file with network requests and responses; can be imported in Chrome devtools
  handleSIGINT: false, // have to handle ourselves and call context.close(), otherwise recordings from above won't be saved
});

handleSIGINT(context);

if (!cfg.debug) context.setDefaultTimeout(cfg.timeout);

const page = context.pages().length ? context.pages()[0] : await context.newPage(); // should always exist
if (!cfg.show || process.env.FGC_MINIMIZE == '1') {
  await page.setViewportSize({ width: cfg.width, height: cfg.height }); // TODO workaround for https://github.com/vogler/free-games-claimer/issues/277 until Playwright fixes it
}

// some debug info about the page (screen dimensions, user agent, platform)
// eslint-disable-next-line no-undef
if (cfg.debug) console.debug(await page.evaluate(() => [(({ width, height, availWidth, availHeight }) => ({ width, height, availWidth, availHeight }))(window.screen), navigator.userAgent, navigator.platform, navigator.vendor])); // deconstruct screen needed since `window.screen` prints {}, `window.screen.toString()` '[object Screen]', and can't use some pick function without defining it on `page`
if (cfg.debug_network) {
  // const filter = _ => true;
  const filter = r => r.url().includes('store.epicgames.com');
  page.on('request', request => filter(request) && console.log('>>', request.method(), request.url()));
  page.on('response', response => filter(response) && console.log('<<', response.status(), response.url()));
}

const notify_games = [];
let user;

const ensureAgeCookies = async (targetContext) => {
  const ageCookies = [
    { name: 'OptanonAlertBoxClosed', value: new Date(Date.now() - 5 * 24 * 60 * 60 * 1000).toISOString(), domain: '.epicgames.com', path: '/' },
    { name: 'egs_age_gate_dob', value: '1990-01-01', domain: '.epicgames.com', path: '/' },
    { name: 'egs_age_gate_dob', value: '1990-01-01', domain: 'store.epicgames.com', path: '/' },
    { name: 'HasAcceptedAgeGates', value: 'USK:9007199254740991,general:18,EPIC SUGGESTED RATING:18,PEGI:18,ESRB:18,GRAC:18,Generic:18,USK:18', domain: '.epicgames.com', path: '/' },
    { name: 'HasAcceptedAgeGates', value: 'USK:9007199254740991,general:18,EPIC SUGGESTED RATING:18,PEGI:18,ESRB:18,GRAC:18,Generic:18,USK:18', domain: 'store.epicgames.com', path: '/' },
  ];
  try {
    await targetContext.addCookies(ageCookies);
  } catch (err) {
    if (cfg.debug) console.debug('Could not add age cookies:', err);
  }
};

try {
  await ensureAgeCookies(context);
  await context.addInitScript(() => {
    try {
      document.cookie = 'egs_age_gate_dob=1990-01-01; path=/; domain=.epicgames.com';
      document.cookie = 'egs_age_gate_dob=1990-01-01; path=/; domain=store.epicgames.com';
      document.cookie = 'HasAcceptedAgeGates=USK:9007199254740991,general:18,EPIC SUGGESTED RATING:18,PEGI:18,ESRB:18,GRAC:18,Generic:18,USK:18; path=/; domain=.epicgames.com';
      document.cookie = 'HasAcceptedAgeGates=USK:9007199254740991,general:18,EPIC SUGGESTED RATING:18,PEGI:18,ESRB:18,GRAC:18,Generic:18,USK:18; path=/; domain=store.epicgames.com';
      localStorage.setItem('has_accepted_age_gate', 'true');
      sessionStorage.setItem('has_accepted_age_gate', 'true');
    } catch {}
  });

  await page.goto(URL_CLAIM, { waitUntil: 'domcontentloaded' }); // 'domcontentloaded' faster than default 'load' https://playwright.dev/docs/api/class-page#page-goto

  if (cfg.time) console.timeEnd('startup');
  if (cfg.time) console.time('login');

  // page.click('button:has-text("Accept All Cookies")').catch(_ => { }); // Not needed anymore since we set the cookie above. Clicking this did not always work since the message was animated in too slowly.

  while (await page.locator('egs-navigation').getAttribute('isloggedin') != 'true') {
    console.error('Not signed in anymore. Please login in the browser or here in the terminal.');
    await markSignedOut('epic');
    if ((!cfg.show || process.env.FGC_MINIMIZE == '1') && !(cfg.eg_email && cfg.eg_password)) {
      console.log('Skipping Epic Games (requires interactive login once via --show).');
      await notify('Epic Games: Not signed in. Run "ClaimGames.cmd --show --claim epic" to log in.');
      writeRunReport([], { skipped: 'login' });
      await context.close();
      process.exit(0);
    }
    if (cfg.novnc_port) console.info(`Open http://localhost:${cfg.novnc_port} to login inside the docker container.`);
    if (!cfg.debug) context.setDefaultTimeout(cfg.login_timeout); // give user some extra time to log in
    console.info(`Login timeout is ${cfg.login_timeout / 1000} seconds!`);
    await page.goto(URL_LOGIN, { waitUntil: 'domcontentloaded' });
    if (cfg.eg_email && cfg.eg_password) console.info('Using email and password from environment.');
    else console.info(loginHint());
    const notifyBrowserLogin = async () => {
      console.log('Waiting for you to login in the browser.');
      await notify('epic-games: no longer signed in and not enough options set for automatic login.');
      if (!cfg.show || process.env.FGC_MINIMIZE == '1') {
        console.log('Skipping Epic Games (requires interactive login once via --show).');
        writeRunReport([], { skipped: 'login' });
        await context.close();
        process.exit(0);
      }
      if (cfg.headless) {
        console.log('Run `SHOW=1 node epic-games` to login in the opened browser.');
        await context.close(); // finishes potential recording
        process.exit(1);
      }
    };
    const email = cfg.eg_email || await prompt({ message: 'Enter email' });
    if (!email) await notifyBrowserLogin();
    else {
      // await page.click('text=Sign in with Epic Games');
      page.waitForSelector('.h_captcha_challenge iframe').then(async () => {
        console.error('Got a captcha during login (likely due to too many attempts)! You may solve it in the browser, get a new IP or try again in a few hours.');
        await notify('epic-games: got captcha during login. Please check.');
      }).catch(_ => { });
      page.waitForSelector('p:has-text("Incorrect response.")').then(async () => {
        console.error('Incorrect response for captcha!');
      }).catch(_ => { });
      await page.fill('#email', email);
      // Epic switches between a single-step (email+password) and a two-step (email, then password) login form
      if (await page.locator('button#continue').count()) await page.click('button#continue');
      const password = email && (cfg.eg_password || await prompt({ type: 'password', message: 'Enter password' }));
      if (!password) await notifyBrowserLogin();
      else {
        await page.fill('#password', password);
        // 'Sign in' for the two-step form, fall back to a generic submit for the single-step form
        await page.locator('button#sign-in, button[type="submit"]').first().click();
      }
      const error = page.locator('#form-error-message');
      error.waitFor().then(async () => {
        console.error('Login error:', await error.innerText());
        console.log('Please login in the browser!');
      }).catch(_ => { });
      // handle MFA, but don't await it
      page.waitForURL('**/id/login/mfa**').then(async () => {
        console.log('Enter the security code to continue - This appears to be a new device, browser or location. A security code has been sent to your email address at ...');
        // TODO locator for text (email or app?)
        const otp = cfg.eg_otpkey && authenticator.generate(cfg.eg_otpkey) || await prompt({ type: 'text', message: 'Enter two-factor sign in code', validate: n => n.toString().length == 6 || 'The code must be 6 digits!' }); // can't use type: 'number' since it strips away leading zeros and codes sometimes have them
        if (!otp) { // no terminal to answer in: the login wait below covers the manual input
          console.log('[SENTINEL] Введите код двухфакторной защиты Epic Games в окне браузера.');
          return;
        }
        await page.locator('input[name="code-input-0"]').pressSequentially(otp.toString());
        await page.click('button[type="submit"]');
      }).catch(_ => { });
    }
    await page.waitForURL(URL_CLAIM);
    if (!cfg.debug) context.setDefaultTimeout(cfg.timeout);
  }
  user = await page.locator('egs-navigation').getAttribute('displayname'); // 'null' if !isloggedin
  console.log(`Signed in as ${user}`);
  await markSignedIn('epic', user);
  db.data[user] ||= {};
  migrateQueryGameIds(db.data[user]);
  if (cfg.time) console.timeEnd('login');
  if (cfg.time) console.time('claim all games');

  // Detect free games
  const game_loc = page.locator('a:has(span:text-is("Free Now")), a:has(span:text-is("Бесплатно сейчас"))');
  await game_loc.last().waitFor().catch(_ => {
    // rarely there are no free games available -> catch Timeout
    // TODO would be better to wait for alternative like 'coming soon' instead of waiting for timeout
    // see https://github.com/vogler/free-games-claimer/issues/210#issuecomment-1727420943
    console.error('Seems like currently there are no free games available in your region...');
    // urls below should then be an empty list
  });
  // clicking on `game_sel` sometimes led to a 404, see https://github.com/vogler/free-games-claimer/issues/25
  // debug showed that in those cases the href was still correct, so we `goto` the urls instead of clicking.
  // Alternative: parse the json loaded to build the page https://store-site-backend-static-ipv4.ak.epicgames.com/freeGamesPromotions
  // i.e. filter data.Catalog.searchStore.elements for .promotions.promotionalOffers being set and build URL with .catalogNs.mappings[0].pageSlug or .urlSlug if not set to some wrong id like it was the case for spirit-of-the-north-f58a66 - this is also what's done here: https://github.com/claabs/epicgames-freegames-node/blob/938a9653ffd08b8284ea32cf01ac8727d25c5d4c/src/puppet/free-games.ts#L138-L213
  const urlSlugs = await Promise.all((await game_loc.elementHandles()).map(a => a.getAttribute('href')));
  const giveawayUrls = urlSlugs.map(s => 'https://store.epicgames.com' + s);
  // avoid console.log(array): util.inspect escapes the color codes and wraps strings in its own green
  console.log(`Free games:\n  ${giveawayUrls.map(u => pastelBlue(u)).join('\n  ')}`);
  // Paid games at 100% off outside the giveaway block (e.g. a publisher's own sale): claimed like the weekly ones
  let hundredOffUrls = [];
  try {
    const hundredOff = await findEpicHundredOff(page);
    scanDb.data.lastScan = new Date().toISOString();
    await scanDb.write();
    const known = new Set(giveawayUrls.map(slugFromUrl));
    const owned = g => ['claimed', 'existed', 'manual'].includes(db.data[user][g.slug]?.status);
    const extra = hundredOff.filter(g => !known.has(g.slug) && !owned(g));
    const ownedCount = hundredOff.filter(g => !known.has(g.slug) && owned(g)).length;
    if (extra.length) console.log(`Other games at 100% off:\n  ${extra.map(g => `${lavender(g.title)} ${pastelBlue(g.url)}`).join('\n  ')}`);
    else console.log(`No other games at 100% off${ownedCount ? ` (${ownedCount} already in library)` : ''}.`);
    hundredOffUrls = extra.map(g => g.url);
  } catch (err) {
    console.error(`Could not search the store for other games at 100% off: ${err.message}`);
  }
  const urls = [...giveawayUrls, ...hundredOffUrls];
  // Epic's promotions list, read once: a "Get" is clicked only if this (or the price block of the page) says the game is free
  const promoSlugs = await fetchFreePromoSlugs();

  const retriedAfterConfirm = new Set(); // one more try per game after Epic's account confirmation
  for (const url of urls) {
    if (cfg.time) console.time('claim game');
    await ensureAgeCookies(context);
    let purchaseBtn, btnText;
    try {
      await page.goto(url); // , { waitUntil: 'domcontentloaded' });
      await waitForClaimButton(page); // reloads once; a second failure ends only this game
      // Only Epic's call to action may be "Get"-clicked; the wider locator is a fallback to read the state of the page
      purchaseBtn = await locatePurchaseButton(page);
      btnText = (await purchaseBtn.innerText()).toLowerCase().trim(); // barrier to block until page is loaded
    } catch (err) {
      // A page that never shows its button (challenge, error page) must not end the run: log, keep evidence, go on
      if (isBrowserGone(err)) throw err; // nothing left to open: the outer catch ends the run at once
      console.error(claimFailureLine(null, url, err));
      await saveClaimDiagnostics(page, { screenshotPath: screenshot('failed', `${slugFromUrl(url)}_${filenamify(datetime())}.png`) });
      process.exitCode ||= 1; // unlike the other per-game failures this one leaves no db entry (the page could not be read at all), so the exit code is what makes the UI warn
      notify_games.push({ title: slugFromUrl(url), url, status: 'failed' });
      if (cfg.time) console.timeEnd('claim game');
      continue;
    }

    // Handle mature content / 18+ age verification gate automatically without hanging
    const continueLoc = page.locator('button:has-text("Continue"), button:has-text("Продолжить"), button:has-text("View Product"), button:has-text("I Understand")');
    if (await continueLoc.count() > 0) {
      console.log('  This game contains mature content recommended only for ages 18+ (Auto-Bypassing)');
      try {
        if (await page.locator('[data-testid="AgeSelect"]').count()) {
          await page.locator('#month_toggle').click({ timeout: 1000 }).catch(() => {});
          await page.locator('#month_menu li:has-text("01")').click({ timeout: 1000 }).catch(() => {});
          await page.locator('#day_toggle').click({ timeout: 1000 }).catch(() => {});
          await page.locator('#day_menu li:has-text("01")').click({ timeout: 1000 }).catch(() => {});
          await page.locator('#year_toggle').click({ timeout: 1000 }).catch(() => {});
          await page.locator('#year_menu li:has-text("1987")').click({ timeout: 1000 }).catch(() => {});
        }
        const yearSelect = page.locator('select[name*="year" i], select[id*="year" i]');
        if (await yearSelect.count() > 0) await yearSelect.first().selectOption('1990').catch(() => {});
        const monthSelect = page.locator('select[name*="month" i], select[id*="month" i]');
        if (await monthSelect.count() > 0) await monthSelect.first().selectOption({ index: 1 }).catch(() => {});
        const daySelect = page.locator('select[name*="day" i], select[id*="day" i]');
        if (await daySelect.count() > 0) await daySelect.first().selectOption({ index: 1 }).catch(() => {});
        const ageCheck = page.locator('input[type="checkbox"]:not(:checked), [role="checkbox"][aria-checked="false"]');
        if (await ageCheck.count() > 0) await ageCheck.first().click({ timeout: 1000 }).catch(() => {});
      } catch (e) {
        if (cfg.debug) console.debug('Age gate input probe:', e.message);
      }

      await page.evaluate(() => {
        try {
          document.cookie = 'egs_age_gate_dob=1990-01-01; path=/; domain=.epicgames.com';
          document.cookie = 'egs_age_gate_dob=1990-01-01; path=/; domain=store.epicgames.com';
          document.cookie = 'HasAcceptedAgeGates=USK:9007199254740991,general:18,EPIC SUGGESTED RATING:18,PEGI:18,ESRB:18,GRAC:18,Generic:18,USK:18; path=/; domain=.epicgames.com';
          document.cookie = 'HasAcceptedAgeGates=USK:9007199254740991,general:18,EPIC SUGGESTED RATING:18,PEGI:18,ESRB:18,GRAC:18,Generic:18,USK:18; path=/; domain=store.epicgames.com';
          localStorage.setItem('has_accepted_age_gate', 'true');
        } catch {}
      });

      const btn = continueLoc.first();
      let clicked = false;
      const isBtnDisabled = await btn.isDisabled().catch(() => false);
      if (!isBtnDisabled) {
        try {
          await btn.click({ timeout: 3500, delay: 111 });
          clicked = true;
          await page.waitForTimeout(1500);
        } catch {}
      }

      if (!clicked || (await continueLoc.count() > 0 && await continueLoc.first().isVisible().catch(() => false))) {
        console.log('  Refreshing page with 18+ age verification cookies...');
        await ensureAgeCookies(context);
        await page.goto(url, { waitUntil: 'domcontentloaded' });
        await page.waitForTimeout(2000);
      }
    }

    let title;
    let bundle_includes;
    if (await page.locator('span:text-is("About Bundle")').count()) {
      try {
        title = (await page.locator('span:has-text("Buy"):left-of(button[data-testid="purchase-cta-button"], button[class*="sidebarBuyButton"])').first().innerText()).replace(/Buy\s+/i, '');
      } catch {
        title = await page.locator('h1').first().innerText();
      }
      // h1 first didn't exist for bundles but now it does... However h1 would e.g. be 'Fallout® Classic Collection' instead of 'Fallout Classic Collection'
      try {
        bundle_includes = await Promise.all((await page.locator('.product-card-top-row h5').all()).map(b => b.innerText()));
      } catch (e) {
        console.error('Failed to get "Bundle Includes":', e);
      }
    } else {
      title = await page.locator('h1').first().innerText();
    }
    const game_id = epicGameId(page.url());
    const existedInDb = db.data[user][game_id];
    // A new entry starts as failed, like Fab and Unity: only a confirmed claim or a game seen in the library makes it owned
    db.data[user][game_id] ||= { title, time: datetime(), url: page.url(), status: 'failed' }; // this will be set on the initial run only!
    console.log('Current free game:', lavender(title));
    if (bundle_includes) console.log('  This bundle includes:', bundle_includes);
    const notify_game = { title, url, status: 'failed' };
    notify_games.push(notify_game); // status is updated below

    if (btnText == 'in library' || /in library|в библиотеке/i.test(btnText)) {
      console.log(pastelGreen('  Already in library! Nothing to claim.'));
      if (!existedInDb) await notify(`Game already in library: ${url}`);
      notify_game.status = 'existed';
      const entry = db.data[user][game_id];
      if (!existedInDb || !entry.status) entry.status = 'existed'; // a new entry (preset failed) or an older one without a status; never overwrites claimed
      else if (entry.status.startsWith('failed')) entry.status = 'manual'; // was failed but now it's in the library
    } else if (btnText == 'requires base game' || /requires base game|требуется базовая игра/i.test(btnText)) {
      console.log('  Requires base game! Nothing to claim.');
      notify_game.status = 'requires base game';
      if (!db.data[user][game_id].status || db.data[user][game_id].status === 'failed') db.data[user][game_id].status = 'failed:requires-base-game'; // the preset failed is replaced; claimed and existed are kept
      // The base game is not queued: an add-on is not claimed on a base game whose price nobody checked here.
      // The base game is claimed on its own when it is among the free games; the add-on then follows in the next run.
      console.log('  The base game is not queued automatically. Claim it first, then run again.');
    } else { // GET
      // Only a plain "Get" / "Получить" on a page without a paid total is clicked; "Buy Now", "$9.99" and the rest are refused
      // and only if Epic's promotions list or the price block next to the button says this game is free (unknown is refused)
      const getResult = await clickGetIfFree(purchaseBtn, btnText, page, { promoFree: promoFreeForPage(promoSlugs, page.url()) });
      if (getResult.refused) {
        recordRefusal(db.data[user][game_id], notify_game, getResult);
        if (cfg.time) console.timeEnd('claim game');
        continue;
      }
      console.log('  Not in library yet! Clicked', btnText);

      // Handle potential age-gate, content warning, device unsupported, or edition confirmation modals
      // Also handles new 2025 Epic page-level "Place Order" dialogs (no iframe): those go through the free-total gate
      const modalResult = await settleModals(page);
      if (modalResult.refused) {
        recordRefusal(db.data[user][game_id], notify_game, modalResult);
        if (cfg.time) console.timeEnd('claim game');
        continue;
      }

      // Accept End User License Agreement (only needed once): answered now, before anything else happens on this game
      await acceptEulaIfShown(page);

      // Specific checkout iframe selector (strictly excludes hCaptcha frames, waits for attached state)
      // NOTE: Epic Games updated their purchase flow in 2025+. For free games, the iframe may no longer appear.
      // New flow: click "Get" → button transitions directly to "In Library" without any iframe/modal.
      // We try the iframe with a short timeout; if it doesn't appear, fall through to the direct flow.
      const checkoutIframeSelector = '#webPurchaseContainer iframe:not([src*="hcaptcha"]):not([title*="hCaptcha"]), iframe[src*="/purchase"]:not([src*="hcaptcha"]):not([title*="hCaptcha"]), iframe[src*="checkout"]:not([src*="hcaptcha"]):not([title*="hCaptcha"])';
      let iframe = null;
      try {
        await page.waitForSelector(checkoutIframeSelector, { state: 'attached', timeout: 8000 });
        iframe = page.frameLocator(checkoutIframeSelector).first();
      } catch (err) {
        // Only "no iframe appeared in time" leads to the direct flow; any other error ends this game as failed
        if (err?.name !== 'TimeoutError') {
          console.error(`  Failed while waiting for the checkout frame: ${err.message}`);
          db.data[user][game_id].status = notify_game.status = 'failed';
          if (cfg.time) console.timeEnd('claim game');
          continue;
        }
      }
      // The EU "I Accept" runs next to the confirmation wait below and is awaited with it, so it cannot reach the next game
      let euAccept = Promise.resolve(false);
      if (iframe) {
        try {
          // skip game if unavailable in region, https://github.com/vogler/free-games-claimer/issues/46
          if (await iframe.locator(':has-text("unavailable in your region"), :has-text("недоступно в вашем регионе")').count() > 0) {
            console.error('  This product is unavailable in your region!');
            db.data[user][game_id].status = notify_game.status = 'unavailable-in-region';
            if (cfg.time) console.timeEnd('claim game');
            continue;
          }

          await enterParentalPin(iframe, cfg.eg_parentalpin, { notify });

          if (cfg.debug) await page.pause();
          if (cfg.dryrun) {
            console.log('  DRYRUN=1 -> Skip order!');
            notify_game.status = 'skipped';
            if (cfg.time) console.timeEnd('claim game');
            continue;
          }

          // Playwright clicked before button was ready to handle event, https://github.com/vogler/free-games-claimer/issues/84#issuecomment-1474346591
          // Epic renamed the checkout button from "Place Order" to "Add to library" (new "this game is free" layout) - support both languages
          const checkoutBtn = iframe.locator('button:not(:has(.payment-loading--loading))').filter({ hasText: /Add to library|Place Order|Добавить в библиотеку|Оформить заказ/i }).first();
          await checkoutBtn.waitFor({ state: 'visible', timeout: 25000 });
          // The total is read from inside the iframe: a refusal here is not a "no iframe" case, it ends this game
          const iframeOrder = await clickOnlyIfFree(checkoutBtn, iframe, { timer: page, clickOptions: { delay: 50 } });
          if (iframeOrder.refused) {
            recordRefusal(db.data[user][game_id], notify_game, iframeOrder);
            await page.screenshot({ path: screenshot('failed', `${game_id}_${filenamify(datetime())}.png`) }).catch(err => console.warn(`  Could not save a screenshot: ${err.message}`));
            if (cfg.time) console.timeEnd('claim game');
            continue;
          }

          // I Agree button is only shown for EU accounts, after the order click! https://github.com/vogler/free-games-claimer/pull/7#issuecomment-1038964872
          euAccept = acceptEuAgreement(iframe, iframe);

          const captcha = iframe.locator('#h_captcha_challenge_checkout_free_prod iframe');
          captcha.waitFor().then(async () => {
            console.error('  Got hcaptcha challenge! Lost trust due to too many login attempts? You can solve the captcha in the browser or get a new IP address.');
            await notify(`epic-games: got captcha challenge for.\nGame link: ${url}`);
          }).catch(_ => { });
          iframe.locator('.payment__errors:has-text("Failed to challenge captcha, please try again later.")').waitFor().then(async () => {
            console.error('  Failed to challenge captcha, please try again later.');
            await notify('epic-games: failed to challenge captcha. Please check.');
          }).catch(_ => { });
          page.locator('iframe[src*="arkose"], iframe[src*="talon"], iframe[title*="arkose"]').waitFor({ timeout: 5000 }).then(async () => {
            console.warn('  Got Arkose captcha challenge! Please run "ClaimGames.cmd --show --claim epic" to complete it in browser once.');
            await notify(`epic-games: got Arkose captcha challenge for ${title}. Run with SHOW=1 to solve it.`);
          }).catch(_ => { });
        } catch (err) {
          await euAccept;
          if (err?.name === 'TimeoutError') {
            // The frame had no order button in time. Nothing was clicked: the confirmation check below decides (it needs proof).
            console.log(`  The checkout frame showed no order button in time (${String(err.message).split('\n')[0]}).`);
          } else {
            console.error(`  Failed in the checkout frame: ${err.message}`);
            db.data[user][game_id].status = notify_game.status = 'failed';
            if (cfg.time) console.timeEnd('claim game');
            continue;
          }
        }
      } else {
        // No checkout iframe appeared — Epic new direct flow (2025+).
        // Epic may show a page-level "Place Order" / "Add to library" button (no iframe) before confirming.
        console.log('  No checkout iframe detected — using new Epic direct claim flow...');
        if (cfg.dryrun) {
          console.log('  DRYRUN=1 -> Skip order!');
          notify_game.status = 'skipped';
          if (cfg.time) console.timeEnd('claim game');
          continue;
        }
        // The order button of this flow lives in a dialog, with an exact order label; a promo banner
        // button elsewhere on the page is not one, and the total is read from that dialog, not from the whole page
        const { button: pageOrderBtn, source: dialogText } = pageOrderTarget(page);
        let pageOrderShown = true;
        try {
          await pageOrderBtn.waitFor({ state: 'visible', timeout: 8000 });
        } catch (err) {
          if (err?.name !== 'TimeoutError') {
            console.error(`  Failed while looking for the order dialog: ${err.message}`);
            db.data[user][game_id].status = notify_game.status = 'failed';
            if (cfg.time) console.timeEnd('claim game');
            continue;
          }
          pageOrderShown = false;
        }
        if (pageOrderShown) {
          console.log('  Found page-level order button...');
          const pageOrder = await clickOnlyIfFree(pageOrderBtn, dialogText, { clickOptions: { delay: 50 } });
          if (pageOrder.refused) {
            recordRefusal(db.data[user][game_id], notify_game, pageOrder);
            if (cfg.time) console.timeEnd('claim game');
            continue;
          }
          // I Agree button for EU accounts (page-level), after the gated order click
          euAccept = acceptEuAgreement(page, page);
        } else {
          // No order dialog — the button may already be flipping to "In Library", which the check below must see
          if (isEpicLoginPage(page.url())) {
            // "Confirm Your Account": Epic lists the remembered account before a checkout; picking it signs nothing new in
            const confirmed = await confirmEpicAccount(page, user);
            if (confirmed === 'confirmed' && !retriedAfterConfirm.has(url)) {
              console.log('  Epic asked to confirm the account: confirmed, trying this game again...');
              retriedAfterConfirm.add(url);
              notify_games.splice(notify_games.indexOf(notify_game), 1); // the second attempt reports this game
              urls.push(url);
              if (cfg.time) console.timeEnd('claim game');
              continue;
            }
            console.error(confirmed === 'password'
              ? '  Epic asks for the password to confirm the account: sign in from the store card, then run again.'
              : '  Epic asks to sign in again (account page after Get): sign in from the store card, then run again.');
            db.data[user][game_id].status = notify_game.status = 'failed:login-required';
            if (cfg.time) console.timeEnd('claim game');
            continue;
          }
          console.log('  No page-level order button — waiting for direct In Library transition...');
        }
      }
      try {
        // The confirmation differs between Epic layouts: "Thanks for your order!" on the old checkout,
        // "It's all yours" etc. on the new one, or the purchase button flipping to "In Library"
        await Promise.any([
          page.locator('text=Thanks for your order!').waitFor({ state: 'attached' }), // old checkout layout
          page.locator('text=It\'s all yours').waitFor({ state: 'attached' }),
          page.locator('text=Спасибо за заказ').waitFor({ state: 'attached' }),
          page.locator('text=Все готово').waitFor({ state: 'attached' }),
          page.locator('text=Download the Epic Games Launcher to play').waitFor({ state: 'attached' }),
          page.locator('text=Is Epic Games Launcher installed?').waitFor({ state: 'attached' }),
          page.locator('text=Загрузите программу запуска Epic Games').waitFor({ state: 'attached' }),
          page.locator('text=Your order is complete').waitFor({ state: 'attached' }),
          // (no "Claim button detached": a missing element proves nothing and resolved almost at once)
          page.waitForFunction(() => { // new layout: purchase button flips to "In Library"
            // eslint-disable-next-line no-undef
            const btn = document.querySelector('button[data-testid="purchase-cta-button"], button[class*="sidebarBuyButton"]') ||
              Array.from(document.querySelectorAll('button')).find(b => /(in library|в библиотеке)/i.test(b.textContent));
            return btn && (/in library|в библиотеке/i).test(btn.textContent);
          }),
          // Also succeed if "Get" button is gone (meaning claim completed)
          page.waitForFunction(() => {
            // eslint-disable-next-line no-undef
            const getBtn = Array.from(document.querySelectorAll('button')).find(b => /^(get|получить)$/i.test(b.textContent?.trim()));
            // eslint-disable-next-line no-undef
            const inLibBtn = Array.from(document.querySelectorAll('button')).find(b => /(in library|в библиотеке)/i.test(b.textContent));
            return !getBtn && inLibBtn;
          }),
        ]);
        db.data[user][game_id].status = 'claimed';
        db.data[user][game_id].time = datetime(); // claimed time overwrites failed/dryrun time
        await recordClaimStat('epic', { title, url }).catch(() => {});
        console.log('  Claimed successfully!');
        // context.setDefaultTimeout(cfg.timeout);
      } catch (e) {
        console.log(e);
        // console.error('  Failed to claim! Try again if NopeCHA timed out. Click the extension to see if you ran out of credits (refill after 24h). To avoid captchas try to get a new IP or set a cookie from https://www.hcaptcha.com/accessibility');
        console.error('  Could not confirm the claim (no proof that the game is in the library)! To avoid captchas try to get a new IP address; if the game is yours, the next run marks it.');
        const p = screenshot('failed', `${game_id}_${filenamify(datetime())}.png`);
        await page.screenshot({ path: p, fullPage: true });
        db.data[user][game_id].status = 'failed:unconfirmed'; // never "claimed" without proof
      }
      await euAccept; // the EU accept belongs to this game: it is finished before the next one starts
      notify_game.status = db.data[user][game_id].status; // claimed or failed

      const p = screenshot(`${game_id}.png`);
      if (!existsSync(p)) await page.screenshot({ path: p, fullPage: false }); // fullPage is quite long...
    }
    if (cfg.time) console.timeEnd('claim game');
  }
  if (cfg.time) console.timeEnd('claim all games');
} catch (error) {
  process.exitCode ||= 1;
  console.error('--- Exception:');
  console.error(error); // .toString()?
  if (error.message && process.exitCode != 130) notify(`epic-games failed: ${error.message.split('\n')[0]}`);
} finally {
  await db.write(); // write out json db
  writeRunReport(notify_games);
  if (notify_games.filter(g => g.status == 'claimed' || String(g.status).startsWith('failed')).length) { // don't notify if all have status 'existed', 'manual', 'requires base game', 'unavailable-in-region', 'skipped'
    const statsSummary = await getStatsSummary().catch(() => null);
    notify(`epic-games (${user}):<br>${html_game_list(notify_games, statsSummary)}`);
  }
}
if (cfg.debug) writeFileSync(path.resolve(cfg.dir.browser, 'cookies.json'), JSON.stringify(await context.cookies()));
if (page.video()) console.log('Recorded video:', await page.video().path());
await context.close();
