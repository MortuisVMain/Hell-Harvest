// Pure parser for the itch.io on-sale listing: one card per `data-game_id`, so a sale tag never leaks across cards.

import { decodeEntities } from './steam_community_parse.js';

const SALE_TAG_100 = /<div class="sale_tag">\s*-100%\s*<\/div>/;
const HREF = /\shref="([^"]*)"/;

export function parseItchSaleCards(html) {
  const games = [];
  for (const card of html.split('data-game_id="').slice(1)) {
    const id = /^(\d+)"/.exec(card)?.[1];
    if (!id || !SALE_TAG_100.test(card)) continue;
    const link = new RegExp(String.raw`<a\b[^>]*data-label="game:${id}:title"[^>]*>([^<]*)</a>`).exec(card);
    const url = link && HREF.exec(link[0])?.[1];
    if (!url) continue;
    games.push({ id, url, title: decodeEntities(link[1]).trim() });
  }
  return games;
}
