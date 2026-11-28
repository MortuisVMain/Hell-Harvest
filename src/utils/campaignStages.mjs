/** Stage pills of the current target: drops claimed of the game's total, and drops left after the current one. */
export function campaignStages(total, claimed) {
  const t = Number(total) || 0;
  if (t <= 0) return { claimed: '—', claimedDone: false, left: '—' };
  const c = Math.min(t, Math.max(0, Number(claimed) || 0));
  return { claimed: `${c}/${t}`, claimedDone: c > 0, left: String(Math.max(0, t - c - 1)) };
}
