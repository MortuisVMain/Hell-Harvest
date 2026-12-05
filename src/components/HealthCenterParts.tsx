import { AlertTriangle, Check, ClipboardCopy, FileText, FolderOpen, Loader2, RefreshCw, RotateCcw, Archive, Bug, X, Eraser, Wrench, ShieldCheck, ChevronDown } from 'lucide-react';
import React from 'react';
import type { AutoFix, CheckArea, DiagnosticCheck, FixAllState, FixAllSummary, FixResult, StepAction } from '../utils/serviceDiagnostics.mjs';
import { restartOffered, splitAutoFixes, statusView } from '../utils/serviceDiagnostics.mjs';
import { formatLocalTime as formatTime } from '../utils/healthCenter.mjs';
import { uiLocale } from '../i18n';

const formatLocalTime = (seconds: number) => formatTime(seconds, uiLocale());

export const AREA_TITLE: Record<CheckArea, string> = {
  service: 'Служба', twitch: 'Twitch', steam: 'Steam', giveaways: 'Раздачи', network: 'Сеть', updates: 'Обновления', settings: 'Настройки', system: 'Система',
};

export const TONE_COLOR = { ok: 'var(--led-mint)', warn: 'var(--led-amber)', fail: 'var(--led-rose)' } as const;

const HEADING_STYLE: React.CSSProperties = { color: 'var(--text-secondary)', fontSize: 'var(--fs-xs)', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.04em' };

export interface HealthEvent { time: number; checkId: string; area: string; title: string; status: string; event: 'found' | 'fixed' }

const LIST_STYLE: React.CSSProperties = { paddingLeft: '1.25rem', listStyle: 'decimal' };

// What a fix said, under the row that offered it (or on its own when the fix made the row go away): what was done, what is left for the user;
// a restart is offered when the fix needs one
export const FixNotice: React.FC<{ notice: FixResult; onRestart: () => void }> = ({ notice, onRestart }) => (
  <div role={notice.ok ? 'status' : 'alert'} className="mt-1.5 whitespace-pre-wrap break-words" style={{ color: notice.ok ? 'var(--led-mint)' : 'var(--led-rose)', fontSize: 'var(--fs-xs)' }}>
    {notice.message}
    {notice.done.length > 0 && (
      <div className="mt-1">
        <strong>Сделано:</strong>
        <ul style={{ paddingLeft: '1.25rem', listStyle: 'disc' }}>{notice.done.map((d, i) => <li key={i}>{d}</li>)}</ul>
      </div>
    )}
    {notice.steps.length > 0 && (
      <div className="mt-1" style={{ color: 'var(--text-primary)' }}>
        <strong>Осталось сделать вам:</strong>
        <ol style={LIST_STYLE}>{notice.steps.map((d, i) => <li key={i}>{d}</li>)}</ol>
      </div>
    )}
    {restartOffered(notice) && (
      <div>
        <button className="tactile-btn mt-1.5" onClick={onRestart}>
          <RotateCcw className="ui-icon" aria-hidden="true" focusable="false" /> Перезапустить приложение
        </button>
      </div>
    )}
  </div>
);

const ADMIN_TIP = 'Нужны права администратора: помощник сделает без запроса, иначе Windows спросит разрешение';

// The row's fix button; an elevated fix shows a shield and says why in the tooltip
export const FixButton: React.FC<{ check: DiagnosticCheck; fixing: string | null; busy: boolean; onFix: () => void }> = ({ check, fixing, busy, onFix }) => {
  const fix = check.fix!;
  return (
    <button className="tactile-btn mt-1.5 mr-1.5" disabled={busy} onClick={onFix} title={fix.elevated ? ADMIN_TIP : undefined}>
      {fixing === fix.id
        ? <Loader2 className="ui-icon animate-spin" aria-hidden="true" focusable="false" />
        : <Wrench className="ui-icon" aria-hidden="true" focusable="false" />} {fix.label}
      {fix.elevated && <ShieldCheck className="ui-icon" aria-hidden="true" focusable="false" style={{ color: 'var(--led-amber)' }} />}
    </button>
  );
};

interface StepsProps {
  id: string;
  steps: string[];
  stepActions: StepAction[];
  open: boolean;
  onToggle: () => void;
  onAction: (type: string) => void;
}

// «Как исправить»: the numbered manual steps of a row, with the buttons that open the right system page
export const StepsToggle: React.FC<StepsProps> = ({ id, steps, stepActions, open, onToggle, onAction }) => (
  <div className="mt-1.5">
    <button className="tactile-btn" aria-expanded={open} aria-controls={`diag-steps-${id}`} onClick={onToggle}>
      <ChevronDown className="ui-icon" aria-hidden="true" focusable="false" style={{ transform: open ? 'rotate(180deg)' : undefined }} /> Как исправить
    </button>
    {open && (
      <div id={`diag-steps-${id}`} className="mt-1.5 flex flex-col gap-1.5" style={{ fontSize: 'var(--fs-xs)', color: 'var(--text-primary)' }}>
        <ol style={LIST_STYLE}>{steps.map((st, i) => <li key={i} className="whitespace-pre-wrap break-words">{st}</li>)}</ol>
        {stepActions.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {stepActions.map((a) => (
              <button key={a.type} className="tactile-btn" onClick={() => onAction(a.type)} aria-label={a.label}>
                <FolderOpen className="ui-icon" aria-hidden="true" focusable="false" /> {a.label}
              </button>
            ))}
          </div>
        )}
      </div>
    )}
  </div>
);

