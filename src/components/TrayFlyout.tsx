import { AppWindow, Gift, KeyRound, Pause, Play, SkipForward, TriangleAlert } from 'lucide-react';
import React, { useEffect, useMemo } from 'react';
import { FullSentinelState, ConnectionPhase } from '../types';
import { useTickedDrop } from '../hooks/useTickedDrop';
import { flyoutNotice, flyoutNow, flyoutQueue, formatMinutes } from '../utils/trayFlyout';
import { CartridgeCover } from './CartridgeCover';

// The tray flyout (380x640 DIP): what is being farmed, what comes next, and only what needs the user.
// Everything comes from the state App already has; the host window (desktop/MainForm.TrayFlyout.cs) decides when it is shown.
export interface TrayFlyoutProps {
  state: FullSentinelState;
  connectionPhase: ConnectionPhase;
  onToggleFarm: () => void;
  onNext: () => void;
  onOpen: () => void;
  onOpenGiveaways?: () => void; // absent while the Giveaways tab is turned off
  onSignIn: () => void;
  onClose: () => void;
}

export const TrayFlyout: React.FC<TrayFlyoutProps> = ({ state, connectionPhase, onToggleFarm, onNext, onOpen, onOpenGiveaways, onSignIn, onClose }) => {
  const paused = state.hardware.is_paused;
  const drop = useTickedDrop(state.active_drop, paused);
  const settings = state.settings;
  const games = state.all_catalog_games;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const now = useMemo(
    () => flyoutNow(drop, games, state.trophies, state.watching_channel, state.reward_watching, state.reward_campaigns),
    [drop, games, state.trophies, state.watching_channel, state.reward_watching, state.reward_campaigns]
  );
  const queue = useMemo(
    () => flyoutQueue(settings.priority_games, games, state.trophies, state.reward_campaigns, settings.hidden_reward_campaigns, drop?.game, state.reward_watching),
    [settings.priority_games, settings.hidden_reward_campaigns, games, state.trophies, state.reward_campaigns, drop?.game, state.reward_watching]
  );
  const notice = flyoutNotice(state.connected, Boolean(state.user_id), state.oauth_code, queue.link);

  const pct = now?.required ? Math.min(100, Math.max(0, ((now.current ?? 0) / now.required) * 100)) : 0;
  const idleText = connectionPhase === 'starting' ? 'Загружаем данные…' : connectionPhase === 'unavailable' ? 'Служба не отвечает' : paused ? 'Фарм на паузе' : 'Ожидание кампаний';
  const progressText = now && now.current !== null && now.required !== null
    ? now.stages ? `Этап ${now.stages.stageNo} из ${now.stages.total}, ${now.current} из ${now.required} мин` : `${now.current} из ${now.required} мин`
    : null;

  return (
    <section className="tf" aria-label="Hell Harvest">
      <header className="tf-head">
        <h1 className="tf-title">Hell Harvest</h1>
        <button type="button" role="switch" aria-checked={!paused} className="tf-farm" onClick={onToggleFarm} title={paused ? 'Возобновить фарм' : 'Приостановить фарм'}>
          <span className="tf-switch" aria-hidden="true" />
          <span>{paused ? 'Фарм на паузе' : 'Фарм включён'}</span>
        </button>
      </header>

      {now ? (
        <div className="tf-now">
          <div className="tf-now-top">
            <div className="tf-cover"><CartridgeCover name={now.game || now.reward} boxArt={now.art} compact decorative /></div>
            <div className="tf-now-info">
              <span className="tf-now-name" title={now.reward}>{now.reward}</span>
              <span className="tf-sub" title={[now.game, now.channel ? `@${now.channel}` : ''].filter(Boolean).join(', ')}>
                {[now.game, now.channel ? `@${now.channel}` : ''].filter(Boolean).join(', ')}
              </span>
              {now.minutesLeft !== null && (
                <div className="tf-fig">
                  <span className="tf-fig-num tabular">{formatMinutes(now.minutesLeft)}</span>
                  <span className="tf-sub">до награды</span>
                </div>
              )}
            </div>
          </div>
          {now.stages ? (
            <div className="tf-stages" style={{ gridTemplateColumns: `repeat(${now.stages.total}, 1fr)` }} role="img" aria-label={progressText ?? undefined}>
              {now.stages.fills.map((fill, i) => <div key={i} className="tf-seg"><i style={{ width: `${fill}%` }} /></div>)}
            </div>
          ) : now.required !== null ? (
            <div className="tf-stages" style={{ gridTemplateColumns: '1fr' }} role="img" aria-label={progressText ?? undefined}>
              <div className="tf-seg"><i style={{ width: `${pct}%` }} /></div>
            </div>
          ) : null}
          {progressText && <div className="tf-stage-line tabular">{progressText}</div>}
        </div>
      ) : (
        <div className="tf-now tf-idle"><span className="tf-now-name">{idleText}</span></div>
      )}

      {notice && (
        <div className="tf-notice" role="status">
          {notice.kind === 'login' ? <KeyRound className="ui-icon" aria-hidden="true" focusable="false" /> : <TriangleAlert className="ui-icon" aria-hidden="true" focusable="false" />}
          <p title={notice.kind === 'link' ? notice.game : undefined}>{notice.kind === 'login' ? 'Нужен вход в Twitch' : `${notice.game}: привяжите аккаунт`}</p>
          {notice.kind === 'login'
            ? <button type="button" className="tactile-btn active-amber" onClick={onSignIn}>Войти</button>
            : <a className="tactile-btn active-amber" href={notice.url} target="_blank" rel="noreferrer">Привязать</a>}
        </div>
      )}

      <div className="tf-next">
        <span className="tf-cap">Дальше</span>
        {queue.next.length === 0 && <span className="tf-sub tf-empty">В очереди пока нет игр с дропами</span>}
        {queue.next.map((row) => (
          <div key={row.key} className="tf-next-row">
            <div className="tf-cover tf-cover-sm"><CartridgeCover name={row.name} boxArt={row.art} compact decorative /></div>
            <span className="tf-next-name" title={row.name}>{row.name}</span>
            {row.minutesLeft !== null && <span className="tf-sub tabular" title="Сколько ещё смотреть до конца кампании">{formatMinutes(row.minutesLeft)}</span>}
          </div>
        ))}
      </div>

      <footer className="tf-foot">
        <button type="button" className="tactile-btn" onClick={onToggleFarm}>
          {paused ? <Play className="ui-icon" aria-hidden="true" focusable="false" /> : <Pause className="ui-icon" aria-hidden="true" focusable="false" />}
          <span>{paused ? 'Продолжить' : 'Пауза'}</span>
        </button>
        <button type="button" className="tactile-btn" onClick={onNext} title="Перейти к следующей игре в очереди">
          <SkipForward className="ui-icon" aria-hidden="true" focusable="false" /><span>Следующая</span>
        </button>
        {onOpenGiveaways && (
          <button type="button" className="tactile-btn" onClick={onOpenGiveaways}>
            <Gift className="ui-icon" aria-hidden="true" focusable="false" /><span>Раздачи</span>
          </button>
        )}
        <button type="button" className="tactile-btn active-mint" onClick={onOpen} title="Открыть полное окно">
          <AppWindow className="ui-icon" aria-hidden="true" focusable="false" /><span>Открыть</span>
        </button>
      </footer>
    </section>
  );
};
