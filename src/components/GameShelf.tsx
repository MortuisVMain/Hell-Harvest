import { Ban, Check, ChevronDown, ChevronUp, Ellipsis, FileText, Flame, Gift, HardDrive, KeyRound, RefreshCw, Star, Timer, TriangleAlert, Trophy, Undo2, X, Zap } from 'lucide-react';
import React, { useState, useMemo, useEffect } from 'react';
import { agoLabel, campaignDatesLine, campaignFacts, lastTrophyLine } from '../utils/campaignFacts';
import { pluralRu } from '../utils/idleInfo';
import { campaignKey, isCampaignRunning, isNewCampaign, mergeSeen, sortCampaigns, SORT_LABELS, type CampaignSortMode } from '../utils/campaignList';
import { Trash2 } from 'lucide-react';
import { GameItem, RewardCampaign, SentinelSettings, TrophyItem } from '../types';
import { RewardCampaignCard, RewardGoneCard } from './RewardCampaignCard';
import { QueueEndZone, QueuePosition } from './QueueOrderControls';
import { useQueueReorder } from '../hooks/useQueueReorder';
import { RewardHiddenList } from './RewardHiddenList';
import { useRewardActions } from '../hooks/useRewardActions';
import { hiddenRewardIds, queueItems, rewardMatchesQuery, rewardQueueKey, usableRewardCampaigns, visibleRewardCampaigns } from '../utils/rewardCampaigns.mjs';
import { CartridgeCover } from './CartridgeCover';
import { forceFarmBlock } from '../utils/forceFarm.mjs';
import { useTactileAudio } from '../hooks/useTactileAudio';
import { catalogHint } from '../utils/catalogHint';

interface GameShelfProps {
  games: GameItem[];
  priorityList: string[];
  excludedList: string[];
  ignoredGames?: string[];
  trophies?: TrophyItem[];
  userLinkedGames?: string[];
  forcedGame?: string | null;
  onForceFarm?: (gameName: string) => void;
  onCancelForceFarm?: () => void;
  onAddToPriority: (gameName: string) => void;
  onRemoveFromPriority: (gameName: string) => void;
  onAddToExcluded: (gameName: string) => void;
  onRemoveFromExcluded: (gameName: string) => void;
  onToggleUserLinked?: (gameName: string) => void;
  onMovePriority: (entry: string, toIndex: number) => void;
  onRescanGames?: () => void;
  onBack?: () => void;
  onOpenVaultFile?: () => void;
  onShowToast?: (msg: string) => void;
  onManualRefresh?: () => void;
  lastSyncAt?: number | null;
  rewardCampaigns?: RewardCampaign[]; // passed only while the reward campaigns setting is on
  hiddenRewardList?: string[]; // settings.hidden_reward_campaigns
  rewardCategories?: Record<string, string>; // settings.reward_campaign_categories
  rewardWatchingId?: string | null; // the campaign the engine is watching right now
  onUpdateSettings: (changes: Partial<SentinelSettings>) => Promise<void> | void;
  stateLoaded?: boolean; // the service's state has arrived (no hint before it)
  signedIn?: boolean; // a Twitch login exists
  authClient?: 'android' | 'tv' | null; // tv: Twitch gives it no campaign list, the catalog is only what the app finds
  codePending?: boolean; // a device code waits on the dashboard
  onBrowserLogin?: () => void; // the Twitch window sign-in (Android client, full campaign list)
}

export { CartridgeCover };

/** One cell of the shelf grid: a game, or a reward campaign (campaign null: a queued one that no longer exists). */
interface ShelfItem {
  key: string;
  order: number; // position in the queue, -1 when not queued
  game?: GameItem;
  campaign?: RewardCampaign | null;
  queueIndex?: number;
  entry?: string;
}

const isTitleMatch = (a: string, b: string): boolean => {
  if (!a || !b) return false;
  const cleanA = a.toLowerCase().replace(/[^a-z0-9]/g, '');
  const cleanB = b.toLowerCase().replace(/[^a-z0-9]/g, '');
  if (cleanA === cleanB) return true;
  if (cleanA.length >= 5 && cleanB.length >= 5) {
    if (cleanA.includes(cleanB) || cleanB.includes(cleanA)) return true;
  }
  return false;
};

