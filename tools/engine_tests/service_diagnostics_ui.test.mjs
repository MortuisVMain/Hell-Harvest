// Pure functions of the "service unavailable" check. Run: node --test tools/engine_tests/service_diagnostics_ui.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const { statusView, parseDiagnosticsMessage, overallStatus, hostAvailable, groupChecks, countProblems, AREA_ORDER } =
  await import(pathToFileURL(path.join(ROOT, 'src', 'utils', 'serviceDiagnostics.mjs')).href);

const c = (over) => ({ id: 'api', status: 'ok', title: 'T', detail: 'D', advice: '', ...over });

test('each status has its own icon and tone, an unknown one is a failure', () => {
  assert.deepEqual(statusView('ok'), { icon: 'check', tone: 'ok' });
  assert.deepEqual(statusView('warn'), { icon: 'alert', tone: 'warn' });
  assert.deepEqual(statusView('fail'), { icon: 'cross', tone: 'fail' });
  assert.deepEqual(statusView('???'), { icon: 'cross', tone: 'fail' });
  assert.deepEqual(statusView(undefined), { icon: 'cross', tone: 'fail' });
});

test('only a DIAGNOSTICS_RESULT message is read', () => {
  assert.equal(parseDiagnosticsMessage(null), null);
  assert.equal(parseDiagnosticsMessage('x'), null);
  assert.equal(parseDiagnosticsMessage({ type: 'CLOSE_ACTION' }), null);
  const r = parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [c()], report: 'R' });
  assert.deepEqual([r.checks.length, r.report, r.error], [1, 'R', null]);
});

test('a thin or broken message is filled in, rows that are not checks are dropped', () => {
  const r = parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [c(), null, 5, {}, { id: 3 }] });
  assert.equal(r.checks.length, 1);
  assert.equal(r.report, '');
  assert.equal(parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT' }).checks.length, 0);
  assert.equal(parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', error: 'boom' }).error, 'boom');
});

test('status falls back to the ok flag, then to failure', () => {
  assert.equal(parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [{ id: 'a', ok: true }] }).checks[0].status, 'ok');
  assert.equal(parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [{ id: 'a' }] }).checks[0].status, 'fail');
});

test('only the close_other action with a real pid survives', () => {
  const [a, b, d] = parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [
    c({ action: 'close_other', pid: 42 }), c({ id: 'b', action: 'rm -rf', pid: 7 }), c({ id: 'd', action: 'close_other', pid: -1 }),
  ] }).checks;
  assert.deepEqual([a.action, a.pid], ['close_other', 42]);
  assert.deepEqual([b.action, b.pid], [null, 7]);
  assert.deepEqual([d.action, d.pid], ['close_other', null]);
});

test('the worst status wins', () => {
  assert.equal(overallStatus([c(), c({ status: 'warn' })]), 'warn');
  assert.equal(overallStatus([c({ status: 'warn' }), c({ status: 'fail' })]), 'fail');
  assert.equal(overallStatus([]), 'ok');
});

test('the host exists only with chrome.webview.postMessage', () => {
  assert.equal(hostAvailable(undefined), false);
  assert.equal(hostAvailable({}), false);
  assert.equal(hostAvailable({ chrome: { webview: {} } }), false);
  assert.equal(hostAvailable({ chrome: { webview: { postMessage() {} } } }), true);
});

test('every check carries an area, a missing or unknown one is the service area', () => {
  const r = parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [c({ area: 'twitch' }), c({ id: 'b' }), c({ id: 'd', area: 'mars' })] });
  assert.deepEqual(r.checks.map((x) => x.area), ['twitch', 'service', 'service']);
});

test('rows are grouped by area in a fixed order, empty areas are left out', () => {
  assert.deepEqual(AREA_ORDER, ['service', 'twitch', 'steam', 'giveaways', 'network', 'updates', 'settings', 'system']);
  const checks = [c({ id: 'a', area: 'system' }), c({ id: 'b', area: 'twitch' }), c({ id: 'c', area: 'service' }), c({ id: 'd', area: 'twitch' }), c({ id: 'e', area: 'network' })];
  const groups = groupChecks(checks);
  assert.deepEqual(groups.map((g) => g.area), ['service', 'twitch', 'network', 'system']);
  assert.deepEqual(groups[1].checks.map((x) => x.id), ['b', 'd']);
  assert.deepEqual(groupChecks([]), []);
});

