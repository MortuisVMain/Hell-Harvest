import { X } from 'lucide-react';
import type { RewardCampaign } from '../types';
import { rewardCategoryLine, rewardProgressPercent, rewardQueueStatus } from '../utils/rewardCampaigns.mjs';
import { RewardThumb } from './RewardCampaignsGroup';
import { QueuePosition, QueueRocker } from './QueueOrderControls';
import type { QueueReorder } from '../hooks/useQueueReorder';

interface RewardQueueRowProps {
  entry: string; // the priority_games entry, reward:<id>
  name: string;
  campaign: RewardCampaign | null; // null: the campaign no longer exists
  shown: number; // the number on the position badge
  reorder: QueueReorder;
  onForce?: (entry: string) => void;
  onRemove: (entry: string) => void;
  playClick: () => void;
}

/** A reward campaign in the dashboard queue: the same row as a game, with the НАГРАДА chip and today's watch progress. */
export function RewardQueueRow({ entry, name, campaign, shown, reorder, onForce, onRemove, playClick }: RewardQueueRowProps) {
  const status = rewardQueueStatus(campaign);
  const pct = rewardProgressPercent(campaign);
  const detail = campaign ? rewardCategoryLine(campaign) : '';
  return (
    <div
      className={`queue-row ${reorder.rowClass(entry)}`}
      {...reorder.rowProps(entry)}
      onClick={() => {
        if (!campaign) return;
        playClick();
        onForce?.(entry);
      }}
      title={campaign ? `Кликните для переключения фарма на ${name} · ${detail}` : undefined}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: '9px', minWidth: 0, flex: 1 }}>
        <RewardThumb image={campaign?.image ?? null} name={campaign ? name : '?'} />
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: 'var(--fs-sm)', fontWeight: 700 }}>
            <span className="new-campaign-chip reward-chip reward-chip-inline">НАГРАДА</span>
            <span style={{ minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={name}>{name}</span>
            <span style={{ marginLeft: 'auto', display: 'inline-flex' }}>
              <QueuePosition entry={entry} name={name} shown={shown} reorder={reorder} playClick={playClick} />
            </span>
          </div>
          <div title={detail || undefined} style={{ fontSize: 'var(--fs-xs)', color: 'var(--text-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {campaign ? status.label : 'Её больше нет на Twitch, запись остаётся в очереди.'}
          </div>
        </div>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }} onClick={(e) => e.stopPropagation()}>
        {campaign ? (
          <span className="tabular" style={{ fontSize: 'var(--fs-xs)', fontWeight: 700, color: status.kind !== 'none' && pct > 0 ? 'var(--led-mint)' : 'var(--text-muted)' }}>
            {status.kind === 'none' ? '—' : `${pct}%`}
          </span>
        ) : (
          <button className="tactile-btn" style={{ minHeight: '24px', fontSize: 'var(--fs-xs)' }} aria-label="Убрать из очереди: кампания наград закончилась" onClick={() => { playClick(); onRemove(entry); }}>
            <X className="ui-icon" aria-hidden="true" focusable="false" /> Убрать
          </button>
        )}
        <QueueRocker entry={entry} name={name} reorder={reorder} playClick={playClick} />
      </div>
    </div>
  );
}
