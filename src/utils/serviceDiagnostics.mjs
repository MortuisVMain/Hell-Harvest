// The "service unavailable" check: reading the host's DIAGNOSTICS_RESULT message and picking an icon per status. Pure: no imports.
// Run: node --test tools/engine_tests/service_diagnostics_ui.test.mjs

const STATUSES = ['ok', 'warn', 'fail'];
/** The sections of the panel, in the order they are shown. */
export const AREA_ORDER = ['service', 'twitch', 'steam', 'giveaways', 'network', 'updates', 'settings', 'system'];

/** Status to an icon key and a class suffix; anything unknown is shown as a failure, never as success. */
export function statusView(status) {
  if (status === 'ok') return { icon: 'check', tone: 'ok' };
  if (status === 'warn') return { icon: 'alert', tone: 'warn' };
  return { icon: 'cross', tone: 'fail' };
}

const text = (v) => (typeof v === 'string' ? v : '');
const FIX_ID = /^[a-z0-9_]{1,40}$/;
/** The only fix the page carries out itself: it opens the sign-in page through the host and copies the code. */
const PAGE_FIX = 'twitch_open_code';

/** The row's fix, or null when its id is not a plain name or it has no label. */
function cleanFix(f) {
  if (!f || typeof f !== 'object' || !FIX_ID.test(text(f.id)) || !text(f.label)) return null;
  return {
    id: f.id, label: text(f.label), confirm: text(f.confirm) || null, client: f.client === true, uri: text(f.uri) || null, code: text(f.code) || null,
    auto: f.auto === true, elevated: f.elevated === true,
  };
}

const MAX_STEPS = 8;
/** The buttons beside manual steps: the host handles exactly these and nothing else. */
export const STEP_ACTION_TYPES = ['open_proxy_settings', 'open_logs_folder', 'open_disk_cleanup', 'open_app_folder', 'open_windows_security'];

/** Numbered manual steps: non-empty strings, trimmed, at most eight. */
function cleanSteps(v) {
  if (!Array.isArray(v)) return [];
  return v.filter((s) => typeof s === 'string' && s.trim()).map((s) => s.trim()).slice(0, MAX_STEPS);
}

function cleanStepActions(v) {
  if (!Array.isArray(v)) return [];
  return v
    .filter((a) => a && typeof a === 'object' && STEP_ACTION_TYPES.includes(a.type) && text(a.label))
    .map((a) => ({ label: text(a.label), type: a.type }));
}

/** The message a step button posts, or null for a type outside the fixed list. */
export function stepActionMessage(action) {
  return typeof action === 'string' && STEP_ACTION_TYPES.includes(action) ? { type: 'STEP_ACTION', action } : null;
}

const MAX_AUTO_FIXES = 20;

/** The moment of a result in epoch seconds: the host sends a number, an ISO string is parsed; anything else is unknown (null). */
function autoFixTime(v) {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (typeof v === 'string') {
    const ms = Date.parse(v);
    return Number.isFinite(ms) ? Math.floor(ms / 1000) : null;
  }
  return null;
}

/** What the background self-repair did: the newest results the service keeps, made safe to render. */
function cleanAutoFixes(v) {
  if (!Array.isArray(v)) return [];
  return v
    .filter((a) => a && typeof a === 'object' && FIX_ID.test(text(a.id)))
    .slice(0, MAX_AUTO_FIXES)
    .map((a) => ({ at: autoFixTime(a.at), id: a.id, ok: a.ok === true, message: text(a.message), done: cleanSteps(a.done) }));
}

/** Self-repair results split into fixed and failed, each newest first (the service keeps them oldest first). */
export function splitAutoFixes(fixes) {
  const newest = fixes.map((f, i) => ({ f, i })).sort((a, b) => ((b.f.at ?? -Infinity) - (a.f.at ?? -Infinity)) || (b.i - a.i)).map((x) => x.f);
  return { fixed: newest.filter((f) => f.ok), failed: newest.filter((f) => !f.ok) };
}

function cleanCheck(x) {
  const status = STATUSES.includes(x.status) ? x.status : (x.ok === true ? 'ok' : 'fail');
  return {
    id: x.id,
    status,
    area: AREA_ORDER.includes(x.area) ? x.area : 'service',
    title: text(x.title),
    detail: text(x.detail),
    advice: text(x.advice),
    action: x.action === 'close_other' ? 'close_other' : null,
    pid: Number.isInteger(x.pid) && x.pid > 0 ? x.pid : null,
    fix: cleanFix(x.fix),
    steps: cleanSteps(x.steps),
    stepActions: cleanStepActions(x.stepActions),
  };
}

/** The host message made safe to render, or null when it is some other message. */
export function parseDiagnosticsMessage(data) {
  if (!data || typeof data !== 'object' || data.type !== 'DIAGNOSTICS_RESULT') return null;
  const checks = Array.isArray(data.checks)
    ? data.checks.filter((x) => x && typeof x === 'object' && typeof x.id === 'string').map(cleanCheck)
    : [];
  return { checks, report: text(data.report), error: typeof data.error === 'string' && data.error ? data.error : null, autoFixes: cleanAutoFixes(data.autoFixes) };
}

/** The worst status of the list: fail, then warn, else ok. */
export function overallStatus(checks) {
  if (checks.some((c) => c.status === 'fail')) return 'fail';
  if (checks.some((c) => c.status === 'warn')) return 'warn';
  return 'ok';
}

/** Rows grouped by area in the fixed order; an area without rows is left out. */
export function groupChecks(checks) {
  return AREA_ORDER
    .map((area) => ({ area, checks: checks.filter((c) => (AREA_ORDER.includes(c.area) ? c.area : 'service') === area) }))
    .filter((g) => g.checks.length > 0);
}