test('a row of an area the page does not know is shown under the service group, not lost', () => {
  const groups = groupChecks([c({ id: 'x', area: 'mars' })]);
  assert.deepEqual(groups.map((g) => [g.area, g.checks.length]), [['service', 1]]);
});

test('problems are counted per status', () => {
  assert.deepEqual(countProblems([c(), c({ status: 'warn' }), c({ status: 'warn' }), c({ status: 'fail' })]), { fail: 1, warn: 2 });
  assert.deepEqual(countProblems([]), { fail: 0, warn: 0 });
});

// ---- stage 2: one-click fixes (pure logic of the buttons, the confirm and the notices) ----
const fx = await import(pathToFileURL(path.join(ROOT, 'src', 'utils', 'serviceDiagnostics.mjs')).href);
const fix = (over) => ({ id: 'cache_clear', label: 'Clear', confirm: null, client: false, uri: null, code: null, ...over });

test('a fix with a confirm text carries it and sends only its id to the host', () => {
  const plan = fx.planFix(fix({ id: 'logs_trim', confirm: 'Old logs will be deleted' }), false);
  assert.deepEqual(plan, { confirm: 'Old logs will be deleted', messages: [{ type: 'HEALTH_FIX', id: 'logs_trim' }], copy: null });
});

test('a harmless fix has no confirm and needs no question', () => {
  assert.equal(fx.planFix(fix(), false).confirm, null);
});

test('nothing is planned while a check or another fix is running', () => {
  assert.equal(fx.planFix(fix(), true), null);
});

test('no fix, no plan', () => {
  assert.equal(fx.planFix(null, false), null);
  assert.equal(fx.planFix(undefined, false), null);
});

test('the Twitch page fix opens the page through the host and copies the code, it never asks the service', () => {
  const plan = fx.planFix(fix({ id: 'twitch_open_code', client: true, uri: 'https://www.twitch.tv/activate', code: 'ABCD-EFGH' }), false);
  assert.deepEqual(plan, { confirm: null, messages: [{ type: 'OPEN_TWITCH_ACTIVATE', uri: 'https://www.twitch.tv/activate' }], copy: 'ABCD-EFGH' });
  const noCode = fx.planFix(fix({ id: 'twitch_open_code', client: true, uri: 'https://www.twitch.tv/activate' }), false);
  assert.equal(noCode.copy, null);
  assert.equal(fx.planFix(fix({ id: 'twitch_open_code', client: true, uri: 'https://www.twitch.tv/activate', code: 'A' }), true), null);
});

test('a page-side flag on any other fix id does nothing: only the known id runs on the page', () => {
  assert.equal(fx.planFix(fix({ id: 'format_c', client: true, uri: 'https://x' }), false), null);
});

test('a fix id that is not a plain name is never sent', () => {
  for (const id of ['', 'A', 'rm -rf', 'a'.repeat(41), '../x', 'x"y', 5, null]) assert.equal(fx.planFix(fix({ id }), false), null, String(id));
});

test('rows carry a clean fix and drop a broken one', () => {
  const r = parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [
    c({ id: 'a', fix: { id: 'logs_trim', label: 'Trim', confirm: 'Sure?' } }),
    c({ id: 'b', fix: { id: 'twitch_open_code', label: 'Open', client: true, uri: 'https://www.twitch.tv/activate', code: 'AB-CD' } }),
    c({ id: 'd', fix: { id: 'bad id', label: 'x' } }),
    c({ id: 'e', fix: { id: 'cache_clear' } }),
    c({ id: 'f', fix: 'cache_clear' }),
    c({ id: 'g' }),
  ] });
  const [a, b, d, e, f, g] = r.checks;
  assert.deepEqual(a.fix, { id: 'logs_trim', label: 'Trim', confirm: 'Sure?', client: false, uri: null, code: null, auto: false, elevated: false });
  assert.deepEqual([b.fix.client, b.fix.uri, b.fix.code], [true, 'https://www.twitch.tv/activate', 'AB-CD']);
  assert.deepEqual([d.fix, e.fix, f.fix, g.fix], [null, null, null, null]);
});

