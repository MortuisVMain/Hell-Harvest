// Queue games whose campaign closes before the queue gets to finish them. Mirrors core/utils.py queue_deadline_risks.
// rows: queue order, { key, endAtIso, watchMinutes }. Games are farmed one at a time, so each waits for the watching
// still needed by every game above it. Unknown or zero watching adds nothing and is never flagged. An estimate.
// Returns Map key -> { watchMinutes, aheadMinutes, msLeft, alone } for late rows only.
export function queueDeadlineRisks(rows, now) {
  const risks = new Map();
  let ahead = 0;
  for (const row of rows) {
    const watch = typeof row.watchMinutes === 'number' && Number.isFinite(row.watchMinutes) ? row.watchMinutes : 0;
    if (watch <= 0) continue;
    const end = row.endAtIso ? new Date(row.endAtIso).getTime() : NaN;
    if (!Number.isNaN(end)) {
      const msLeft = end - now;
      if (msLeft <= 0) continue; // closed: the engine will not watch it, so it holds nobody up
      if ((ahead + watch) * 60000 > msLeft) {
        risks.set(row.key, { watchMinutes: watch, aheadMinutes: ahead, msLeft, alone: watch * 60000 > msLeft });
      }
    }
    ahead += watch;
  }
  return risks;
}

// Where a late row could go to make it: the LOWEST position (jumping over as few games as possible) at which its own watching plus
// the watching of every row above it ends before the campaign does. Same rows and the same estimate as queueDeadlineRisks.
// Returns the insertion index among the OTHER rows (rows without `key`): 0 = first, others.length = last. Null when the row has
// nothing to watch or no end date, is unknown, or does not fit even first. `pinned` leading rows (the game being farmed) cannot be passed.
export function fitPosition(rows, key, now, pinned = 0) {
  const own = rows.find((r) => r.key === key);
  if (!own) return null;
  const watch = typeof own.watchMinutes === 'number' && Number.isFinite(own.watchMinutes) ? own.watchMinutes : 0;
  const end = own.endAtIso ? new Date(own.endAtIso).getTime() : NaN;
  if (watch <= 0 || Number.isNaN(end) || end - now <= 0) return null;
  const msLeft = end - now;
  const others = rows.filter((r) => r.key !== key);
  // minutes the rows above take, as in queueDeadlineRisks: unknown watching and closed campaigns add nothing
  const holds = others.map((r) => {
    const w = typeof r.watchMinutes === 'number' && Number.isFinite(r.watchMinutes) ? r.watchMinutes : 0;
    const e = r.endAtIso ? new Date(r.endAtIso).getTime() : NaN;
    return w > 0 && !(!Number.isNaN(e) && e - now <= 0) ? w : 0;
  });
  const ahead = [0];
  holds.forEach((h, i) => ahead.push(ahead[i] + h));
  for (let at = others.length; at >= Math.max(0, pinned); at--) {
    if ((ahead[at] + watch) * 60000 <= msLeft) return at;
  }
  return null;
}