/** How many rows are failures and how many warnings. */
export function countProblems(checks) {
  return { fail: checks.filter((c) => c.status === 'fail').length, warn: checks.filter((c) => c.status === 'warn').length };
}

/** The page runs inside the WebView2 host only there the check can run. */
export function hostAvailable(win) {
  return Boolean(win && win.chrome && win.chrome.webview && typeof win.chrome.webview.postMessage === 'function');
}

/**
 * What pressing a fix button does, or null for nothing (a check or fix is already running, no fix, an id that is not a plain name).
 * confirm is the question to ask first (null for a harmless fix); messages go to the host; copy is the text to put on the clipboard.
 * The page sends only the fix id: the service decides what that id means, the host checks the address before opening it.
 */
export function planFix(fix, busy) {
  if (!fix || busy || typeof fix.id !== 'string' || !FIX_ID.test(fix.id)) return null;
  if (fix.id === PAGE_FIX) {
    if (fix.client !== true || !fix.uri) return null;
    return { confirm: null, messages: [{ type: 'OPEN_TWITCH_ACTIVATE', uri: fix.uri }], copy: fix.code || null };
  }
  if (fix.client === true) return null;
  return { confirm: fix.confirm || null, messages: [{ type: 'HEALTH_FIX', id: fix.id }], copy: null };
}

/** The host's FIX_RESULT message made safe to render, or null when it is some other message. */
export function parseFixResult(data) {
  if (!data || typeof data !== 'object' || data.type !== 'FIX_RESULT' || typeof data.id !== 'string') return null;
  const ok = data.ok === true;
  return { id: data.id, ok, message: text(data.message), restart: ok && data.restart === true, done: cleanSteps(data.done), steps: cleanSteps(data.steps) };
}

/** The notice belongs to a row when that row offers the fix it is about. */
export function noticeFor(check, notice) {
  return Boolean(notice && check && check.fix && check.fix.id === notice.id);
}

/** True when no row offers the fix any more (it worked), so the notice is shown on its own. */
export function noticeOrphan(checks, notice) {
  return Boolean(notice) && !checks.some((c) => noticeFor(c, notice));
}

/** The app restart is offered after a fix that worked and takes effect only after one. */
export function restartOffered(notice) {
  return Boolean(notice && notice.ok && notice.restart);
}

/** Every button of the panel waits while a check runs or any fix is in progress. */
export function controlsBusy(running, fixing) {
  return Boolean(running || fixing);
}

/**
 * "Fix all": every non-client fix of a row that is not ok, once per fix id, in the order of the rows.
 * confirm is one question listing each fix label with its own confirm text; null when there is nothing to run or something already runs.
 */
export function planFixAll(checks, busy) {
  if (busy) return null;
  const items = [];
  for (const c of checks) {
    const fix = c.status !== 'ok' ? c.fix : null;
    if (!fix || fix.client === true || fix.id === PAGE_FIX || !FIX_ID.test(fix.id) || items.some((i) => i.id === fix.id)) continue;
    items.push({ id: fix.id, label: fix.label, confirm: fix.confirm || null, elevated: fix.elevated === true });
  }
  if (items.length === 0) return null;
  const parts = items.map((i) => (i.confirm ? `${i.label}: ${i.confirm}` : i.label));
  return { items, parts, confirm: parts.map((p) => `• ${p}`).join('\n'), queue: items.map((i) => i.id) };
}

/** The state of a fix-all run that has not sent anything yet. */
export function initFixAll(plan) {
  return { queue: plan.queue, labels: Object.fromEntries(plan.items.map((i) => [i.id, i.label])), results: [], cancelled: false };
}

/** Cancel stops the run after the fix that is running now. */
export function cancelFixAll(state) {
  return { ...state, cancelled: true };
}

/**
 * The FIX_RESULT of the fix that runs now: records it and says which fix goes next (null: the run is over, because the queue
 * is empty or it was cancelled). A result for a fix that is not the current one changes nothing (ignored: true).
 */
export function nextFixAllStep(state, fixResult) {
  const current = state.queue[state.results.length];
  if (!fixResult || current === undefined || fixResult.id !== current) return { state, next: null, done: false, ignored: true };
  const entry = { id: current, label: state.labels[current] || current, ok: fixResult.ok, restart: fixResult.restart === true, message: fixResult.message, done: fixResult.done || [], steps: fixResult.steps || [] };
  const after = { ...state, results: [...state.results, entry] };
  const next = after.cancelled ? undefined : after.queue[after.results.length];
  return { state: after, next: next ?? null, done: next === undefined, ignored: false };
}

/**
 * What the run achieved: fixed and failed labels, those that apply only after a restart (needsRestart: any of them), and what the user still has to do, taken from the rows that are not ok
 * after the final recheck (the row's own steps, else the steps its fix reported).
 */
export function fixAllSummary(results, finalChecks) {
  const fixed = results.filter((r) => r.ok && !r.restart).map((r) => r.label);
  const pendingRestart = results.filter((r) => r.ok && r.restart).map((r) => r.label);
  const failed = results.filter((r) => !r.ok).map((r) => ({ label: r.label, message: r.message }));
  const leftSteps = [];
  for (const c of finalChecks) {
    if (c.status === 'ok') continue;
    const own = c.steps && c.steps.length ? c.steps : (results.find((r) => c.fix && r.id === c.fix.id)?.steps ?? []);
    if (own.length) leftSteps.push({ title: c.title, steps: own });
  }
  return { fixed, pendingRestart, needsRestart: pendingRestart.length > 0, failed, leftSteps };
}