test('only a FIX_RESULT message is read as a fix result', () => {
  assert.equal(fx.parseFixResult(null), null);
  assert.equal(fx.parseFixResult({ type: 'DIAGNOSTICS_RESULT' }), null);
  assert.equal(fx.parseFixResult({ type: 'FIX_RESULT' }), null);
  assert.deepEqual(fx.parseFixResult({ type: 'FIX_RESULT', id: 'cache_clear', ok: true, message: 'Done', restart: false }), { id: 'cache_clear', ok: true, message: 'Done', restart: false, done: [], steps: [] });
  assert.deepEqual(fx.parseFixResult({ type: 'FIX_RESULT', id: 'x', ok: 'yes', message: 5, restart: true }), { id: 'x', ok: false, message: '', restart: false, done: [], steps: [] });
  assert.equal(fx.parseFixResult({ type: 'FIX_RESULT', id: 'webview_reset', ok: true, message: 'm', restart: true }).restart, true);
});

test('the notice shows on the rows that offer that fix, and on its own when no row does any more', () => {
  const notice = { id: 'cache_clear', ok: true, message: 'Done', restart: false };
  const rows = [c({ id: 'a', fix: fix() }), c({ id: 'b', fix: fix({ id: 'logs_trim' }) }), c({ id: 'd' })];
  assert.deepEqual(rows.map((r) => fx.noticeFor(r, notice)), [true, false, false]);
  assert.equal(fx.noticeOrphan(rows, notice), false);
  assert.equal(fx.noticeOrphan([rows[1], rows[2]], notice), true);
  assert.equal(fx.noticeOrphan(rows, null), false);
  assert.equal(fx.noticeFor(rows[0], null), false);
});

test('the restart is offered only after a successful fix that asks for it', () => {
  assert.equal(fx.restartOffered({ id: 'a', ok: true, message: '', restart: true }), true);
  assert.equal(fx.restartOffered({ id: 'a', ok: true, message: '', restart: false }), false);
  assert.equal(fx.restartOffered({ id: 'a', ok: false, message: '', restart: true }), false);
  assert.equal(fx.restartOffered(null), false);
});

test('buttons are disabled while a check or any fix runs', () => {
  assert.equal(fx.controlsBusy(false, null), false);
  assert.equal(fx.controlsBusy(true, null), true);
  assert.equal(fx.controlsBusy(false, 'cache_clear'), true);
});

const row = (id, over = {}) => c({ id, status: 'fail', title: `Row ${id}`, ...over });
const parse = (checks) => parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks }).checks;

test('cleanCheck keeps steps (strings, trimmed, at most 8), stepActions of the fixed types only, fix.auto and fix.elevated', () => {
  const [a] = parse([row('a', {
    steps: [' one ', '', 5, 'two', 'x3', 'x4', 'x5', 'x6', 'x7', 'x8', 'x9'],
    stepActions: [{ label: 'Proxy', type: 'open_proxy_settings' }, { label: 'Bad', type: 'run_cmd' }, { label: '', type: 'open_logs_folder' }, null],
    fix: { id: 'net_repair', label: 'Fix', auto: true, elevated: true },
  })]);
  assert.deepEqual(a.steps, ['one', 'two', 'x3', 'x4', 'x5', 'x6', 'x7', 'x8']);
  assert.deepEqual(a.stepActions, [{ label: 'Proxy', type: 'open_proxy_settings' }]);
  assert.deepEqual([a.fix.auto, a.fix.elevated], [true, true]);
  const [b] = parse([row('b', { steps: 'not a list', stepActions: 'x', fix: { id: 'net_repair', label: 'Fix', auto: 'yes', elevated: 1 } })]);
  assert.deepEqual([b.steps, b.stepActions, b.fix.auto, b.fix.elevated], [[], [], false, false]);
});