interface FixAllBarProps {
  count: number;
  busy: boolean;
  run: FixAllState | null;
  onStart: () => void;
  onCancel: () => void;
}

// «Исправить всё»: one button for every fix that needs no sign-in page; while it runs, the progress and a cancel (after the current fix)
export const FixAllBar: React.FC<FixAllBarProps> = ({ count, busy, run, onStart, onCancel }) => (
  <div className="flex flex-wrap items-center gap-2">
    {!run && (
      <button className="tactile-btn active-mint" disabled={busy || count === 0} onClick={onStart}>
        <Wrench className="ui-icon" aria-hidden="true" focusable="false" /> Исправить всё
      </button>
    )}
    {run && (
      <>
        <span role="status" className="flex items-center gap-2" style={{ color: 'var(--text-secondary)', fontSize: 'var(--fs-xs)' }}>
          <Loader2 className="ui-icon animate-spin" aria-hidden="true" focusable="false" />
          <span>Исправляем</span><span className="tabular">{Math.min(run.results.length + 1, run.queue.length)} / {run.queue.length}</span>
        </span>
        <button className="tactile-btn" disabled={run.cancelled} onClick={onCancel}>
          <X className="ui-icon" aria-hidden="true" focusable="false" /> {run.cancelled ? 'Остановится после текущего' : 'Отменить после текущего'}
        </button>
      </>
    )}
  </div>
);

// What a «Исправить всё» run achieved
export const FixAllSummaryCard: React.FC<{ summary: FixAllSummary; onClose: () => void; onRestart: () => void }> = ({ summary, onClose, onRestart }) => (
  <section className="flex flex-col gap-1.5 rounded-lg border border-(--border-subtle) p-2.5" aria-labelledby="diag-fixall-title" role="status" style={{ fontSize: 'var(--fs-xs)' }}>
    <div className="flex items-center gap-2">
      <h3 id="diag-fixall-title" className="flex-1" style={HEADING_STYLE}>Итог исправления</h3>
      <button className="tactile-btn" onClick={onClose} aria-label="Закрыть"><X className="ui-icon" aria-hidden="true" focusable="false" /></button>
    </div>
    {summary.fixed.length > 0 && (
      <div style={{ color: 'var(--led-mint)' }}><strong>Исправлено:</strong> <span>{summary.fixed.join(', ')}</span></div>
    )}
    {summary.pendingRestart.length > 0 && (
      <div style={{ color: 'var(--text-primary)' }}>
        <strong>Применится после перезапуска:</strong> <span>{summary.pendingRestart.join(', ')}</span>
      </div>
    )}
    {summary.needsRestart && (
      <div>
        <span>Изменения вступят в силу после перезапуска приложения.</span>
        <div>
          <button className="tactile-btn mt-1.5" onClick={onRestart}>
            <RotateCcw className="ui-icon" aria-hidden="true" focusable="false" /> Перезапустить приложение
          </button>
        </div>
      </div>
    )}
    {summary.failed.length > 0 && (
      <div style={{ color: 'var(--led-rose)' }}>
        <strong>Не удалось:</strong>
        <ul style={{ paddingLeft: '1.25rem', listStyle: 'disc' }}>{summary.failed.map((f, i) => <li key={i} className="whitespace-pre-wrap break-words">{f.label}{f.message ? `: ${f.message}` : ''}</li>)}</ul>
      </div>
    )}
    {summary.leftSteps.length > 0 && (
      <div style={{ color: 'var(--text-primary)' }}>
        <strong>Осталось сделать вам:</strong>
        {summary.leftSteps.map((g, i) => (
          <div key={i} className="mt-1"><em>{g.title}</em><ol style={LIST_STYLE}>{g.steps.map((st, j) => <li key={j}>{st}</li>)}</ol></div>
        ))}
      </div>
    )}
    {summary.fixed.length === 0 && summary.pendingRestart.length === 0 && summary.failed.length === 0 && <span style={{ color: 'var(--text-secondary)' }}>Ничего не выполнено.</span>}
  </section>
);

