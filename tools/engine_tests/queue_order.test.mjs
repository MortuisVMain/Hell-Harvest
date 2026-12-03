// Moving an entry of the farm queue (priority_games) and fitting a game before its deadline.
// Run: node --test tools/engine_tests/queue_order.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const utils = (name) => import(pathToFileURL(path.join(ROOT, 'src', 'utils', name)).href);
const { moveQueueEntry, beforeIndex, afterIndex, stepIndex, groupRows } = await utils('queueOrder.mjs');
const { fitPosition } = await utils('queueDeadline.mjs');

const LIST = ['a', 'b', 'c', 'd', 'e', 'f'];

test('moveQueueEntry: to the top and to the end', () => {
  assert.deepEqual(moveQueueEntry(LIST, 'd', 0), ['d', 'a', 'b', 'c', 'e', 'f']);
  assert.deepEqual(moveQueueEntry(LIST, 'b', 5), ['a', 'c', 'd', 'e', 'f', 'b']);
});

test('moveQueueEntry: the index is the final position and is clamped', () => {
  assert.deepEqual(moveQueueEntry(LIST, 'a', 2), ['b', 'c', 'a', 'd', 'e', 'f']);
  assert.deepEqual(moveQueueEntry(LIST, 'e', -7), ['e', 'a', 'b', 'c', 'd', 'f']);
  assert.deepEqual(moveQueueEntry(LIST, 'a', 99), ['b', 'c', 'd', 'e', 'f', 'a']);
});

test('moveQueueEntry: a missing entry or a non-integer index returns an unchanged copy; the input is never mutated', () => {
  const input = [...LIST];
  const same = moveQueueEntry(input, 'zzz', 0);
  assert.deepEqual(same, LIST);
  assert.notEqual(same, input);
  assert.deepEqual(moveQueueEntry(input, 'a', Number.NaN), LIST);
  moveQueueEntry(input, 'c', 0);
  assert.deepEqual(input, LIST);
});

test('hidden entries keep their relative order when a visible one moves past them', () => {
  // visible rows: a, d, f (b, c, e are hidden). Drop f before d: it lands right before d, the hidden ones do not move.
  const next = moveQueueEntry(LIST, 'f', beforeIndex(LIST, 'f', 'd'));
  assert.deepEqual(next, ['a', 'b', 'c', 'f', 'd', 'e']);
  assert.deepEqual(next.filter((x) => ['b', 'c', 'e'].includes(x)), ['b', 'c', 'e']);
});

test('beforeIndex / afterIndex place the entry next to the target, from either side', () => {
  assert.deepEqual(moveQueueEntry(LIST, 'a', beforeIndex(LIST, 'a', 'd')), ['b', 'c', 'a', 'd', 'e', 'f']);
  assert.deepEqual(moveQueueEntry(LIST, 'a', afterIndex(LIST, 'a', 'd')), ['b', 'c', 'd', 'a', 'e', 'f']);
  assert.deepEqual(moveQueueEntry(LIST, 'f', beforeIndex(LIST, 'f', 'b')), ['a', 'f', 'b', 'c', 'd', 'e']);
  assert.deepEqual(moveQueueEntry(LIST, 'f', afterIndex(LIST, 'f', 'b')), ['a', 'b', 'f', 'c', 'd', 'e']);
  assert.deepEqual(moveQueueEntry(LIST, 'c', afterIndex(LIST, 'c', 'f')), ['a', 'b', 'd', 'e', 'f', 'c']);
});

test('beforeIndex / afterIndex are null for a missing entry or target, or the entry itself', () => {
  assert.equal(beforeIndex(LIST, 'zzz', 'a'), null);
  assert.equal(beforeIndex(LIST, 'a', 'zzz'), null);
  assert.equal(afterIndex(LIST, 'a', 'a'), null);
});

test('stepIndex: a visible neighbour, hidden entries in between are jumped over', () => {
  const visible = ['a', 'd', 'f'];
  // up: immediately before the previous visible row (a); down: immediately after the next visible row (f)
  assert.equal(stepIndex(LIST, 'd', visible, 'up'), 0);
  assert.deepEqual(moveQueueEntry(LIST, 'd', stepIndex(LIST, 'd', visible, 'up')), ['d', 'a', 'b', 'c', 'e', 'f']);
  assert.deepEqual(moveQueueEntry(LIST, 'd', stepIndex(LIST, 'd', visible, 'down')), ['a', 'b', 'c', 'e', 'f', 'd']);
  assert.deepEqual(moveQueueEntry(LIST, 'a', stepIndex(LIST, 'a', visible, 'down')), ['b', 'c', 'd', 'a', 'e', 'f']);
});

