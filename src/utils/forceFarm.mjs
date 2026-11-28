/** Why "farm now" is off for a game, or null when it can be farmed: a game without a running campaign has nothing to farm,
 * and forcing it would stop the queue until cancelled by hand. */
export function forceFarmBlock(game) {
  return game && game.has_drops ? null : 'Сейчас нет кампании: фармить нечего';
}