test('the STEP_ACTION message is built only for the fixed types', () => {
  for (const t of ['open_proxy_settings', 'open_logs_folder', 'open_disk_cleanup', 'open_app_folder', 'open_windows_security']) {
    assert.deepEqual(fx.stepActionMessage(t), { type: 'STEP_ACTION', action: t });
  }
  for (const bad of ['cmd.exe', 'open_proxy_settings ', '', null, undefined, 5, {}]) assert.equal(fx.stepActionMessage(bad), null);
});

test('parseFixResult keeps done and steps as clean string lists', () => {
  const r = fx.parseFixResult({ type: 'FIX_RESULT', id: 'disk_cleanup', ok: true, message: 'm', done: ['Removed 3 logs', 7], steps: [' Run cleanmgr '] });
  assert.deepEqual([r.done, r.steps], [['Removed 3 logs'], ['Run cleanmgr']]);
});

test('autoFixes are parsed into a sanitized list of at most 20', () => {
  const many = Array.from({ length: 25 }, (_, i) => ({ at: 1000 + i, id: 'net_repair', ok: true, message: 'm', done: ['d'] }));
  const bad = [null, 3, { id: 'Bad Id!' }, { id: 'logs_trim', at: 'x', ok: 'yes', message: 5, done: 'no' }];
  const r = parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [], autoFixes: [...bad, ...many] });
  assert.equal(r.autoFixes.length, 20);
  assert.deepEqual(r.autoFixes[0], { at: null, id: 'logs_trim', ok: false, message: '', done: [] });
  assert.deepEqual(parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT' }).autoFixes, []);
});

test('planFixAll lists each non-client fix once, skips ok rows and client fixes, and is null when busy or empty', () => {
  const checks = [
    row('a', { fix: fix({ id: 'logs_trim', label: 'Trim', confirm: 'Delete old logs?' }) }),
    row('b', { fix: fix({ id: 'logs_trim', label: 'Trim again' }) }),
    row('d', { fix: fix({ id: 'twitch_open_code', label: 'Open', client: true, uri: 'https://x' }) }),
    row('e', { fix: fix({ id: 'steam_start', label: 'Start Steam', client: true }) }),
    c({ id: 'f', status: 'ok', fix: fix({ id: 'net_repair', label: 'Net' }) }),
    row('g', { fix: fix({ id: 'time_resync', label: 'Time', elevated: true }) }),
    row('h'),
  ];
  const plan = fx.planFixAll(checks, false);
  assert.deepEqual(plan.queue, ['logs_trim', 'time_resync']);
  assert.deepEqual(plan.parts, ['Trim: Delete old logs?', 'Time']);
  assert.equal(plan.confirm, '• Trim: Delete old logs?\n• Time');
  assert.equal(plan.items[1].elevated, true);
  assert.equal(fx.planFixAll(checks, true), null);
  assert.equal(fx.planFixAll([row('h'), c()], false), null);
});

test('a fix-all run goes through the queue one result at a time, ignores strangers, and stops after cancel', () => {
  const plan = fx.planFixAll([row('a', { fix: fix({ id: 'one', label: 'One' }) }), row('b', { fix: fix({ id: 'two', label: 'Two' }) }), row('d', { fix: fix({ id: 'three', label: 'Three' }) })], false);
  let state = fx.initFixAll(plan);
  const res = (id, ok, extra = {}) => ({ id, ok, message: `${id} msg`, restart: false, done: [], steps: [], ...extra });
  assert.equal(fx.nextFixAllStep(state, res('two', true)).ignored, true);
  let step = fx.nextFixAllStep(state, res('one', true));
  assert.deepEqual([step.next, step.done, step.ignored], ['two', false, false]);
  state = step.state;
  state = fx.cancelFixAll(state);
  step = fx.nextFixAllStep(state, res('two', false, { steps: ['Do it by hand'] }));
  assert.deepEqual([step.next, step.done], [null, true]);
  assert.deepEqual(step.state.results.map((r) => [r.label, r.ok]), [['One', true], ['Two', false]]);

  step = fx.nextFixAllStep(fx.initFixAll(plan), res('one', true));
  step = fx.nextFixAllStep(step.state, res('two', true));
  step = fx.nextFixAllStep(step.state, res('three', true));
  assert.deepEqual([step.next, step.done], [null, true]);
});

