import { ChevronDown, ChevronUp } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import type { QueueReorder } from '../hooks/useQueueReorder';
import { beforeIndex } from '../utils/queueOrder.mjs';

const BADGE_STYLE: CSSProperties = {
  flexShrink: 0, fontSize: 'var(--fs-xs)', fontWeight: 700, lineHeight: 1.2, padding: '0 5px', borderRadius: '4px',
  border: '1px solid var(--border-subtle)', background: 'var(--bg-well)', color: 'var(--text-secondary)', cursor: 'pointer',
};
const POPOVER_WIDTH = 232;
const POPOVER_HEIGHT = 196;

interface QueuePositionProps {
  entry: string;
  name: string;
  /** the number written on the badge: the place among the visible rows, or the full position */
  shown: number;
  reorder: QueueReorder;
  playClick: () => void;
}

/** The position badge. A click opens a small popover to put the entry on an exact place, first, last or above every visible row. */
export function QueuePosition({ entry, name, shown, reorder, playClick }: QueuePositionProps) {
  const { list } = reorder;
  const full = list.indexOf(entry) + 1;
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [invalid, setInvalid] = useState(false);
  const [place, setPlace] = useState<{ top: number; left: number }>({ top: 0, left: 0 });
  const badge = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const label = `Место в очереди: ${full} из ${list.length}`;
  const aboveVisible = reorder.visible.length > 0 ? beforeIndex(list, entry, reorder.visible[0]) : null;

  const close = (restoreFocus: boolean) => {
    setOpen(false);
    if (restoreFocus) badge.current?.focus();
  };
  const toggle = () => {
    playClick();
    if (open) { close(true); return; }
    const r = badge.current?.getBoundingClientRect();
    if (r) {
      const below = r.bottom + 4 + POPOVER_HEIGHT <= window.innerHeight;
      setPlace({
        top: below ? r.bottom + 4 : Math.max(4, r.top - 4 - POPOVER_HEIGHT),
        left: Math.max(4, Math.min(r.right - POPOVER_WIDTH, window.innerWidth - POPOVER_WIDTH - 4)),
      });
    }
    setText(String(full));
    setInvalid(false);
    setOpen(true);
  };
  useLayoutEffect(() => {
    if (open) { input.current?.focus(); input.current?.select(); }
  }, [open]);
  // outside click, scrolling and resizing close it: the popover is fixed to the viewport and would drift from its badge
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!pop.current?.contains(t) && !badge.current?.contains(t)) setOpen(false);
    };
    const away = () => setOpen(false);
    // only a scroll that moves the badge counts: the auto-scrolling console must not close it
    const scrolled = (e: Event) => {
      const t = e.target;
      if (t instanceof Node && badge.current && t.contains(badge.current)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside, true);
    window.addEventListener('resize', away);
    window.addEventListener('scroll', scrolled, true);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      window.removeEventListener('resize', away);
      window.removeEventListener('scroll', scrolled, true);
    };
  }, [open]);

  const apply = (toIndex: number | null) => {
    playClick();
    close(true);
    reorder.moveTo(entry, toIndex);
  };
  const submit = () => {
    const n = Number(text);
    if (!Number.isInteger(n) || n < 1 || n > list.length) { setInvalid(true); input.current?.focus(); return; }
    apply(n - 1);
  };

  return (
    <span onClick={(e) => e.stopPropagation()} style={{ display: 'inline-flex' }}>
      <button
        ref={badge}
        type="button"
        className="tabular queue-pos-badge"
        style={BADGE_STYLE}
        title={label}
        aria-label={`${label}, ${name}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={toggle}
      >
        #{shown}
      </button>
      {open && createPortal(
        <div
          ref={pop}
          role="dialog"
          aria-label={`Переместить в очереди: ${name}`}
          className="queue-pos-pop"
          style={{ top: place.top, left: place.left, width: POPOVER_WIDTH }}
          onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); close(true); } }}
        >
          <label className="queue-pos-field">
            <span>{`Место в очереди (1–${list.length})`}</span>
            <input
              ref={input}
              type="number"
              min={1}
              max={list.length}
              value={text}
              aria-invalid={invalid}
              aria-describedby={invalid ? 'queuePosError' : undefined}
              onChange={(e) => { setText(e.target.value); setInvalid(false); }}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } }}
            />
          </label>
          {invalid && <div id="queuePosError" role="alert" className="queue-pos-error">{`Введите число от 1 до ${list.length}`}</div>}
          <div className="queue-pos-actions">
            <button type="button" className="tactile-btn active-mint" onClick={submit}>Применить</button>
            <button type="button" className="tactile-btn" disabled={full === 1} onClick={() => apply(0)}>В начало</button>
            <button type="button" className="tactile-btn" disabled={full === list.length} onClick={() => apply(list.length - 1)}>В конец</button>
            <button type="button" className="tactile-btn" disabled={aboveVisible === null} onClick={() => apply(aboveVisible)} title="Перед первой из показанных сейчас игр">Выше всех доступных</button>
          </div>
        </div>,
        document.body
      )}
    </span>
  );
}

/** The two arrows of a queue row: one step through the visible rows, disabled at the visible edges. */
export function QueueRocker({ entry, name, reorder, playClick }: { entry: string; name: string; reorder: QueueReorder; playClick: () => void }) {
  const up = reorder.canStep(entry, 'up');
  const down = reorder.canStep(entry, 'down');
  return (
    <div className="reorder-rocker">
      <button
        type="button"
        onClick={() => { playClick(); reorder.step(entry, 'up'); }}
        disabled={!up}
        style={{ opacity: up ? 1 : 0.2 }}
        title="Поднять в очереди"
        aria-label={`Поднять в очереди: ${name}`}
      >
        <ChevronUp className="ui-icon" aria-hidden="true" focusable="false" />
      </button>
      <button
        type="button"
        onClick={() => { playClick(); reorder.step(entry, 'down'); }}
        disabled={!down}
        style={{ opacity: down ? 1 : 0.2 }}
        title="Опустить в очереди"
        aria-label={`Опустить в очереди: ${name}`}
      >
        <ChevronDown className="ui-icon" aria-hidden="true" focusable="false" />
      </button>
    </div>
  );
}

/** The drop area after the last row of a group: shown only while a row of that group is dragged, draws the insertion line when hovered. */
export function QueueEndZone({ reorder, group = '' }: { reorder: QueueReorder; group?: string }) {
  if (reorder.dragGroup !== group) return null;
  return <div className={`queue-end-zone ${reorder.endActive === group ? 'active' : ''}`} aria-hidden="true" {...reorder.endProps(group)} />;
}
