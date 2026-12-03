// Moving entries of the farm queue (settings.priority_games: game names and reward:<id> keys).
// The list on screen is often a filtered subset of it, so every move is computed on the FULL list: the entry lands next to a
// visible neighbour and the hidden entries keep their relative order.

/** A copy of list with entry placed at toIndex (the position it ends up at, clamped). An unchanged copy when entry is missing. */
export function moveQueueEntry(list, entry, toIndex) {
  const from = list.indexOf(entry);
  if (from === -1 || !Number.isInteger(toIndex)) return [...list];
  const rest = list.filter((_, i) => i !== from);
  rest.splice(Math.min(Math.max(toIndex, 0), rest.length), 0, entry);
  return rest;
}

// the position of target once entry is taken out of the list, or null when either is missing or they are the same entry
function targetIndex(list, entry, target) {
  if (entry === target || !list.includes(entry)) return null;
  const at = list.filter((e) => e !== entry).indexOf(target);
  return at === -1 ? null : at;
}

/** toIndex that places entry immediately before target in the full list; null when impossible. */
export function beforeIndex(list, entry, target) {
  return targetIndex(list, entry, target);
}

/** toIndex that places entry immediately after target in the full list; null when impossible. */
export function afterIndex(list, entry, target) {
  const at = targetIndex(list, entry, target);
  return at === null ? null : at + 1;
}

/** toIndex for one step through the visible rows: 'up' goes before the previous visible row, 'down' after the next one. Null at the edges. */
export function stepIndex(list, entry, visible, direction) {
  const at = visible.indexOf(entry);
  if (at === -1) return null;
  if (direction === 'up') return at === 0 ? null : beforeIndex(list, entry, visible[at - 1]);
  return at === visible.length - 1 ? null : afterIndex(list, entry, visible[at + 1]);
}

/** The visible rows of the group the entry belongs to, in the order shown (all of them without a groupOf). Empty when the entry is not visible. */
export function groupRows(visible, groupOf, entry) {
  if (!visible.includes(entry)) return [];
  if (!groupOf) return [...visible];
  const group = groupOf(entry);
  return visible.filter((e) => groupOf(e) === group);
}