// «Исправлено автоматически»: what the background self-repair of the service did on its own
export const AutoFixesSection: React.FC<{ fixes: AutoFix[] }> = ({ fixes }) => {
  if (fixes.length === 0) return null;
  const { fixed, failed } = splitAutoFixes(fixes);
  const list = (items: AutoFix[], failedList: boolean) => (
    <ul className="flex flex-col gap-1">
      {items.map((f, i) => (
        <li key={`${f.id}-${f.at}-${i}`} className="flex gap-2 items-baseline" style={{ fontSize: 'var(--fs-xs)' }}>
          {f.at !== null && <span className="tabular shrink-0" style={{ color: 'var(--text-muted)' }}>{formatLocalTime(f.at)}</span>}
          <span className="min-w-0 break-words" style={{ color: failedList ? 'var(--led-rose)' : 'var(--text-primary)' }}>{f.message || f.id}{f.done.length > 0 ? ` (${f.done.join('; ')})` : ''}</span>
        </li>
      ))}
    </ul>
  );
  return (
    <>
      {fixed.length > 0 && (
        <section className="flex flex-col gap-1.5" aria-labelledby="diag-autofix-title">
          <h3 id="diag-autofix-title" style={HEADING_STYLE}>Исправлено автоматически</h3>
          {list(fixed, false)}
        </section>
      )}
      {failed.length > 0 && (
        <section className="flex flex-col gap-1.5" aria-labelledby="diag-autofix-failed-title">
          <h3 id="diag-autofix-failed-title" style={HEADING_STYLE}>Не удалось исправить автоматически</h3>
          {list(failed, true)}
        </section>
      )}
    </>
  );
};

export const StatusIcon: React.FC<{ status: string }> = ({ status }) => {
  const { icon, tone } = statusView(status);
  const Icon = icon === 'check' ? Check : icon === 'alert' ? AlertTriangle : X;
  return <Icon className="ui-icon shrink-0" style={{ color: TONE_COLOR[tone] }} aria-hidden="true" focusable="false" />;
};

interface SummaryProps {
  hasHost: boolean;
  running: boolean;
  hasChecks: boolean;
  overall: 'ok' | 'warn' | 'fail';
  counts: { fail: number; warn: number };
  lastCheck: number | null;
  busy: boolean;
  events: HealthEvent[];
  onRun: () => void;
}

