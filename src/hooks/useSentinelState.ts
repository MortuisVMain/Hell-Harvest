import { useState, useEffect, useRef } from 'react';
import { snapshotKeys, rollbackSettings } from '../utils/tabVisibility.mjs';
import { mergeIncomingSettings } from '../utils/settingsMerge.mjs';
import { followBackendLanguage } from '../i18n';
import { followBackendTextScale } from '../utils/textScale';
import { setServerCovers } from '../utils/gameBoxArts';
import { withServiceToken } from '../utils/serviceAuth.mjs';
import { shouldPollHttp } from '../utils/liveSync.mjs';
import { isRewardQueueEntry, queueItems } from '../utils/rewardCampaigns.mjs';
import { ConnectionPhase, FullSentinelState, SentinelSettings, TrophyItem } from '../types';

// The service took over 15 s to answer after launch (measured): 4 times that still counts as a start, not a failure
const START_GRACE_MS = 60_000;
// Only a test fixture sets this (tools/ui_fixture.js ?grace=); a production build never has it
const startGraceMs = () => {
  const override = (window as unknown as { __SENTINEL_START_GRACE_MS?: unknown }).__SENTINEL_START_GRACE_MS;
  return typeof override === 'number' ? override : START_GRACE_MS;
};

const INITIAL_STATE: FullSentinelState = {
  connected: false,
  user_id: '',
  username: '',
  status_text: 'Подключение к локальному сервису Hell Harvest...',
  watching_channel: null,
  active_drop: null,
  forced_game: null,
  recent_logs: [],
  available_channels: [],
  hardware: {
    is_gaming: false,
    detected_game: null,
    on_battery: false,
    is_paused: false,
    ping_ms: null,
    cpu_percent: 0,
    gpu_percent: null,
  },
  stats: {
    traffic_saved_mb: 0,
    total_drops_claimed: 0,
    channel_points_earned: 0,
    total_farm_hours: 0,
  },
  settings: {
    auto_shutdown_on_complete: false,
    auto_shutdown_mode: 'sleep',
    pause_on_gaming: true,
    pause_on_battery: false,
    native_toasts: true,
    claim_channel_points: true,
    auto_claim_drops: true,
    giveaways_enabled: true,
    disabled_tabs: [],
    streamer_watchdog_enabled: true,
    priority_mode: 1,
    priority_games: [],
    excluded_games: [],
  },
  trophies: [],
  reward_campaigns: [],
  installed_games: [],
  all_catalog_games: [],
};

