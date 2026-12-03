import type { ActiveDrop, GameItem, RewardCampaign, TrophyItem } from '../types';
import { claimedByTrophies, getCampaignState, namesMatch } from './campaignState';
import { smartGameMatch } from './gameBoxArts';
import { hiddenRewardIds, queueItems, rewardQueueStatus } from './rewardCampaigns.mjs';

// What the tray flyout shows, derived from the state the service already sends. Nothing is invented:
// a figure the state does not carry is null and the page leaves it out.

export const FLYOUT_MAX_SEGMENTS = 8;
const CONNECTIONS_URL = 'https://www.twitch.tv/settings/connections';

/** 105 -> "1 ч 45 мин", 45 -> "45 мин", 120 -> "2 ч". */
export const formatMinutes = (minutes: number): string => {
  if (!Number.isFinite(minutes) || minutes < 0) return '';
  const total = Math.round(minutes);
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  if (hours === 0) return `${rest} мин`;
  return rest === 0 ? `${hours} ч` : `${hours} ч ${rest} мин`;
};

export interface FlyoutStages {
  stageNo: number; // the stage being farmed, 1-based
  total: number;
  fills: number[]; // 0..100 per segment
}

/** One segment per drop of the campaign: claimed ones full, the current one as far as its own progress, the rest empty. Null when the total is unknown or too big for segments. */
export const flyoutStages = (total: number | undefined, claimed: number | undefined, currentPercent: number): FlyoutStages | null => {
  const count = Number(total);
  if (!Number.isInteger(count) || count < 1 || count > FLYOUT_MAX_SEGMENTS) return null;
  const done = Math.min(count, Math.max(0, Number(claimed) || 0));
  const part = Math.min(100, Math.max(0, Number(currentPercent) || 0));
  const fills = Array.from({ length: count }, (_, i) => (i < done ? 100 : i === done ? part : 0));
  return { stageNo: Math.min(count, done + 1), total: count, fills };
};

const findGame = (games: GameItem[], name: string): GameItem | undefined =>
  games.find((g) => namesMatch(g.name, name, smartGameMatch));

export interface FlyoutNow {
  reward: string; // drop name, or the reward campaign being watched
  game: string; // may be empty for a reward campaign without a game
  channel: string | null;
  art?: string;
  minutesLeft: number | null;
  current: number | null;
  required: number | null;
  stages: FlyoutStages | null;
}

export const flyoutNow = (
  drop: ActiveDrop | null | undefined,
  games: GameItem[],
  trophies: TrophyItem[],
  channel: string | null | undefined,
  rewardWatching: { id: string; name: string } | null | undefined,
  rewardCampaigns: RewardCampaign[] | undefined
): FlyoutNow | null => {
  if (drop) {
    const match = findGame(games, drop.game);
    const claimed = match ? Math.max(match.claimed_drops ?? 0, claimedByTrophies(match, trophies, smartGameMatch)) : undefined;
    const left = drop.remaining_seconds > 0 ? Math.ceil(drop.remaining_seconds / 60) : Math.max(0, drop.required_minutes - drop.current_minutes);
    return {
      reward: drop.name,
      game: drop.game,
      channel: channel || drop.channel_name || null,
      art: drop.game_box_art || match?.box_art,
      minutesLeft: drop.required_minutes > 0 ? left : null,
      current: drop.required_minutes > 0 ? drop.current_minutes : null,
      required: drop.required_minutes > 0 ? drop.required_minutes : null,
      stages: match ? flyoutStages(match.total_drops ?? match.rewards_count, claimed, drop.progress_percent) : null,
    };
  }
  if (rewardWatching) {
    const campaign = rewardCampaigns?.find((c) => c.id === rewardWatching.id);
    return { reward: rewardWatching.name, game: campaign?.game ?? '', channel: channel || null, art: campaign?.image || undefined, minutesLeft: null, current: null, required: null, stages: null };
  }
  return null;
};

export interface FlyoutNextRow {
  key: string;
  name: string;
  art?: string;
  minutesLeft: number | null; // watch time left for the campaign; null while the state does not know it
}

interface QueueView {
  next: FlyoutNextRow[];
  link: { game: string; url: string } | null; // a queued game whose account is not linked: the engine skips it until the user acts
}

/** The queue as the engine will take it: farmable games and reward campaigns after the current one. */
export const flyoutQueue = (
  priorityList: string[] | undefined,
  games: GameItem[],
  trophies: TrophyItem[],
  rewardCampaigns: RewardCampaign[] | undefined,
  hiddenRewardList: string[] | undefined,
  activeGame: string | null | undefined,
  rewardWatching: { id: string; name: string } | null | undefined,
  limit = 3
): QueueView => {
  const view: QueueView = { next: [], link: null };
  const hidden = hiddenRewardIds(hiddenRewardList, rewardCampaigns);
  for (const item of queueItems(priorityList ?? [], rewardCampaigns, hidden)) {
    if (item.kind === 'reward') {
      const campaign = item.campaign;
      if (!campaign || rewardWatching?.id === campaign.id || rewardQueueStatus(campaign).kind !== 'running') continue;
      const goal = typeof campaign.dailyGoal === 'number' ? campaign.dailyGoal : null;
      if (view.next.length < limit) {
        view.next.push({ key: item.entry, name: item.name, art: campaign.image || undefined, minutesLeft: goal === null ? null : Math.max(0, goal - (campaign.watchedToday ?? 0)) });
      }
      continue;
    }
    if (activeGame && namesMatch(item.name, activeGame, smartGameMatch)) continue;
    const match = findGame(games, item.name);
    const state = getCampaignState(match, trophies, smartGameMatch);
    if (state.kind === 'link' && !view.link) view.link = { game: item.name, url: state.linkUrl || CONNECTIONS_URL };
    if (state.kind !== 'running' || view.next.length >= limit) continue;
    const minutes = match?.remaining_watch_minutes;
    view.next.push({ key: item.entry, name: item.name, art: match?.box_art, minutesLeft: typeof minutes === 'number' ? minutes : null });
  }
  return view;
};

export type FlyoutNotice = { kind: 'login' } | { kind: 'link'; game: string; url: string };

/** Only what needs the user: a lost or missing Twitch sign-in first, then a game that waits for its account link. */
export const flyoutNotice = (
  connected: boolean,
  signedIn: boolean,
  oauthCode: string | null | undefined,
  link: QueueView['link']
): FlyoutNotice | null => {
  if (oauthCode || (connected && !signedIn)) return { kind: 'login' };
  return link ? { kind: 'link', game: link.game, url: link.url } : null;
};