// "Сводка": the overall state, when the last check ran, the button to run one now and the recent problems found or fixed
export const SummarySection: React.FC<SummaryProps> = ({ hasHost, running, hasChecks, overall, counts, lastCheck, busy, events, onRun }) => (
  <div className="flex flex-col gap-3">
    {hasHost && !running && hasChecks && (
      <p style={{ color: TONE_COLOR[overall] }}>
        {overall === 'ok' ? 'Всё в порядке.' : overall === 'warn' ? 'Есть предупреждения.' : 'Найдены проблемы.'}
        {counts.fail > 0 && <> Проблем: {counts.fail}.</>}
        {counts.warn > 0 && <> Предупреждений: {counts.warn}.</>}
      </p>
    )}
    <p style={{ color: 'var(--text-secondary)', fontSize: 'var(--fs-xs)' }}>
      {lastCheck !== null ? <>Последняя проверка: {formatLocalTime(lastCheck)}</> : 'Проверок ещё не было.'}
    </p>
    <div>
      <button className="tactile-btn active-mint" disabled={busy || !hasHost} onClick={onRun}>
        {running ? <Loader2 className="ui-icon animate-spin" aria-hidden="true" focusable="false" /> : <RefreshCw className="ui-icon" aria-hidden="true" focusable="false" />} Проверить сейчас
      </button>
    </div>
    <section className="flex flex-col gap-1.5" aria-labelledby="health-history-title">
      <h3 id="health-history-title" style={HEADING_STYLE}>Недавние события</h3>
      {events.length === 0 && <p style={{ color: 'var(--text-secondary)', fontSize: 'var(--fs-xs)' }}>Событий пока нет.</p>}
      {events.length > 0 && (
        <ul className="flex flex-col gap-1">
          {events.map((e, i) => (
            <li key={`${e.checkId}-${e.time}-${i}`} className="flex gap-2 items-baseline" style={{ fontSize: 'var(--fs-xs)' }}>
              <span className="tabular shrink-0" style={{ color: 'var(--text-muted)' }}>{formatLocalTime(e.time)}</span>
              <span className="shrink-0" style={{ color: e.event === 'fixed' ? 'var(--led-mint)' : TONE_COLOR[e.status === 'warn' ? 'warn' : 'fail'] }}>{e.event === 'fixed' ? 'Исправлено' : 'Найдено'}</span>
              <span className="min-w-0 break-words" style={{ color: 'var(--text-primary)' }}>{e.title}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  </div>
);

interface DeveloperProps {
  report: string;
  exporting: string | null;
  copied: boolean;
  result: { kind: string; ok: boolean; message: string } | null;
  onCopy: () => void;
  onExport: (type: 'SAVE_HEALTH_REPORT' | 'COLLECT_HEALTH_LOGS' | 'REPORT_HEALTH_PROBLEM') => void;
}

// "Для разработчика": the report as text, as a file, the logs as a ZIP, and a report of the problem to the project
export const DeveloperSection: React.FC<DeveloperProps> = ({ report, exporting, copied, result, onCopy, onExport }) => (
  <div className="flex flex-col gap-2.5">
    <p style={{ color: 'var(--text-secondary)', fontSize: 'var(--fs-xs)' }}>Отчёты и логи очищены: путь профиля, Steam ID, токены и имена скрыты.</p>
    <div className="flex flex-wrap gap-2">
      <button className="tactile-btn" disabled={!report} onClick={onCopy}>
        <ClipboardCopy className="ui-icon" aria-hidden="true" focusable="false" /> {copied ? 'Скопировано' : 'Скопировать отчёт'}
      </button>
      <button className="tactile-btn" disabled={!report || exporting !== null} onClick={() => onExport('SAVE_HEALTH_REPORT')}>
        {exporting === 'report' ? <Loader2 className="ui-icon animate-spin" aria-hidden="true" focusable="false" /> : <FileText className="ui-icon" aria-hidden="true" focusable="false" />} Сохранить отчёт в файл
      </button>
      <button className="tactile-btn" disabled={exporting !== null} onClick={() => onExport('COLLECT_HEALTH_LOGS')}>
        {exporting === 'logs' ? <Loader2 className="ui-icon animate-spin" aria-hidden="true" focusable="false" /> : <Archive className="ui-icon" aria-hidden="true" focusable="false" />} Собрать логи
      </button>
      <button className="tactile-btn" disabled={!report || exporting !== null} onClick={() => onExport('REPORT_HEALTH_PROBLEM')}>
        {exporting === 'issue' ? <Loader2 className="ui-icon animate-spin" aria-hidden="true" focusable="false" /> : <Bug className="ui-icon" aria-hidden="true" focusable="false" />} Сообщить о проблеме
      </button>
    </div>
    {result && (
      <div role={result.ok ? 'status' : 'alert'} className="whitespace-pre-wrap break-words" style={{ color: result.ok ? 'var(--led-mint)' : 'var(--led-rose)', fontSize: 'var(--fs-xs)' }}>{result.message}</div>
    )}
  </div>
);

interface MaintenanceProps {
  busy: boolean;
  canResetWindow: boolean;
  onRestart: () => void;
  onOpenLogs: () => void;
  onResetWindow: () => void;
  watchCard: React.ReactNode;
}

// "Обслуживание": restart the app, the logs folder, reset the window data, the background watch (the same switch as in Settings)
export const MaintenanceSection: React.FC<MaintenanceProps> = ({ busy, canResetWindow, onRestart, onOpenLogs, onResetWindow, watchCard }) => (
  <div className="flex flex-col gap-3">
    <div className="flex flex-wrap gap-2">
      <button className="tactile-btn active-mint" onClick={onRestart}>
        <RotateCcw className="ui-icon" aria-hidden="true" focusable="false" /> Перезапустить приложение
      </button>
      <button className="tactile-btn" onClick={onOpenLogs}>
        <FolderOpen className="ui-icon" aria-hidden="true" focusable="false" /> Открыть папку логов
      </button>
      <button className="tactile-btn" disabled={busy || !canResetWindow} onClick={onResetWindow}>
        <Eraser className="ui-icon" aria-hidden="true" focusable="false" /> Сбросить данные окна
      </button>
    </div>
    {watchCard}
  </div>
);