test('stepIndex: null at the visible edges and for an entry that is not visible', () => {
  const visible = ['a', 'd', 'f'];
  assert.equal(stepIndex(LIST, 'a', visible, 'up'), null);
  assert.equal(stepIndex(LIST, 'f', visible, 'down'), null);
  assert.equal(stepIndex(LIST, 'b', visible, 'up'), null);
});

test('groupRows: only the rows of the own group of the entry, in the order shown', () => {
  const group = { a: 'live', d: 'live', f: 'waiting', b: 'waiting' };
  const visible = ['a', 'd', 'f', 'b'];
  assert.deepEqual(groupRows(visible, (e) => group[e], 'd'), ['a', 'd']);
  assert.deepEqual(groupRows(visible, (e) => group[e], 'b'), ['f', 'b']);
  assert.deepEqual(groupRows(visible, undefined, 'b'), visible, 'no grouping: every visible row');
  assert.deepEqual(groupRows(visible, (e) => group[e], 'zzz'), [], 'an entry that is not visible has no group');
});

test('stepIndex inside a group: the group edge is an edge even when other groups follow', () => {
  const group = { a: 'live', d: 'live', f: 'waiting', b: 'waiting' };
  const visible = ['a', 'd', 'f', 'b'];
  const own = (e) => groupRows(visible, (x) => group[x], e);
  assert.equal(stepIndex(LIST, 'd', own('d'), 'down'), null, 'the last live row cannot step into the waiting group');
  assert.equal(stepIndex(LIST, 'f', own('f'), 'up'), null, 'the first waiting row cannot step into the live group');
  assert.deepEqual(moveQueueEntry(LIST, 'a', stepIndex(LIST, 'a', own('a'), 'down')), ['b', 'c', 'd', 'a', 'e', 'f']);
});

const NOW = Date.parse('2026-11-21T12:00:00Z');
const row = (key, hoursLeft, watchMinutes) => ({ key, endAtIso: new Date(NOW + hoursLeft * 3600000).toISOString(), watchMinutes });

test('fitPosition: the lowest position that still fits (jumps over as few games as possible)', () => {
  // C needs 90 min and closes in 3 h; A and B above it take 180 min. Below A and B: 270 min, too late.
  const rows = [row('A', 10, 60), row('B', 10, 120), row('C', 3, 90)];
  // behind A only: 60 + 90 = 150 min <= 180, so insertion index 1 (among [A, B]) is the lowest fit
  assert.equal(fitPosition(rows, 'C', NOW), 1);
});

test('fitPosition: the top when only the top fits', () => {
  const rows = [row('A', 48, 300), row('X', 48, 100), row('B', 6, 120), row('C', 48, 60)];
  // others: A 300, X 100, C 60. After A: 420 > 360. Only index 0 (120 min) fits
  assert.equal(fitPosition(rows, 'B', NOW), 0);
});

test('fitPosition: null when the row cannot fit even first (alone)', () => {
  assert.equal(fitPosition([row('A', 1, 120), row('B', 50, 30)], 'A', NOW), null);
});

test('fitPosition: unknown or zero watching and closed rows above add nothing', () => {
  const rows = [row('U', 1, null), row('Z', 1, 0), row('Closed', -1, 500), { key: 'N', endAtIso: null, watchMinutes: 30 }, row('B', 2, 60)];
  // only N (30 min) holds B up: 30 + 60 fits into 2 h, so the lowest fit is below every other row
  assert.equal(fitPosition(rows, 'B', NOW), 4);
});

test('fitPosition: null for an unknown key, a row without end date or without watching to do', () => {
  const rows = [row('A', 5, 60), { key: 'N', endAtIso: null, watchMinutes: 30 }, row('Z', 5, 0)];
  assert.equal(fitPosition(rows, 'nope', NOW), null);
  assert.equal(fitPosition(rows, 'N', NOW), null);
  assert.equal(fitPosition(rows, 'Z', NOW), null);
});

test('fitPosition: pinned leading rows (the game that is farming now) cannot be passed', () => {
  const rows = [row('Live', 48, 400), row('B', 6, 120)];
  // without the pin B would go first (120 min); with the farming game pinned it would wait 400 + 120 min, no fit
  assert.equal(fitPosition(rows, 'B', NOW), 0);
  assert.equal(fitPosition(rows, 'B', NOW, 1), null);
});
