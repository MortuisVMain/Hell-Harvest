// Epic product pages: waiting for the purchase button, finding it in either page design, and keeping a failure local to one game.
import { CTA_SELECTOR } from './orders.js';

/** The whole label of Epic's free call to action. A longer label ("Get Epic Games Launcher") is not it. */
const GET_LABEL = /^\s*(?:get|получить)\s*$/i;
const MAX_BUTTONS = 15;
const RETRY_TIMEOUT_MS = 20000;

const firstLine = err => String(err?.message ?? err).split(/\r?\n/)[0];

/**
 * Waits until the page shows a purchase button with a text. The first wait uses the context's default timeout; if it
 * fails (a challenge or error page, a slow load) the page is reloaded once and waited for again, shorter.
 * A second failure is thrown, the caller decides what it means for the run.
 */
export const waitForClaimButton = async (page, { retryTimeout = RETRY_TIMEOUT_MS, warn = console.warn } = {}) => {
  // when loading, the button text is empty -> need to wait for some text {'get', 'in library', 'requires base game', 'получить', 'в библиотеке'}
  const ready = () => {
    // eslint-disable-next-line no-undef
    const btn = document.querySelector('button[data-testid="purchase-cta-button"], button[class*="sidebarBuyButton"]') ||
      // eslint-disable-next-line no-undef
      Array.from(document.querySelectorAll('button')).find(b => /(get|получить|in library|в библиотеке|requires base game)/i.test(b.textContent));
    return btn && btn.textContent.trim().length > 0 && btn.textContent.trim() != 'Loading';
  };
  try {
    await page.waitForFunction(ready);
  } catch (err) {
    warn(`  The claim button did not show up (${firstLine(err)}); reloading the page once...`);
    await page.reload();
    await page.waitForFunction(ready, undefined, { timeout: retryTimeout });
  }
};

/** A button that states what the page offers instead of a free claim: owned, add-on, paid or priced.
 * Not "Add to Cart": Epic shows it beside a free "Get" too, so it says nothing about the page. */
const STATE_LABEL = /^\s*(?:in library|в библиотеке|requires base game|требуется базовая игра|buy now|buy|купить сейчас|купить|pre-?purchase)\s*$|[$€£¥₽₹]\s*\d|\d[\d.,\s]*[$€£¥₽₹]|\d+[.,]\d{2}/i;

/**
 * Epic's purchase button: the old call-to-action selector if the page has it. Without it (new design: no test id,
 * hashed classes) a state button (In Library, Requires base game, Buy, a price) is the page's main button; only if
 * there is none, the single button whose whole label is Get / Получить. Two or more of those are ambiguous (an add-on
 * or recommendation card may be one): this throws and nothing is clicked. The wide text match is the last resort,
 * to read the page state. Whatever is returned still goes through clickGetIfFree, which re-reads the exact label and
 * demands proof of "free".
 */
export const locatePurchaseButton = async page => {
  const cta = page.locator(CTA_SELECTOR).first();
  if (await cta.count()) return cta;
  const state = page.locator('button').filter({ hasText: STATE_LABEL }).first();
  if (await state.count()) return state;
  const getButtons = page.locator('button').filter({ hasText: GET_LABEL });
  const gets = await getButtons.count();
  if (gets > 1) throw new Error(`${gets} buttons say "Get" and none is Epic's call to action; nothing was clicked`);
  if (gets === 1) return getButtons.first();
  return page.locator('button:has-text("Get"), button:has-text("Получить"), button:has-text("In Library"), button:has-text("В библиотеке")').first();
};

/** The browser, context or page is gone: every later page would only wait for its timeout, so the run must end. */
export const isBrowserGone = err => /has been closed|Target closed|Browser closed/i.test(String(err?.message ?? err));

/** Url, title and the first visible button texts of the page; unreadable parts come back as a reason, never as an error. */
export const describePage = async page => {
  const url = (() => { try { return page.url(); } catch (err) { return `(unreadable: ${firstLine(err)})`; } })();
  let title;
  try {
    title = await page.title();
  } catch (err) {
    title = `(unreadable: ${firstLine(err)})`;
  }
  let buttons = [];
  try {
    buttons = await page.evaluate(max => Array.from(
      // eslint-disable-next-line no-undef
      document.querySelectorAll('button'), b => (b.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean).slice(0, max), MAX_BUTTONS);
  } catch (err) {
    console.warn(`  Cannot list the buttons of the page: ${firstLine(err)}`);
  }
  return { url, title, buttons: buttons.slice(0, MAX_BUTTONS) };
};

/** Saves a screenshot and logs where the run is stuck (url, title, button texts); no cookies, no page content. */
export const saveClaimDiagnostics = async (page, { screenshotPath, log = console.log, warn = console.warn } = {}) => {
  const { url, title, buttons } = await describePage(page);
  log(`  Page: ${url}`);
  log(`  Title: ${title}`);
  log(`  Buttons: ${buttons.length ? buttons.map(b => `"${b}"`).join(', ') : '(none)'}`);
  try {
    await page.screenshot({ path: screenshotPath, fullPage: true });
    log(`  Screenshot: ${screenshotPath}`);
  } catch (err) {
    warn(`  Could not save a screenshot: ${firstLine(err)}`);
  }
};

/** The log line for a game whose page could not be used. */
export const claimFailureLine = (title, url, err) => `  Could not open the claim button for ${title || url}: ${firstLine(err)}`;