export const GameShelf: React.FC<GameShelfProps> = ({
  games,
  priorityList = [],
  excludedList = [],
  ignoredGames = [],
  trophies = [],
  userLinkedGames = [],
  forcedGame = null,
  onForceFarm,
  onCancelForceFarm,
  onAddToPriority,
  onRemoveFromPriority,
  onAddToExcluded,
  onRemoveFromExcluded,
  onMovePriority,
  onManualRefresh,
  lastSyncAt = null,
  rewardCampaigns,
  hiddenRewardList,
  rewardCategories = {},
  rewardWatchingId = null,
  onUpdateSettings,
  onOpenVaultFile,
  onShowToast,
  onToggleUserLinked,
  stateLoaded = false,
  signedIn = false,
  authClient = null,
  codePending = false,
  onBrowserLogin,
}) => {
  const { playClick } = useTactileAudio();
  const hint = catalogHint({ stateLoaded, signedIn, authClient, gamesCount: games.length, codePending });

  // 1. All useState hooks declared cleanly at the top to prevent TDZ errors
  const [filterMode, setFilterMode] = useState<'all' | 'drops' | 'priority' | 'claimed' | 'installed' | 'excluded' | 'removed' | 'rewards'>('all');
  const [removedKeys, setRemovedKeys] = useState<string[]>(ignoredGames || []);
  const [showTrophyVault, setShowTrophyVault] = useState<boolean>(() => {
    try {
      return localStorage.getItem('sentinel_trophy_vault_open') === '1';
    } catch (err) {
      console.warn('GameShelf: localStorage недоступен', err);
      return false;
    }
  });
  const toggleTrophyVault = () => {
    const next = !showTrophyVault;
    setShowTrophyVault(next);
    try {
      localStorage.setItem('sentinel_trophy_vault_open', next ? '1' : '0');
    } catch (err) {
      console.warn('GameShelf: не удалось сохранить состояние блока трофеев', err);
    }
  };
  const [nowTick, setNowTick] = useState<number>(() => Date.now());
  const [syncLabel, setSyncLabel] = useState<string>('Обновить');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [showListsMenu, setShowListsMenu] = useState<boolean>(false);
  const [viewMode, setViewMode] = useState<'tiles' | 'list'>(() => {
    try {
      return localStorage.getItem('sentinel_shelf_view') === 'list' ? 'list' : 'tiles';
    } catch (err) {
      console.warn('GameShelf: localStorage недоступен', err);
      return 'tiles';
    }
  });
  const changeViewMode = (mode: 'tiles' | 'list') => {
    setViewMode(mode);
    try {
      localStorage.setItem('sentinel_shelf_view', mode);
    } catch (err) {
      console.warn('GameShelf: не удалось сохранить вид полки', err);
    }
  };
  const [sortMode, setSortMode] = useState<CampaignSortMode>(() => {
    try {
      const saved = localStorage.getItem('sentinel_campaign_sort');
      return saved === 'ending' || saved === 'alpha' || saved === 'new' ? saved : 'new';
    } catch (err) {
      console.warn('GameShelf: localStorage недоступен', err);
      return 'new';
    }
  });
  const changeSortMode = (mode: CampaignSortMode) => {
    setSortMode(mode);
    try {
      localStorage.setItem('sentinel_campaign_sort', mode);
    } catch (err) {
      console.warn('GameShelf: не удалось сохранить порядок сортировки', err);
    }
  };
  // null = first visit or no storage: nothing is marked as new
  const [seenAtOpen] = useState<Set<string> | null>(() => {
    try {
      const raw = localStorage.getItem('sentinel_seen_campaigns');
      if (raw === null) return null;
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? new Set<string>(parsed) : null;
    } catch (err) {
      console.warn('GameShelf: не удалось прочитать просмотренные кампании', err);
      return null;
    }
  });

  // keeps "обновлено N мин назад" fresh
  useEffect(() => {
    const timer = setInterval(() => setNowTick(Date.now()), 30000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!showListsMenu) return;
    const close = () => setShowListsMenu(false);
    window.addEventListener('click', close);
    return () => window.removeEventListener('click', close);
  }, [showListsMenu]);

  useEffect(() => {
    if (ignoredGames && ignoredGames.length > 0) {
      setRemovedKeys(prev => Array.from(new Set([...prev, ...ignoredGames])));
    }
  }, [ignoredGames]);

  // 2. Computed Sets & Mappings
  const excludedSet = useMemo(() => new Set(excludedList), [excludedList]);

  const claimedTrophiesByGame = useMemo(() => {
    const map: Record<string, TrophyItem[]> = {};
    trophies.forEach(t => {
      const g = t.game || (t as any).game_name || t.campaign || 'OTHER';
      if (!map[g]) map[g] = [];
      map[g].push(t);
    });
    return map;
  }, [trophies]);

  const isGameClaimed = (target: GameItem | string) => {
    const targetName = typeof target === 'string' ? target : target.name;
    const match = games.find(g => isTitleMatch(g.name, targetName));
    if (match && ((match.claimed_drops || 0) > 0 || match.is_finished)) return true;
    if ((claimedTrophiesByGame[targetName]?.length || 0) > 0) return true;
    return Object.keys(claimedTrophiesByGame).some(
      k => isTitleMatch(k, targetName) && claimedTrophiesByGame[k].length > 0
    );
  };

  const isDropActiveNow = (game: GameItem) =>
    Boolean(
      game.has_drops ||
      game.is_active_now ||
      (game.rewards_count || 0) > 0 ||
      (game as any).is_drop_active ||
      ((game as any).drops_count || 0) > 0
    );

  const isSyncingDrops = syncLabel.includes('Обновляю');
  const isSyncSuccess = syncLabel.includes('Обновлено');

  const activeFilter = filterMode;
  const setActiveFilter = (f: any) => setFilterMode(f);

  // 3. API Handlers with absolute URLs and backend sync
  const handleClearInstalled = async () => {
    playClick();
    try {
      const res = await fetch('http://127.0.0.1:28492/api/installed-games/clear', { method: 'POST' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (onManualRefresh) onManualRefresh();
      if (onShowToast) onShowToast('Список установленных игр очищен');
    } catch (err) {
      console.error('GameShelf: не удалось очистить список установленных игр', err);
      if (onShowToast) onShowToast('Не удалось очистить список: сервис недоступен');
    }
  };

  const handleRemoveInstalled = async (gameName: string) => {
    setRemovedKeys(prev => [...prev, gameName]);
    if (onAddToExcluded) onAddToExcluded(gameName);
    try {
      const res = await fetch('http://127.0.0.1:28492/api/installed-games/remove', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: gameName, game: gameName })
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (onShowToast) onShowToast(`"${gameName}" скрыта с полки`);
      if (onManualRefresh) onManualRefresh();
    } catch (err) {
      console.error(`GameShelf: не удалось скрыть "${gameName}"`, err);
      if (onShowToast) onShowToast(`Не удалось скрыть "${gameName}": сервис недоступен`);
    }
  };

  const handleRestoreGame = async (gameName: string) => {
    setRemovedKeys(prev => prev.filter(k => k.toLowerCase() !== gameName.toLowerCase()));
    if (onRemoveFromExcluded) onRemoveFromExcluded(gameName);
    try {
      const res = await fetch('http://127.0.0.1:28492/api/installed-games/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: gameName, game: gameName })
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (onShowToast) onShowToast(`"${gameName}" восстановлена на полку`);
      if (onManualRefresh) onManualRefresh();
    } catch (err) {
      console.error(`GameShelf: не удалось восстановить "${gameName}"`, err);
      if (onShowToast) onShowToast(`Не удалось восстановить "${gameName}": сервис недоступен`);
    }
  };

  const handleSyncClick = async () => {
    playClick();
    setSyncLabel('Обновляю...');
    let synced = true;
    try {
      if (onManualRefresh) {
        await onManualRefresh();
      }
    } catch (err) {
      synced = false;
      console.error('GameShelf: синхронизация не удалась', err);
    }
    setSyncLabel(synced ? `Обновлено (${games.length})` : 'Не удалось обновить');
    setTimeout(() => {
      setSyncLabel('Обновить');
    }, 3000);
  };

  const handleSyncDrops = () => handleSyncClick();

  // Linked = Twitch says so, the user marked it, or a drop was already received for it
  const isGameLinked = (game: GameItem): boolean =>
    Boolean(
      game.is_account_connected === true ||
      (userLinkedGames && userLinkedGames.some(k => isTitleMatch(k, game.name))) ||
      (game.claimed_drops || 0) > 0 ||
      game.is_finished ||
      trophies.some(t => isTitleMatch(t.game, game.name))
    );

  const handleOpenTrophies = () => {
    playClick();
    if ((window as any).chrome?.webview) {
      try {
        (window as any).chrome.webview.postMessage({ type: 'OPEN_VAULT' });
      } catch {}
    }
    fetch('http://127.0.0.1:28492/api/open-trophies-file', { method: 'POST' }).catch(() => {});
    if (onOpenVaultFile) {
      onOpenVaultFile();
    } else if (onShowToast) {
      onShowToast('Журнал Trophies.md открыт');
    }
  };

  const allRemovedLower = useMemo(() => {
    return new Set([...removedKeys, ...(ignoredGames || [])].map(k => k.toLowerCase().trim()));
  }, [removedKeys, ignoredGames]);

  // 4. Filter games based on active tab and search
  const filteredGames = useMemo(() => {
    if (activeFilter === 'removed' || filterMode === 'removed') {
      const removedCatalogGames = games.filter(g => allRemovedLower.has(g.name.toLowerCase()));
      const catalogNamesLower = new Set(removedCatalogGames.map(g => g.name.toLowerCase()));

      const synthesizedGames: GameItem[] = [];
      allRemovedLower.forEach(lowerName => {
        if (!catalogNamesLower.has(lowerName)) {
          const title = lowerName.split(' ').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
          synthesizedGames.push({
            id: `removed-${lowerName}`,
            name: title,
            is_installed: false,
            has_drops: false,
            is_active_now: false,
            category: 'Удалено из каталога'
          });
        }
      });

      const combined = [...removedCatalogGames, ...synthesizedGames];
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        return combined.filter(g => g.name.toLowerCase().includes(q) || (g.category || '').toLowerCase().includes(q));
      }
      return combined.sort((a, b) => a.name.localeCompare(b.name));
    }

    if (activeFilter === 'claimed' || filterMode === 'claimed') {
      const matchedGames = games.filter(g => {
        if ((g.claimed_drops || 0) > 0 || g.is_finished) return true;
        if ((claimedTrophiesByGame[g.name]?.length || 0) > 0) return true;
        return Object.keys(claimedTrophiesByGame).some(
          k => isTitleMatch(k, g.name) && claimedTrophiesByGame[k].length > 0
        );
      });
      const matchedNamesLower = new Set(matchedGames.map(g => g.name.toLowerCase().trim()));

      const synthClaimed: GameItem[] = [];
      Object.entries(claimedTrophiesByGame).forEach(([trophyGame, items]) => {
        const lower = trophyGame.toLowerCase().trim();
        const alreadyMatched = matchedGames.some(mg => isTitleMatch(mg.name, trophyGame));
        if (!alreadyMatched && items.length > 0) {
          synthClaimed.push({
            id: `trophy-${lower}`,
            name: trophyGame,
            is_installed: false,
            has_drops: false,
            is_active_now: false,
            category: `Трофеев: ${items.length}`
          });
        }
      });

      const combined = [...matchedGames, ...synthClaimed];
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        return combined.filter(g => g.name.toLowerCase().includes(q) || (g.category || '').toLowerCase().includes(q));
      }
      return combined;
    }

    const list = games.filter(g => {
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        if (!g.name.toLowerCase().includes(q) && !(g.category || '').toLowerCase().includes(q)) return false;
      }
      if (activeFilter === 'excluded') {
        return excludedSet.has(g.name) || excludedList.includes(g.name);
      }
      // Non-excluded tabs hide excluded and removed games
      if (excludedSet.has(g.name) || excludedList.includes(g.name) || allRemovedLower.has(g.name.toLowerCase())) {
        return false;
      }
      if (activeFilter === 'all' || filterMode === 'drops') {
        return isCampaignRunning(g);
      }
      if (activeFilter === 'priority') {
        return priorityList.includes(g.name);
      }
      if (activeFilter === 'installed') {
        return Boolean(g.is_installed);
      }
      return true;
    });

    if (activeFilter === 'priority') {
      return [...list].sort((a, b) => {
        const idxA = priorityList.indexOf(a.name);
        const idxB = priorityList.indexOf(b.name);
        return (idxA === -1 ? 9999 : idxA) - (idxB === -1 ? 9999 : idxB);
      });
    }

    return activeFilter === 'all' ? sortCampaigns(list, sortMode, seenAtOpen) : list;
  }, [games, trophies, priorityList, excludedList, excludedSet, allRemovedLower, activeFilter, searchQuery, claimedTrophiesByGame, sortMode, seenAtOpen]);

  // Reward campaigns have their own tab "Кампании наград" (their long goal lists broke the game grid), and sit in queue order on "В моей очереди"
  const hiddenIds = useMemo(() => hiddenRewardIds(hiddenRewardList, rewardCampaigns), [hiddenRewardList, rewardCampaigns]);
  const visibleRewards = useMemo(() => visibleRewardCampaigns(rewardCampaigns, hiddenIds), [rewardCampaigns, hiddenIds]);
  const hiddenRewards = useMemo(() => usableRewardCampaigns(rewardCampaigns).filter((c) => hiddenIds.has(c.id)), [rewardCampaigns, hiddenIds]);
  const queuedRewards = useMemo(
    () => queueItems(priorityList, rewardCampaigns, hiddenIds).filter((item) => item.kind === 'reward'),
    [priorityList, rewardCampaigns, hiddenIds]
  );
  const queueCount = useMemo(() => queueItems(priorityList, rewardCampaigns, hiddenIds).length, [priorityList, rewardCampaigns, hiddenIds]);
  const shelfItems = useMemo<ShelfItem[]>(() => {
    const gameItems: ShelfItem[] = filteredGames.map((game) => ({ key: game.name, order: priorityList.indexOf(game.name), game }));
    if (activeFilter === 'rewards') {
      return visibleRewards
        .filter((campaign) => rewardMatchesQuery(campaign, searchQuery))
        .map((campaign): ShelfItem => ({ key: `reward:${campaign.id}`, order: -1, campaign, queueIndex: priorityList.indexOf(rewardQueueKey(campaign.id)) }));
    }
    if (activeFilter === 'priority') {
      const rewards = queuedRewards
        .filter((item) => !item.campaign || rewardMatchesQuery(item.campaign, searchQuery))
        .map((item): ShelfItem => ({ key: item.entry, order: item.index, campaign: item.campaign, queueIndex: item.index, entry: item.entry }));
      return [...gameItems, ...rewards].sort((a, b) => (a.order === -1 ? 9999 : a.order) - (b.order === -1 ? 9999 : b.order));
    }
    return gameItems;
  }, [filteredGames, activeFilter, visibleRewards, queuedRewards, priorityList, searchQuery]);

  // the queued rows on screen, in queue order: the arrows step through them, hidden entries stay where they are
  const shelfQueueEntries = useMemo(
    () => shelfItems.map((item) => item.key).filter((key) => priorityList.includes(key)).sort((a, b) => priorityList.indexOf(a) - priorityList.indexOf(b)),
    [shelfItems, priorityList]
  );
  const reorder = useQueueReorder(priorityList, shelfQueueEntries, onMovePriority);
  // dragging a row only makes sense where the rows are in queue order
  const dragEnabled = activeFilter === 'priority';
  const queueDrag = (key: string) => (dragEnabled ? { className: reorder.rowClass(key), props: reorder.rowProps(key) } : undefined);
  const rewardActions = useRewardActions({
    priorityList, hiddenList: hiddenRewardList ?? [], categories: rewardCategories, forcedGame, onUpdateSettings,
    onForceFarm, onCancelForceFarm, onReorder: reorder.step, canReorder: reorder.canStep, onShowToast,
  });

  const installedCount = useMemo(() => games.filter(g => g.is_installed).length, [games]);
  const visibleRunning = useMemo(
    () => games.filter((g) => isCampaignRunning(g) && !excludedSet.has(g.name) && !excludedList.includes(g.name) && !allRemovedLower.has(g.name.toLowerCase())),
    [games, excludedSet, excludedList, allRemovedLower]
  );
  const dropsCount = visibleRunning.length;
  // the reward tab disappears when the setting is turned off: do not leave the shelf on an empty, unreachable tab
  useEffect(() => {
    if (!rewardCampaigns && filterMode === 'rewards') setFilterMode('all');
  }, [rewardCampaigns, filterMode]);
  // remember what has been shown, so the next visit can mark newcomers
  useEffect(() => {
    if (visibleRunning.length === 0) return;
    try {
      localStorage.setItem('sentinel_seen_campaigns', JSON.stringify(mergeSeen(seenAtOpen, visibleRunning)));
    } catch (err) {
      console.warn('GameShelf: не удалось сохранить просмотренные кампании', err);
    }
  }, [visibleRunning, seenAtOpen]);
  const claimedCount = useMemo(() => {
    const claimedGames = new Set<string>();
    games.forEach(g => {
      if ((g.claimed_drops || 0) > 0 || g.is_finished || (claimedTrophiesByGame[g.name]?.length || 0) > 0) {
        claimedGames.add(g.name.toLowerCase().trim());
      }
    });
    Object.keys(claimedTrophiesByGame).forEach(k => {
      if (claimedTrophiesByGame[k].length > 0) {
        claimedGames.add(k.toLowerCase().trim());
      }
    });
    return claimedGames.size;
  }, [games, claimedTrophiesByGame]);

  const vaultOpen = activeFilter === 'claimed' || showTrophyVault;
  const trophyLine = useMemo(() => lastTrophyLine(trophies, claimedCount), [trophies, claimedCount]);

  const removedCount = useMemo(() => {
    return allRemovedLower.size;
  }, [allRemovedLower]);

  const displayTrophies = useMemo(() => trophies.slice(0, 9), [trophies]);

  const renderReward = (item: ShelfItem, layout: 'tile' | 'row') => {
    if (!item.campaign) {
      return <RewardGoneCard key={item.key} layout={layout} queueDrag={queueDrag(item.key)} playClick={playClick} onRemove={() => rewardActions.removeEntry(item.entry ?? '')} />;
    }
    return (
      <RewardCampaignCard
        key={item.key}
        campaign={item.campaign}
        layout={layout}
        queueIndex={item.queueIndex ?? -1}
        queueDrag={queueDrag(item.key)}
        forcedGame={forcedGame}
        watching={rewardWatchingId === item.campaign.id}
        userCategory={rewardCategories[item.campaign.id] ?? (item.campaign.category?.source === 'user' ? item.campaign.category.name : '')}
        actions={rewardActions}
        playClick={playClick}
      />
    );
  };

  const renderListRow = (game: GameItem) => {
    const isForced = forcedGame === game.name;
    const noFarm = isForced ? null : forceFarmBlock(game);
    const priorityIndex = priorityList.indexOf(game.name);
    const isInPriority = priorityIndex !== -1;
    const isExcluded = excludedList.includes(game.name);
    const isRemoved = allRemovedLower.has(game.name.toLowerCase());
    const facts = campaignFacts(game, { trophies, linked: isGameLinked(game), now: nowTick });
    const dates = campaignDatesLine(game.drops_start_at, game.drops_end_at, nowTick);
    const blocked = isExcluded || isRemoved;

    return (
      <div key={game.name} className={`campaign-row ${dragEnabled ? reorder.rowClass(game.name) : ''}`} {...(dragEnabled ? reorder.rowProps(game.name) : {})}>
        <div className="row-cover">
          <CartridgeCover name={game.name} boxArt={game.box_art} />
        </div>
        <div className="campaign-row-info" style={{ minWidth: 0 }}>
          <div style={{ fontSize: 'var(--fs-sm)', fontWeight: 800, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={game.name}>
            {activeFilter === 'all' && isNewCampaign(game, seenAtOpen) && <span className="new-campaign-chip" title="Кампания появилась после вашего прошлого визита">НОВАЯ</span>}
            {game.name}
          </div>
          <div style={{ fontSize: 'var(--fs-xs)', color: 'var(--text-muted)' }}>
            {isExcluded ? 'В исключениях' : isRemoved ? 'В удалённых' : isForced ? 'Принудительный фарм' : isInPriority ? <><QueuePosition entry={game.name} name={game.name} shown={priorityIndex + 1} reorder={reorder} playClick={playClick} /> в очереди</> : game.is_installed ? 'Установлено на ПК' : ' '}
          </div>
          {dates && (
            <div className={`campaign-dates ${dates.startedRecently ? 'fresh' : ''}`} title={facts.timeLeft ? `Осталось: ${facts.timeLeft}` : undefined}>
              {dates.text}
            </div>
          )}
        </div>
        <span className={`campaign-fact ${facts.urgent ? 'warn' : ''}`} title="Сколько осталось до конца кампании">
          {facts.timeLeft ? <><Timer className="ui-icon" aria-hidden="true" focusable="false" /> {facts.timeLeft}</> : '—'}
        </span>
        <span className="campaign-fact" title="Сколько дропов осталось получить">
          {facts.drops ? <><Gift className="ui-icon" aria-hidden="true" focusable="false" /> {facts.drops}</> : '—'}
        </span>
        <span
          className={`campaign-fact ${facts.link === 'linked' ? 'ok' : facts.link === 'needs' ? 'warn' : ''}`}
          title={facts.link === 'linked' ? 'Аккаунт Twitch привязан к игре' : facts.link === 'needs' ? 'Нужно привязать аккаунт игры' : ''}
        >
          {facts.link === 'linked' ? 'привязан' : facts.link === 'needs' ? 'нужна привязка' : '—'}
        </span>
        <div className="campaign-row-actions">
          {blocked ? (
            <button className="tactile-btn" style={{ minHeight: '24px', fontSize: 'var(--fs-xs)' }} onClick={() => { playClick(); handleRestoreGame(game.name); }}>
              <Undo2 className="ui-icon" aria-hidden="true" focusable="false" /> Восстановить
            </button>
          ) : (
            <>
              <button
                className={`tactile-btn ${isForced ? 'active-amber' : ''}`}
                style={{ minHeight: '24px', fontSize: 'var(--fs-xs)' }}
                disabled={Boolean(noFarm)}
                onClick={() => {
                  playClick();
                  if (isForced) {
                    if (onCancelForceFarm) onCancelForceFarm();
                  } else if (onForceFarm) {
                    onForceFarm(game.name);
                  }
                }}
                title={isForced ? 'Отменить принудительный фарм' : noFarm ?? 'Фармить эту игру прямо сейчас, вне очереди'}
              >
                {isForced ? <X className="ui-icon" aria-hidden="true" focusable="false" /> : <Zap className="ui-icon" aria-hidden="true" focusable="false" />} {isForced ? 'Отменить' : 'Сейчас'}
              </button>
              <button
                className={`tactile-btn ${isInPriority ? 'active-mint' : ''}`}
                style={{ minHeight: '24px', fontSize: 'var(--fs-xs)' }}
                onClick={() => {
                  playClick();
                  if (isInPriority) onRemoveFromPriority(game.name);
                  else onAddToPriority(game.name);
                }}
                title={isInPriority ? 'Убрать из очереди' : 'Добавить в очередь'}
              >
                <Star className="ui-icon" aria-hidden="true" focusable="false" />
              </button>
              <button
                className="tactile-btn"
                style={{ minHeight: '24px', fontSize: 'var(--fs-xs)' }}
                onClick={() => { playClick(); onAddToExcluded(game.name); }}
                title="Скрыть игру / в исключения"
              >
                <Ban className="ui-icon" aria-hidden="true" focusable="false" />
              </button>
            </>
          )}
        </div>
      </div>
    );
  };

  return (
    <div id="view-shelf" className="view-tab" style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
      {/* Top Filter Bar 1-to-1 with SPEC */}
      <div className="titanium-island" style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', padding: '9px 14px', position: 'relative', zIndex: 20 }}>
        <div style={{ display: 'flex', gap: '5px', flexWrap: 'wrap', alignItems: 'center' }}>
          <button 
            className={`tactile-btn ${activeFilter === 'all' ? 'active-mint' : ''}`}
            onClick={() => { playClick(); setActiveFilter('all'); }}
          >
            <Flame className="ui-icon" aria-hidden="true" focusable="false" /> Активные кампании ({dropsCount})
          </button>
          {rewardCampaigns && (
            <button
              className={`tactile-btn ${activeFilter === 'rewards' ? 'active-mint' : ''}`}
              onClick={() => { playClick(); setActiveFilter('rewards'); }}
              title="Кампании наград Twitch: квесты и предложения брендов"
            >
              <Gift className="ui-icon" aria-hidden="true" focusable="false" /> Кампании наград ({visibleRewards.length})
            </button>
          )}
          <button
            className={`tactile-btn ${activeFilter === 'priority' ? 'active-mint' : ''}`}
            onClick={() => { playClick(); setActiveFilter('priority'); }}
          >
            <Star className="ui-icon" aria-hidden="true" focusable="false" /> В моей очереди ({queueCount})
          </button>
          <button 
            className={`tactile-btn ${activeFilter === 'claimed' ? 'active-amber' : ''}`}
            onClick={() => { playClick(); setActiveFilter('claimed'); }}
            title="Показать игры с полученными наградами и блок трофеев"
          >
            <Trophy className="ui-icon" aria-hidden="true" focusable="false" /> Собрано ({claimedCount})
          </button>
          <button 
            className={`tactile-btn ${activeFilter === 'installed' ? 'active-mint' : ''}`}
            onClick={() => { playClick(); setActiveFilter('installed'); }}
          >
            <HardDrive className="ui-icon" aria-hidden="true" focusable="false" /> Установлено на ПК ({installedCount})
          </button>
          {activeFilter === 'all' && (
            <div className="campaign-sort" role="group" aria-label="Порядок кампаний">
              {(Object.keys(SORT_LABELS) as CampaignSortMode[]).map((mode) => (
                <button
                  key={mode}
                  className={`node-chip ${sortMode === mode ? 'active' : ''}`}
                  onClick={() => { playClick(); changeSortMode(mode); }}
                  aria-pressed={sortMode === mode}
                >
                  {SORT_LABELS[mode]}
                </button>
              ))}
            </div>
          )}
          <div className="campaign-sort" role="group" aria-label="Вид полки">
            {(['tiles', 'list'] as const).map((mode) => (
              <button
                key={mode}
                className={`node-chip ${viewMode === mode ? 'active' : ''}`}
                onClick={() => { playClick(); changeViewMode(mode); }}
                aria-pressed={viewMode === mode}
                title={mode === 'tiles' ? 'Карточки с обложками' : 'Компактный список: время, дропы, привязка'}
              >
                {mode === 'tiles' ? 'Плитки' : 'Список'}
              </button>
            ))}
          </div>
          <div style={{ position: 'relative', display: 'flex', alignItems: 'center' }}>
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Быстрый поиск игры..."
              style={{
                background: 'var(--bg-well)',
                border: '1px solid var(--border-subtle)',
                borderRadius: '7px',
                padding: '4px 22px 4px 10px',
                fontSize: 'var(--fs-xs)',
                color: 'var(--text-primary)',
                minHeight: '28px',
                marginLeft: '6px',
                width: '180px',
              }}
            />
            {searchQuery && (
              <button
                onClick={() => setSearchQuery('')}
                style={{
                  position: 'absolute',
                  right: '6px',
                  background: 'none',
                  border: 'none',
                  color: 'var(--text-muted)',
                  cursor: 'pointer',
                  fontSize: 'var(--fs-xs)',
                  lineHeight: '1',
                  padding: '2px',
                }}
                title="Очистить поиск"
              >
                <X className="ui-icon" aria-hidden="true" focusable="false" />
              </button>
            )}
          </div>

          <div style={{ position: 'relative', marginLeft: '2px' }} onClick={(e) => e.stopPropagation()}>
            <button
              className={`tactile-btn ${showListsMenu || activeFilter === 'excluded' || activeFilter === 'removed' ? 'active-mint' : ''}`}
              onClick={() => { playClick(); setShowListsMenu((prev) => !prev); }}
              title="Исключения и удалённые игры"
              aria-haspopup="menu"
              aria-expanded={showListsMenu}
              aria-label="Исключения и удалённые игры"
            >
              {activeFilter === 'excluded' ? <Ban className="ui-icon" aria-hidden="true" focusable="false" /> : activeFilter === 'removed' ? <Trash2 className="ui-icon" aria-hidden="true" focusable="false" /> : <Ellipsis className="ui-icon" aria-hidden="true" focusable="false" />}
              {activeFilter === 'excluded' ? `Исключения (${excludedList.length})` : activeFilter === 'removed' ? `Удалённые (${removedCount})` : ''}
            </button>
            <div className={`more-menu ${showListsMenu ? 'open' : ''}`} role="menu" style={{ left: 0, right: 'auto' }}>
              <button
                className="more-item"
                role="menuitem"
                onClick={() => { playClick(); setShowListsMenu(false); setActiveFilter('excluded'); }}
              >
                <span><Ban className="ui-icon" aria-hidden="true" focusable="false" /> Исключения</span>
                <span className="more-hint">{excludedList.length}</span>
              </button>
              <button
                className="more-item"
                role="menuitem"
                onClick={() => { playClick(); setShowListsMenu(false); setActiveFilter('removed'); }}
              >
                <span><Trash2 className="ui-icon" aria-hidden="true" focusable="false" /> Удалённые</span>
                <span className="more-hint">{removedCount}</span>
              </button>
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexShrink: 0 }}>
          {agoLabel(lastSyncAt, nowTick) && (
            <span
              style={{ fontSize: 'var(--fs-xs)', color: 'var(--text-muted)', whiteSpace: 'nowrap' }}
              title="Когда Hell Harvest в последний раз успешно запросил кампании у Twitch"
            >
              {agoLabel(lastSyncAt, nowTick)}
            </span>
          )}
          <button className="chunky-cta" onClick={handleSyncClick} title="Заново запросить кампании у Twitch">
            <RefreshCw className="ui-icon" aria-hidden="true" focusable="false" /> {syncLabel}
          </button>
        </div>
      </div>

      {/* Why the catalog is empty or thin, and the sign-in that fixes it */}
      {hint && (
        <div className="titanium-island" role="status" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px', flexWrap: 'wrap', padding: '8px 14px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: 'var(--fs-xs)', color: 'var(--text-secondary)', minWidth: 0 }}>
            <KeyRound className="ui-icon" style={{ color: 'var(--led-amber)', flexShrink: 0 }} aria-hidden="true" focusable="false" />
            <span>
              {hint === 'sign_in'
                ? 'Каталог появится после входа в Twitch: он собирается из кампаний вашего аккаунта.'
                : 'Вход через ТВ-клиент: Twitch не отдаёт ему список кампаний, поэтому в каталоге только начатые кампании и найденные на каналах. Для полного каталога войдите через окно Twitch (Android).'}
            </span>
          </div>
          {onBrowserLogin && (
            <button className="tactile-btn active-mint" style={{ minHeight: '24px', fontSize: 'var(--fs-xs)' }} onClick={() => { playClick(); onBrowserLogin(); }}>
              {hint === 'sign_in' ? 'Войти в Twitch' : 'Войти через окно Twitch (Android)'}
            </button>
          )}
        </div>
      )}

      {/* Trophies: one line on the campaigns tab (expandable, remembered), always open on "Собрано" */}
      {(activeFilter === 'all' || activeFilter === 'claimed') && (
        <div id="holoTrophyVault" className="titanium-island" style={vaultOpen ? undefined : { padding: '6px 14px' }}>
          <div
            className="engraved-header"
            style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', ...(vaultOpen ? {} : { margin: 0, padding: 0, borderBottom: 'none' }) }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
              <span className="tag" style={{ color: 'var(--led-amber)' }}>
                <span title="Журнал полученных наград (Trophies.md)"><Trophy className="ui-icon" aria-hidden="true" focusable="false" /> Трофеи</span>
              </span>
              <span style={{ fontSize: 'var(--fs-xs)', color: 'var(--text-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={trophyLine}>
                {trophyLine.replace(/^Трофеи\s*·?\s*/, '')}
              </span>
            </div>
            <div style={{ display: 'flex', gap: '6px', flexShrink: 0 }}>
              {activeFilter !== 'claimed' && (
                <button
                  className="tactile-btn"
                  style={{ minHeight: '24px', fontSize: 'var(--fs-xs)' }}
                  onClick={() => { playClick(); toggleTrophyVault(); }}
                  title="Свернуть или развернуть блок трофеев"
                >
                  {showTrophyVault ? <ChevronUp className="ui-icon" aria-hidden="true" focusable="false" /> : <ChevronDown className="ui-icon" aria-hidden="true" focusable="false" />} {showTrophyVault ? 'Свернуть' : 'Развернуть'}
                </button>
              )}
              <button className="tactile-btn" style={{ minHeight: '24px', fontSize: 'var(--fs-xs)' }} onClick={handleOpenTrophies}>
                <FileText className="ui-icon" aria-hidden="true" focusable="false" /> Открыть Trophies.md
              </button>
            </div>
          </div>
          {vaultOpen && displayTrophies.length > 0 && (
            <div className="holo-trophy-grid">
              {displayTrophies.map((item, idx) => {
                const gameTitle = item.game || (item as any).game_name || item.campaign || 'DROPS EVENT';
                const dropTitle = item.drop_name || (item as any).name || 'Unlocked In-Game Trophy';
                const claimTime = item.date || (item as any).claimed_at || 'НЕДАВНО';
                return (
                  <div key={idx} className="holo-card">
                    <div className="tabular" style={{ display: 'flex', justifyContent: 'space-between', fontSize: 'var(--fs-xs)', color: 'var(--led-mint)' }}>
                      <span>{gameTitle}</span>
                      <span>{claimTime}</span>
                    </div>
                    <div style={{ fontSize: 'var(--fs-sm)', fontWeight: 800, margin: '4px 0' }}>
                      {dropTitle}
                    </div>
                    <div className="tabular" style={{ fontSize: 'var(--fs-xs)', color: 'var(--led-amber)' }}>
                      <Star className="ui-icon" aria-hidden="true" focusable="false" /> Получено автоматически
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Cartridges Grid (.cartridges-grid) 1-to-1 with SPEC */}
      <div className={viewMode === 'list' && shelfItems.length > 0 ? 'campaign-list' : 'cartridges-grid'}>
        {shelfItems.length === 0 ? (
          <div 
            className="titanium-island" 
            style={{ gridColumn: '1 / -1', textAlign: 'center', padding: '40px 20px', color: 'var(--text-muted)' }}
          >
            <div style={{ fontSize: 'var(--fs-md)', fontWeight: 800, color: 'var(--text-primary)', marginBottom: '8px' }}>
              {activeFilter === 'claimed'
                ? 'Наград пока не собрано'
                : activeFilter === 'removed'
                  ? 'Список удалённых пуст'
                  : activeFilter === 'rewards'
                    ? 'Кампаний наград не найдено'
                    : 'Игры не найдены'}
            </div>
            <div style={{ fontSize: 'var(--fs-xs)', maxWidth: '440px', margin: '0 auto', lineHeight: '1.6' }}>
              {activeFilter === 'claimed'
                ? 'Hell Harvest автоматически фиксирует полученные трофеи в Trophies.md при каждом завершении кампании. Запустите фарм, и первые трофеи появятся здесь!'
                : activeFilter === 'removed'
                  ? 'Все игры из каталога сейчас активны и отображаются на полке.'
                  : activeFilter === 'rewards' && !searchQuery
                    ? 'Сейчас на Twitch нет кампаний наград.'
                    : games.length === 0 && !searchQuery
                      ? 'Каталог игр загружается из вашего аккаунта Twitch: войдите в Twitch, и кампании появятся здесь.'
                      : 'Попробуйте сбросить поисковый запрос или выбрать другой фильтр.'}
            </div>
          </div>
        ) : viewMode === 'list' ? (
          shelfItems.map((item) => (item.game ? renderListRow(item.game) : renderReward(item, 'row')))
        ) : (
          shelfItems.map((item) => {
            if (!item.game) return renderReward(item, 'tile');
            const game = item.game;
            const isForced = forcedGame === game.name;
            const noFarm = isForced ? null : forceFarmBlock(game);
            const priorityIndex = priorityList.indexOf(game.name);
            const isInPriority = priorityIndex !== -1;
            const isExcluded = excludedList.includes(game.name);
            const isRemoved = allRemovedLower.has(game.name.toLowerCase());

            // Subtitle text matching spec format
            let subtitle = 'Ожидание новой раздачи';
            let subtitleColor = 'var(--text-muted)';
            if (isExcluded) {
              subtitle = 'В исключениях (нельзя в очередь)';
              subtitleColor = 'var(--text-muted)';
            } else if (isRemoved) {
              subtitle = 'В удалённых (нельзя в очередь)';
              subtitleColor = 'var(--text-muted)';
            } else if (isForced) {
              subtitle = 'ПРИНУДИТЕЛЬНЫЙ ФАРМ #1';
              subtitleColor = 'var(--led-amber)';
            } else if (isInPriority) {
              const rewardsTxt = game.rewards_count || (game as any).drops_count;
              subtitle = `#${priorityIndex + 1} в очереди • ${rewardsTxt ? `${rewardsTxt} ${pluralRu(Number(rewardsTxt), 'кампания', 'кампании', 'кампаний')}` : 'награды уточняются'}`;
              subtitleColor = 'var(--led-amber)';
            } else if (game.is_installed) {
              subtitle = 'Установлено на ПК';
              subtitleColor = 'var(--led-mint)';
            } else if (game.has_drops || game.is_active_now || (game as any).is_drop_active) {
              const rewardsTxt = game.rewards_count || (game as any).drops_count;
              subtitle = `Дропы активны • ${rewardsTxt ? `${rewardsTxt} ${pluralRu(Number(rewardsTxt), 'кампания', 'кампании', 'кампаний')}` : 'Активная кампания'}`;
              subtitleColor = 'var(--led-mint)';
            }

            const isDropActive = isDropActiveNow(game);
            const isLinked = isGameLinked(game);
            const needsLink = isDropActive && !isLinked;
            const showNewChip = activeFilter === 'all' && isNewCampaign(game, seenAtOpen);
            // the link badges sit top-right: next to the НОВАЯ chip (top-left) they must end before it, not run under it
            const badgeMaxWidth = showNewChip ? 'calc(100% - 84px)' : 'calc(100% - 12px)';
            const facts = campaignFacts(game, { trophies, linked: isLinked, now: nowTick });
            const dates = campaignDatesLine(game.drops_start_at, game.drops_end_at, nowTick);

            return (
              <div key={game.name} className={`cartridge-card ${dragEnabled ? reorder.rowClass(game.name) : ''}`} {...(dragEnabled ? reorder.rowProps(game.name) : {})}>
                {showNewChip && <span className="new-campaign-chip" title="Кампания появилась после вашего прошлого визита">НОВАЯ</span>}
                <div 
                  style={{ 
                    position: 'relative', 
                    width: '100%', 
                    aspectRatio: '3 / 4', 
                    maxHeight: '260px', 
                    borderRadius: '10px', 
                    overflow: 'hidden',
                    background: 'var(--bg-well)',
                    boxShadow: 'inset 0 0 0 1px rgba(255, 255, 255, 0.08)'
                  }}
                >
                  <CartridgeCover name={game.name} boxArt={game.box_art} />
                  {isLinked && isDropActive && (
                    <div 
                      onClick={(e) => {
                        e.stopPropagation();
                        playClick();
                        if (onToggleUserLinked) onToggleUserLinked(game.name);
                      }}
                      style={{
                        position: 'absolute',
                        top: '6px',
                        right: '6px',
                        maxWidth: badgeMaxWidth,
                        padding: '2px 6px',
                        borderRadius: '5px',
                        fontSize: 'var(--fs-xs)',
                        fontWeight: 800,
                        fontFamily: 'var(--font-ui)',
                        background: 'var(--bg-island)',
                        color: 'var(--led-mint)',
                        border: '1px solid var(--led-mint)',
                        backdropFilter: 'blur(8px)',
                        boxShadow: '0 2px 8px rgba(0, 0, 0, 0.65)',
                        display: 'flex',
                        alignItems: 'center',
                        gap: '3px',
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        userSelect: 'none',
                        cursor: 'pointer'
                      }}
                      title="Аккаунт привязан к Twitch (нажмите, чтобы изменить статус)"
                    >
                      <span style={{ fontSize: 'var(--fs-xs)' }}><Check className="ui-icon" aria-hidden="true" focusable="false" /></span>
                      <span>Привязан</span>
                    </div>
                  )}
                  {needsLink && (
                    <div
                      style={{
                        position: 'absolute',
                        top: '6px',
                        right: '6px',
                        maxWidth: badgeMaxWidth,
                        display: 'flex',
                        alignItems: 'center',
                        gap: '2px',
                        zIndex: 2,
                      }}
                    >
                      <a 
                        href={game.account_link_url || (game as any).details_url || "https://www.twitch.tv/settings/connections"}
                        target="_blank"
                        rel="noreferrer"
                        onClick={(e) => e.stopPropagation()}
                        style={{
                          padding: '2px 5px',
                          borderRadius: '5px 0 0 5px',
                          fontSize: 'var(--fs-xs)',
                          fontWeight: 800,
                          fontFamily: 'var(--font-ui)',
                          background: 'rgba(54, 30, 4, 0.94)',
                          color: 'var(--led-amber)',
                          border: '1px solid rgba(245, 158, 11, 0.5)',
                          borderRight: 'none',
                          backdropFilter: 'blur(8px)',
                          boxShadow: '0 2px 8px rgba(0, 0, 0, 0.65)',
                          display: 'flex',
                          alignItems: 'center',
                          gap: '3px',
                          whiteSpace: 'nowrap',
                          textDecoration: 'none',
                          cursor: 'pointer',
                          minWidth: 0,
                          overflow: 'hidden'
                        }}
                        title="Нажмите, чтобы открыть страницу привязки аккаунта"
                      >
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}><TriangleAlert className="ui-icon" aria-hidden="true" focusable="false" /> Требуется привязка</span>
                      </a>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          playClick();
                          if (onToggleUserLinked) onToggleUserLinked(game.name);
                        }}
                        style={{
                          padding: '2px 5px',
                          borderRadius: '0 5px 5px 0',
                          fontSize: 'var(--fs-xs)',
                          fontWeight: 800,
                          fontFamily: 'var(--font-ui)',
                          background: 'rgba(58, 210, 159, 0.18)',
                          color: 'var(--led-mint)',
                          border: '1px solid rgba(58, 210, 159, 0.5)',
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                        }}
                        title="Отметить аккаунт как уже привязанный"
                      >
                        <Check className="ui-icon" aria-hidden="true" focusable="false" />
                      </button>
                    </div>
                  )}
                </div>

                <div>
                  <div style={{ fontSize: 'var(--fs-sm)', fontWeight: 800, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                    {game.name}
                  </div>
                  <div className="tabular" style={{ fontSize: 'var(--fs-xs)', color: subtitleColor, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                    {subtitle}
                  </div>
                  {(facts.timeLeft || facts.drops) && (
                    <div className="campaign-facts">
                      {facts.timeLeft && <span className={facts.urgent ? 'warn' : ''} title="Сколько осталось до конца кампании"><Timer className="ui-icon" aria-hidden="true" focusable="false" /> {facts.timeLeft}</span>}
                      {facts.drops && <span title="Сколько дропов осталось получить"><Gift className="ui-icon" aria-hidden="true" focusable="false" /> {facts.drops}</span>}
                    </div>
                  )}
                  {dates && (
                    <div
                      className={`campaign-dates ${dates.startedRecently ? 'fresh' : ''}`}
                      title={`${dates.startedRecently ? 'Кампания началась меньше суток назад. ' : ''}${facts.timeLeft ? `Осталось: ${facts.timeLeft}` : ''}`.trim() || undefined}
                    >
                      {dates.text}
                    </div>
                  )}
                </div>

                {/* Direct Action Controls: Exclude, Remove, Restore & Priority Reorder */}
                {isExcluded ? (
                  <button
                    className="tactile-btn"
                    style={{ minHeight: '24px', fontSize: 'var(--fs-xs)', width: '100%' }}
                    onClick={() => {
                      playClick();
                      handleRestoreGame(game.name);
                      if (onRemoveFromExcluded) onRemoveFromExcluded(game.name);
                    }}
                  >
                    <Undo2 className="ui-icon" aria-hidden="true" focusable="false" /> Восстановить из исключений
                  </button>
                ) : isRemoved ? (
                  <button
                    className="tactile-btn"
                    style={{ minHeight: '24px', fontSize: 'var(--fs-xs)', width: '100%' }}
                    onClick={() => {
                      playClick();
                      handleRestoreGame(game.name);
                    }}
                  >
                    <Undo2 className="ui-icon" aria-hidden="true" focusable="false" /> Восстановить
                  </button>
                ) : (
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', minHeight: '20px' }}>
                    {/* Priority Queue Reorder Rockers */}
                    {isInPriority ? (
                      <div style={{ display: 'flex', gap: '3px', alignItems: 'center' }}>
                        <button
                          className="node-chip"
                          style={{ minHeight: '24px', padding: '0 5px', fontSize: 'var(--fs-xs)', fontWeight: 700 }}
                          title="Повысить приоритет (переместить выше в очереди)"
                          disabled={!reorder.canStep(game.name, 'up')}
                          aria-label={`Поднять в очереди: ${game.name}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            playClick();
                            reorder.step(game.name, 'up');
                          }}
                        >
                          <ChevronUp className="ui-icon" aria-hidden="true" focusable="false" />
                        </button>
                        <button
                          className="node-chip"
                          style={{ minHeight: '24px', padding: '0 5px', fontSize: 'var(--fs-xs)', fontWeight: 700 }}
                          title="Понизить приоритет (переместить ниже в очереди)"
                          disabled={!reorder.canStep(game.name, 'down')}
                          aria-label={`Опустить в очереди: ${game.name}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            playClick();
                            reorder.step(game.name, 'down');
                          }}
                        >
                          <ChevronDown className="ui-icon" aria-hidden="true" focusable="false" />
                        </button>
                        <QueuePosition entry={game.name} name={game.name} shown={priorityIndex + 1} reorder={reorder} playClick={playClick} />
                      </div>
                    ) : <div />}

                    <div style={{ display: 'flex', gap: '4px', alignItems: 'center' }}>
                      <button
                        className="cover-exclude-btn"
                        title="Скрыть / в исключения"
                        aria-label="Исключить"
                        onClick={(e) => {
                          e.stopPropagation();
                          playClick();
                          onAddToExcluded(game.name);
                        }}
                      >
                        <span aria-hidden="true"><Ban className="ui-icon" aria-hidden="true" focusable="false" /></span>
                      </button>
                      {game.is_installed && (
                        <button
                          className="node-chip"
                          style={{ minHeight: '24px', padding: '0 4px', fontSize: 'var(--fs-xs)' }}
                          title="Удалить из списка установленных"
                          onClick={(e) => {
                            e.stopPropagation();
                            playClick();
                            handleRemoveInstalled(game.name);
                          }}
                        >
                          <Trash2 style={{ width: '10px', height: '10px' }} aria-hidden="true" focusable="false" />
                        </button>
                      )}
                    </div>
                  </div>
                )}

                {/* 3-Position Rocker Switch (.rocker-3p): IDLE (Вне очереди) / QUEUE (В очередь) / FORCE (Фармить сейчас) */}
                <div className="rocker-3p" data-mode={isForced ? "FORCE #1" : isInPriority ? "QUEUE" : "IDLE"}>
                  <span 
                    className={`r-step ${!isInPriority && !isForced ? 'idle' : ''}`}
                    data-state="IDLE"
                    onClick={() => {
                      playClick();
                      if (isForced && onCancelForceFarm) onCancelForceFarm();
                      if (isInPriority) onRemoveFromPriority(game.name);
                    }}
                    title="Не в очереди: игра убирается из очереди приоритетов. Она фармится только в режиме «очередь + любые», после игр очереди"
                  >
                    Вне очереди
                  </span>
                  <span 
                    className={`r-step ${isInPriority && !isForced ? 'queue' : ''} ${isExcluded || isRemoved ? 'opacity-40 cursor-not-allowed' : ''}`}
                    data-state="QUEUE"
                    onClick={() => {
                      playClick();
                      if (isExcluded || isRemoved) {
                        if (onShowToast) onShowToast(isExcluded ? 'В исключениях (нельзя в очередь)' : 'В удалённых (нельзя в очередь)');
                        return;
                      }
                      if (isForced && onCancelForceFarm) onCancelForceFarm();
                      if (!isInPriority) onAddToPriority(game.name);
                    }}
                    title={isExcluded ? 'В исключениях (нельзя в очередь)' : isRemoved ? 'В удалённых (нельзя в очередь)' : 'В очереди: игра фармится раньше игр не из очереди, в порядке очереди'}
                  >
                    В очереди
                  </span>
                  <span 
                    className={`r-step ${isForced ? 'force' : ''} ${isExcluded || isRemoved || noFarm ? 'opacity-40 cursor-not-allowed' : ''}`}
                    data-state="FORCE #1"
                    onClick={() => {
                      playClick();
                      if (isExcluded || isRemoved) {
                        if (onShowToast) onShowToast(isExcluded ? 'В исключениях (нельзя в очередь)' : 'В удалённых (нельзя в очередь)');
                        return;
                      }
                      if (noFarm) {
                        if (onShowToast) onShowToast(noFarm);
                        return;
                      }
                      if (isForced) {
                        if (onCancelForceFarm) onCancelForceFarm();
                      } else {
                        if (onForceFarm) onForceFarm(game.name);
                      }
                    }}
                    title={isExcluded ? 'В исключениях (нельзя в очередь)' : isRemoved ? 'В удалённых (нельзя в очередь)' : isForced ? 'Нажмите для отмены принудительного фарма' : noFarm ?? 'Собирать сейчас: игра встаёт первой поверх очереди, пока вы не отмените или не получены все её награды'}
                  >
                    Фармить сейчас
                  </span>
                </div>
              </div>
            );
          })
        )}
        {dragEnabled && <QueueEndZone reorder={reorder} />}
      </div>

      {activeFilter === 'rewards' && <RewardHiddenList campaigns={hiddenRewards} onRestore={rewardActions.restore} playClick={playClick} />}
    </div>
  );
};