export function useSentinelState(
  showToast: (msg: string) => void,
  playRewardChime: () => void,
  playClick: () => void
) {
  const [sentinelState, setSentinelState] = useState<FullSentinelState>(INITIAL_STATE);
  // Settings as the service reported or accepted them (no optimistic edits); what the desktop host is told follows this
  const [confirmedSettings, setConfirmedSettings] = useState<Partial<SentinelSettings>>({});
  const latestSettingsRef = useRef(sentinelState.settings);
  latestSettingsRef.current = sentinelState.settings;
  // keys whose POST is in flight (count per key): a pushed snapshot must not overwrite their optimistic value
  const pendingSettingsRef = useRef(new Map<string, number>());
  const [isScanning, setIsScanning] = useState(false);
  // Set once the service is lost, or never answered within the grace period; the polling below decides, no extra timer
  const [serviceLost, setServiceLost] = useState(false);
  // The service does not report when the catalog was last refreshed: remember the last sync it confirmed to us
  const [lastSyncAt, setLastSyncAt] = useState<number | null>(null);

  // Poll backend API
  useEffect(() => {
    let isMounted = true;
    const mountedAt = Date.now();
    let hasAnswered = false;
    const markUnreachable = () => {
      if (isMounted && (hasAnswered || Date.now() - mountedAt >= startGraceMs())) setServiceLost(true);
    };
    const applyStateData = (data: any) => {
      if (!isMounted || !data || typeof data !== 'object') return;
      hasAnswered = true;
      setServiceLost(false);
      if (data.settings && typeof data.settings === 'object') setConfirmedSettings((prev) => ({ ...prev, ...data.settings }));
      setSentinelState((prev) => {
        followBackendLanguage(data.settings?.language);
        followBackendTextScale((data.settings as { ui_text_scale?: unknown } | undefined)?.ui_text_scale);
        setServerCovers(data.covers);
        return {
          ...prev,
          ...data,
          active_drop: data.active_drop,
          connected: true,
          settings: mergeIncomingSettings(prev.settings, data.settings, pendingSettingsRef.current),
          installed_games: data.installed_games || prev.installed_games,
          all_catalog_games: data.all_catalog_games || prev.all_catalog_games,
          ignored_games: data.ignored_games || prev.ignored_games || [],
        };
      });
    };

    const fetchState = async () => {
      if (!hasAnswered) markUnreachable(); // a request that hangs must not keep "starting" forever
      try {
        const res = await fetch('http://127.0.0.1:28492/api/state');
        if (!res.ok) {
          markUnreachable();
          if (isMounted) {
            setSentinelState((prev) => ({
              ...prev,
              connected: false,
              status_text: `Локальный сервис недоступен (HTTP ${res.status})`,
            }));
          }
          return;
        }
        const data = await res.json();
        applyStateData(data);
      } catch (error) {
        markUnreachable();
        if (isMounted) {
          setSentinelState((prev) => ({
            ...prev,
            connected: false,
            status_text: 'Локальный сервис Hell Harvest недоступен',
          }));
        }
      }
    };

    fetchState();
    // On startup, execute initial live drops sync in background once
    fetch('http://127.0.0.1:28492/api/campaigns/sync', { method: 'POST' })
      .then((res) => {
        if (isMounted && res.ok) setLastSyncAt(Date.now());
        return fetchState();
      })
      .catch(() => {});

    let ws: WebSocket | null = null;
    let wsLastMessageAt = 0;
    let wsOpen = false; // HTTP polling below is only the fallback while this is false
    let heldPayload: unknown = null; // newest WebSocket push received while the window was hidden
    let wsReconnectTimer: ReturnType<typeof setTimeout> | null = null;
    const connectWs = () => {
      if (!isMounted || typeof WebSocket === 'undefined' || window.location?.protocol === 'file:') return;
      try {
        ws = new WebSocket(withServiceToken('ws://127.0.0.1:28492/ws'));
        ws.onopen = () => { wsOpen = true; wsLastMessageAt = Date.now(); };
        ws.onmessage = (ev) => {
          wsLastMessageAt = Date.now();
          try {
            const payload = JSON.parse(ev.data);
            if (payload && typeof payload === 'object' && ('status_text' in payload || 'settings' in payload)) {
              // hidden in the tray: keep only the newest push, the visible-again handler applies it (no re-render of the whole app every 5 s)
              if (document.hidden) heldPayload = payload;
              else applyStateData(payload);
            }
          } catch {}
        };
        ws.onclose = () => {
          wsOpen = false;
          if (isMounted) {
            fetchState(); // polling resumes at once, not at the next tick
            wsReconnectTimer = setTimeout(connectWs, 5000);
          }
        };
        ws.onerror = () => {
          wsOpen = false;
          try { ws?.close(); } catch {}
        };
      } catch {}
    };
    connectWs();

    const handleWakeupMsg = (event: any) => {
      try {
        const msg = typeof event.data === 'string' ? JSON.parse(event.data) : event.data;
        if (msg?.type === 'WAKEUP_SYNC') {
          fetchState();
        }
      } catch {}
    };
    const handleFocusWakeup = () => {
      if (document.visibilityState === 'visible') {
        if (heldPayload) { applyStateData(heldPayload); heldPayload = null; }
        fetchState();
      }
    };
    window.addEventListener('message', handleWakeupMsg);
    (window as any).chrome?.webview?.addEventListener('message', handleWakeupMsg);
    window.addEventListener('focus', handleFocusWakeup);
    document.addEventListener('visibilitychange', handleFocusWakeup);

    const interval = setInterval(() => { if (shouldPollHttp(wsOpen, Date.now() - wsLastMessageAt, document.hidden)) fetchState(); }, 3000);
    return () => {
      isMounted = false;
      clearInterval(interval);
      if (wsReconnectTimer) clearTimeout(wsReconnectTimer);
      try { ws?.close(); } catch {}
      window.removeEventListener('message', handleWakeupMsg);
      (window as any).chrome?.webview?.removeEventListener('message', handleWakeupMsg);
      window.removeEventListener('focus', handleFocusWakeup);
      document.removeEventListener('visibilitychange', handleFocusWakeup);
    };
  }, []);

  // Toggle Game Priority
  const handleTogglePriority = async (gameIdentifier: string) => {
    const found = sentinelState.all_catalog_games.find(
      (g) => g.id.toLowerCase() === gameIdentifier.toLowerCase() || g.name.toLowerCase() === gameIdentifier.toLowerCase()
    );
    const targetName = found ? found.name : gameIdentifier;

    const currentPriority = Array.isArray(sentinelState.settings?.priority_games)
      ? sentinelState.settings.priority_games
      : [];

    const isPriority = currentPriority.some(
      (name) => name && name.toLowerCase() === targetName.toLowerCase()
    );

    const newPriority = isPriority
      ? currentPriority.filter((name) => name && name.toLowerCase() !== targetName.toLowerCase())
      : [...currentPriority, targetName];

    let updatedCatalog = sentinelState.all_catalog_games;
    if (!found) {
      const customItem = {
        id: targetName.toLowerCase().replace(/[^a-z0-9]/g, '_') || `game_${Date.now()}`,
        name: targetName,
        is_installed: false,
        has_drops: true,
        category: 'Пользовательская / Twitch Drops',
      };
      updatedCatalog = [customItem, ...sentinelState.all_catalog_games];
    }

    setSentinelState((prev) => ({ ...prev, all_catalog_games: updatedCatalog }));

    await saveSettingsChange({ priority_games: newPriority });

    showToast(isPriority ? `"${targetName}" удалена из приоритета` : `"${targetName}" добавлена в очередь фарма`);
  };

  // Toggle Game Exclude
  const handleToggleExclude = async (gameIdentifier: string) => {
    const found = sentinelState.all_catalog_games.find(
      (g) => g.id.toLowerCase() === gameIdentifier.toLowerCase() || g.name.toLowerCase() === gameIdentifier.toLowerCase()
    );
    const targetName = found ? found.name : gameIdentifier;

    const currentExcluded = Array.isArray(sentinelState.settings?.excluded_games)
      ? sentinelState.settings.excluded_games
      : [];

    const isExcluded = currentExcluded.some(
      (name) => name && name.toLowerCase() === targetName.toLowerCase()
    );

    const newExcluded = isExcluded
      ? currentExcluded.filter((name) => name && name.toLowerCase() !== targetName.toLowerCase())
      : [...currentExcluded, targetName];

    await saveSettingsChange({ excluded_games: newExcluded });

    showToast(isExcluded ? `"${targetName}" возвращена в ротацию` : `"${targetName}" исключена из дропов`);
  };

  // Toggle User Linked Game with fuzzy match (e.g. Hunt: Showdown 1896 matches Hunt: Showdown)
  const handleToggleUserLinked = async (gameName: string) => {
    const currentLinked = Array.isArray(sentinelState.settings?.user_linked_games)
      ? sentinelState.settings.user_linked_games
      : [];

    const isGameMatch = (a: string, b: string) => {
      if (!a || !b) return false;
      const cleanA = a.toLowerCase().replace(/[^a-z0-9]/g, '');
      const cleanB = b.toLowerCase().replace(/[^a-z0-9]/g, '');
      if (cleanA === cleanB) return true;
      if (cleanA.length >= 5 && cleanB.length >= 5) {
        if (cleanA.includes(cleanB) || cleanB.includes(cleanA)) return true;
      }
      return false;
    };

    const isLinked = currentLinked.some((name) => isGameMatch(name, gameName));

    const newLinked = isLinked
      ? currentLinked.filter((name) => !isGameMatch(name, gameName))
      : [...currentLinked, gameName];

    const updatedCatalog = sentinelState.all_catalog_games.map((g) => {
      if (isGameMatch(g.name, gameName)) {
        return {
          ...g,
          is_account_connected: !isLinked,
        };
      }
      return g;
    });

    setSentinelState((prev) => ({
      ...prev,
      settings: { ...prev.settings, user_linked_games: newLinked },
      all_catalog_games: updatedCatalog,
    }));

    try {
      await fetch('http://127.0.0.1:28492/api/games/toggle-linked', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ game: gameName }),
      });
    } catch {
      // Standalone mode
    }

    showToast(isLinked ? `Привязка для "${gameName}" снята` : `"${gameName}" отмечена как привязанная`);
  };

  // The only way settings are saved: merge into the latest state, post just the changed fields
  // (the service merges partial updates), so a stale snapshot can never bring back an old value.
  // A change the service refused or never received is rolled back (only the changed keys), so the page never shows
  // a state the service does not have; confirmedSettings only ever holds what the service said or accepted.
  const saveSettingsChange = async (changes: Partial<SentinelSettings>) => {
    const previous = snapshotKeys(latestSettingsRef.current, changes);
    setSentinelState((prev) => ({ ...prev, settings: { ...prev.settings, ...changes } }));
    const rollBack = () => setSentinelState((prev) => ({ ...prev, settings: rollbackSettings(prev.settings, previous, changes) }));
    const pending = pendingSettingsRef.current;
    const keys = Object.keys(changes);
    keys.forEach((key) => pending.set(key, (pending.get(key) || 0) + 1));

    try {
      const res = await fetch('http://127.0.0.1:28492/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(changes),
      });
      if (!res.ok) {
        console.error('settings: the service refused the change', res.status, Object.keys(changes));
        showToast('Не удалось сохранить настройку');
        rollBack();
        return;
      }
      setConfirmedSettings((prev) => ({ ...prev, ...changes }));
    } catch (err) {
      console.error('settings: the service is unreachable, the change is rolled back', Object.keys(changes), err);
      showToast('Не удалось сохранить настройку');
      rollBack();
    } finally {
      keys.forEach((key) => {
        const left = (pending.get(key) || 1) - 1;
        if (left > 0) pending.set(key, left);
        else pending.delete(key);
      });
    }
  };
  const handleUpdateSettings = saveSettingsChange;

  // Claim Drop
  const handleClaimNow = async (dropId?: string) => {
    if (!sentinelState.active_drop) {
      showToast('В данный момент нет готовых к зачислению дропов. Hell Harvest автоматически заберет дроп при достижении 100%.');
      return;
    }

    if (!sentinelState.active_drop.can_claim && !sentinelState.active_drop.is_claimed && sentinelState.active_drop.progress_percent < 100) {
      showToast(`Дроп еще фармится (${sentinelState.active_drop.progress_percent}%). Он будет зачислен автоматически при завершении!`);
      return;
    }

    const newTrophy: TrophyItem = {
      id: `tr-${Date.now()}`,
      date: new Date().toISOString().replace('T', ' ').substring(0, 16),
      game: sentinelState.active_drop.game,
      drop_name: sentinelState.active_drop.name,
      campaign: 'Twitch Drops Campaign',
      status: 'Claimed',
    };

    setSentinelState((prev) => ({
      ...prev,
      trophies: [newTrophy, ...prev.trophies],
      stats: {
        ...prev.stats,
        total_drops_claimed: prev.stats.total_drops_claimed + 1,
      },
      active_drop: {
        ...prev.active_drop!,
        is_claimed: true,
        can_claim: false,
      },
    }));

    try {
      await fetch('http://127.0.0.1:28492/api/claim', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ drop_id: dropId }),
      });
    } catch {
      // Standalone mode
    }

    playRewardChime();
    showToast(`Награда "${sentinelState.active_drop.name}" успешно зачислена в инвентарь!`);
  };

  // Manual Refresh
  const handleManualRefresh = async () => {
    playClick();
    showToast('Синхронизация инвентаря и активных кампаний...');
    try {
      const res = await fetch('http://127.0.0.1:28492/api/sync', { method: 'POST' });
      if (res.ok) {
        const stateRes = await fetch('http://127.0.0.1:28492/api/state');
        if (stateRes.ok) {
          const stateData = await stateRes.json();
          setSentinelState((prev) => ({
            ...prev,
            ...stateData,
            connected: true,
            installed_games: stateData.installed_games || prev.installed_games,
            all_catalog_games: stateData.all_catalog_games || prev.all_catalog_games,
          }));
        }
        setLastSyncAt(Date.now());
        showToast('Данные Twitch Drops успешно обновлены');
      }
    } catch {
      showToast('Локальное состояние актуализировано');
    }
  };

  // Open Vault File
  const handleOpenVaultFile = () => {
    playClick();
    fetch('http://127.0.0.1:28492/api/open-trophies-file', { method: 'POST' }).catch(() => {});
    showToast('Открытие Trophies.md в локальном редакторе...');
  };

  // Rescan Installed Games
  const handleRescanGames = async () => {
    playClick();
    setIsScanning(true);
    showToast('Глубокое сканирование Steam, Epic Games, GOG и выбранных папок...');
    try {
      const res = await fetch('http://127.0.0.1:28492/api/scan-games', { method: 'POST' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      await handleManualRefresh();
      const count = data.installed_count ?? data.games?.length;
      if (typeof count !== 'number') throw new Error('В ответе сервиса нет количества найденных игр');
      showToast(`Найдено установленных игр: ${count}`);
      return count;
    } catch (error) {
      showToast(`Не удалось завершить сканирование: ${error instanceof Error ? error.message : String(error)}`);
      return null;
    } finally {
      setIsScanning(false);
    }
  };

  // Toggle Daemon Farm Pause / Resume
  const handleToggleDaemon = async () => {
    playClick();
    const willPause = !sentinelState.hardware.is_paused;
    setSentinelState((prev) => ({
      ...prev,
      hardware: {
        ...prev.hardware,
        is_paused: willPause,
      },
    }));
    try {
      const res = await fetch('http://127.0.0.1:28492/api/toggle-daemon', { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        setSentinelState((prev) => ({
          ...prev,
          hardware: {
            ...prev.hardware,
            is_paused: Boolean(data.force_paused),
          },
        }));
      }
    } catch {
      // Standalone mode
    }
    showToast(willPause ? 'Фарм приостановлен пользователем' : 'Фарм возобновлен в штатном режиме');
  };

  // Switch Streamer to next available channel in the current game campaign
  const handleSwitchStreamer = async (skipGame: boolean = false) => {
    playClick();
    showToast(skipGame ? 'Ротация игры: переход к следующей...' : 'Смена стримера: поиск следующей активной трансляции...');
    try {
      await fetch('http://127.0.0.1:28492/api/switch-streamer', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ skip_game: skipGame }),
      });
      setTimeout(handleManualRefresh, 1200);
    } catch {
      showToast('Команда ротации стримера отправлена');
    }
  };

  // Reorder Priority Games (Move UP or DOWN in the queue)
  const handleReorderPriority = async (gameName: string, direction: 'up' | 'down') => {
    playClick();
    const current = [...(sentinelState.settings?.priority_games || [])];
    const idx = current.indexOf(gameName);
    if (idx === -1) return;
    const targetIdx = direction === 'up' ? idx - 1 : idx + 1;
    if (targetIdx < 0 || targetIdx >= current.length) return;

    // Swap positions
    [current[idx], current[targetIdx]] = [current[targetIdx], current[idx]];
    await saveSettingsChange({ priority_games: current });
    // a reward campaign is named by its campaign, never by its queue key
    const shownName = isRewardQueueEntry(gameName)
      ? queueItems([gameName], sentinelState.reward_campaigns, null)[0]?.name ?? gameName
      : gameName;
    showToast(`Приоритет обновлен: ${shownName} перемещен ${direction === 'up' ? 'выше' : 'ниже'}`);
  };

  // Manual Farm Override (Принудительный запуск фарма выбранной игры)
  const handleForceFarm = async (gameName: string) => {
    playClick();
    const previousForced = sentinelState.forced_game ?? null;
    setSentinelState((prev) => ({ ...prev, forced_game: gameName }));
    try {
      const res = await fetch('http://127.0.0.1:28492/api/farm/force', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ game: gameName }),
      });
      if (res.ok) {
        showToast(`Принудительный фокус: ${gameName}`);
      } else {
        // the service explains a refusal (a reward campaign without a category, done for today...) in `message`
        const refusal = await res.json().then((body: { message?: unknown }) => (typeof body?.message === 'string' ? body.message : ''), (err) => {
          console.warn('force farm: the refusal has no readable body', err);
          return '';
        });
        console.error('force farm: refused', res.status, gameName, refusal);
        setSentinelState((prev) => ({ ...prev, forced_game: previousForced }));
        showToast(refusal || `Не удалось переключить фарм на ${gameName}`);
      }
    } catch {
      showToast(`Принудительный фокус: ${gameName}`);
    }
  };

  // Ban or Snooze Streamer
  const handleBanStreamer = async (channelName: string, isSnooze2h: boolean) => {
    playClick();
    const until = isSnooze2h ? Date.now() + 2 * 3600 * 1000 : undefined;
    const reason: 'snooze2h' | 'permaban' = isSnooze2h ? 'snooze2h' : 'permaban';
    const existing = sentinelState.settings.ignored_channels || [];
    const filtered = existing.filter((c) => c.name.toLowerCase() !== channelName.toLowerCase());
    const newIgnored = [...filtered, { name: channelName, until, reason }];
    await saveSettingsChange({ ignored_channels: newIgnored });
    showToast(isSnooze2h ? `Канал "${channelName}" скрыт на 2 часа` : `Канал "${channelName}" добавлен в чёрный список`);
    handleSwitchStreamer(false);
  };

  // Unban Streamer
  const handleUnbanStreamer = async (channelName: string) => {
    playClick();
    const existing = sentinelState.settings.ignored_channels || [];
    const newIgnored = existing.filter((c) => c.name.toLowerCase() !== channelName.toLowerCase());
    await saveSettingsChange({ ignored_channels: newIgnored });
    showToast(`Канал "${channelName}" удалён из черного списка`);
  };

  // Cancel Manual Farm Override (Возврат в авто-очередь)
  const handleCancelForceFarm = async () => {
    playClick();
    setSentinelState((prev) => ({ ...prev, forced_game: null }));
    try {
      await fetch('http://127.0.0.1:28492/api/farm/cancel-force', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      });
      showToast('Ручной фокус сброшен. Возврат в авто-очередь.');
    } catch {
      showToast('Ручной фокус сброшен.');
    }
  };

  const connectionPhase: ConnectionPhase = sentinelState.connected ? 'connected' : serviceLost ? 'unavailable' : 'starting';

  return {
    sentinelState,
    confirmedSettings,
    setSentinelState,
    connectionPhase,
    isScanning,
    handleTogglePriority,
    handleToggleExclude,
    handleUpdateSettings,
    handleClaimNow,
    handleManualRefresh,
    lastSyncAt,
    handleOpenVaultFile,
    handleRescanGames,
    handleToggleDaemon,
    handleSwitchStreamer,
    handleReorderPriority,
    handleForceFarm,
    handleCancelForceFarm,
    handleBanStreamer,
    handleUnbanStreamer,
    handleToggleUserLinked,
  };
}