test('fixAllSummary splits fixed and failed and lists the steps of rows that are still not ok', () => {
  const results = [
    { id: 'one', label: 'One', ok: true, message: '', done: [], steps: [] },
    { id: 'two', label: 'Two', ok: false, message: 'denied', done: [], steps: ['Approve UAC'] },
    { id: 'three', label: 'Three', ok: true, message: '', done: [], steps: ['Then reboot'] },
  ];
  const finalChecks = [
    c({ id: 'a', status: 'ok', fix: fix({ id: 'one' }) }),
    row('b', { fix: fix({ id: 'two' }) }),
    row('d', { steps: ['Own step'], fix: fix({ id: 'three' }) }),
    row('e', { steps: ['Other'], status: 'ok' }),
  ];
  const s = fx.fixAllSummary(results, finalChecks);
  assert.deepEqual(s.fixed, ['One', 'Three']);
  assert.deepEqual(s.failed, [{ label: 'Two', message: 'denied' }]);
  assert.deepEqual(s.leftSteps, [{ title: 'Row b', steps: ['Approve UAC'] }, { title: 'Row d', steps: ['Own step'] }]);
});

test('a fix-all run keeps restart per result, and a fix that applies only after a restart is not listed as fixed', () => {
  const plan = fx.planFixAll([row('a', { fix: fix({ id: 'one', label: 'One' }) }), row('b', { fix: fix({ id: 'two', label: 'Two' }) })], false);
  const res = (id, restart) => ({ id, ok: true, message: '', restart, done: [], steps: [] });
  let step = fx.nextFixAllStep(fx.initFixAll(plan), res('one', false));
  step = fx.nextFixAllStep(step.state, res('two', true));
  assert.deepEqual(step.state.results.map((r) => r.restart), [false, true]);
  const s = fx.fixAllSummary(step.state.results, []);
  assert.deepEqual([s.fixed, s.pendingRestart, s.needsRestart], [['One'], ['Two'], true]);
  assert.equal(fx.fixAllSummary([{ id: 'one', label: 'One', ok: true, restart: false, message: '', done: [], steps: [] }], []).needsRestart, false);
  assert.equal(fx.fixAllSummary([{ id: 'one', label: 'One', ok: false, restart: true, message: 'no', done: [], steps: [] }], []).needsRestart, false);
});

test('autoFixes at accepts epoch seconds and an ISO string, anything else is unknown', () => {
  const at = (v) => parseDiagnosticsMessage({ type: 'DIAGNOSTICS_RESULT', checks: [], autoFixes: [{ id: 'net_repair', at: v, ok: true }] }).autoFixes[0].at;
  assert.equal(at(1700000000), 1700000000);
  assert.equal(at('2023-11-14T22:13:20Z'), 1700000000);
  assert.equal(at('2023-11-14T22:13:20.900Z'), 1700000000);
  assert.equal(at('yesterday'), null);
  assert.equal(at(NaN), null);
  assert.equal(at(undefined), null);
});

test('splitAutoFixes separates successes from failures, newest first', () => {
  const f = (id, at, ok) => ({ at, id, ok, message: '', done: [] });
  const r = fx.splitAutoFixes([f('net_repair', 10, true), f('logs_trim', 30, false), f('giveaways_reinstall', 20, true), f('net_repair', 40, false)]);
  assert.deepEqual(r.fixed.map((x) => x.at), [20, 10]);
  assert.deepEqual(r.failed.map((x) => x.at), [40, 30]);
  const unknown = fx.splitAutoFixes([f('net_repair', null, true), f('logs_trim', null, true)]);
  assert.deepEqual(unknown.fixed.map((x) => x.id), ['logs_trim', 'net_repair'], 'without a time the later one is newer');
});
