import { useEffect, useRef, useState, type DragEvent, type HTMLAttributes, type KeyboardEvent } from 'react';
import { afterIndex, beforeIndex, groupRows, moveQueueEntry, stepIndex } from '../utils/queueOrder.mjs';

export interface QueueReorder {
  list: readonly string[]; // the full queue (priority_games)
  visible: readonly string[]; // entries of the rows on screen, in the order shown
  dragging: string | null;
  /** the group of the dragged row, null when nothing is dragged */
  dragGroup: string | null;
  /** the group whose end zone is hovered */
  endActive: string | null;
  /** move entry to the full-list index; no-op when it would not change anything */
  moveTo: (entry: string, toIndex: number | null) => void;
  step: (entry: string, direction: 'up' | 'down') => void;
  canStep: (entry: string, direction: 'up' | 'down') => boolean;
  /** drag, drop and Alt+Arrow handlers for a row; empty for a row that is not in the visible queue */
  rowProps: (entry: string) => HTMLAttributes<HTMLElement> & { 'data-queue-entry'?: string };
  /** extra class names of a row: the dragged one and the one the insertion line is drawn above */
  rowClass: (entry: string) => string;
  /** the drop area after the last row of a group */
  endProps: (group?: string) => HTMLAttributes<HTMLElement>;
}

/**
 * Reorder of the farm queue through the visible rows: HTML5 drag and drop (drops before the row hovered, or after the last one) and Alt+ArrowUp/Down.
 * groupOf splits the visible rows into groups shown one after another; a row only moves among the rows of its own group (no groupOf: one group).
 */
export function useQueueReorder(
  list: readonly string[],
  visible: readonly string[],
  onMove: (entry: string, toIndex: number) => void,
  groupOf?: (entry: string) => string
): QueueReorder {
  const [dragging, setDragging] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [endActive, setEndActive] = useState<string | null>(null);
  const refocus = useRef<HTMLElement | null>(null);

  // a keyboard move re-orders the DOM: give the focus back to the control that had it
  useEffect(() => {
    const el = refocus.current;
    refocus.current = null;
    if (el && el.isConnected && document.activeElement !== el) el.focus();
  });

  const moveTo = (entry: string, toIndex: number | null) => {
    if (toIndex === null) return;
    if (moveQueueEntry(list, entry, toIndex).every((e, i) => e === list[i])) return;
    onMove(entry, toIndex);
  };
  const own = (entry: string) => groupRows(visible, groupOf, entry);
  const step = (entry: string, direction: 'up' | 'down') => moveTo(entry, stepIndex(list, entry, own(entry), direction));
  const canStep = (entry: string, direction: 'up' | 'down') => stepIndex(list, entry, own(entry), direction) !== null;
  const reset = () => { setDragging(null); setOver(null); setEndActive(null); };
  const groupName = (entry: string) => (groupOf ? groupOf(entry) : '');
  const sameGroup = (a: string, b: string) => groupName(a) === groupName(b);

  const rowProps: QueueReorder['rowProps'] = (entry) => {
    if (!visible.includes(entry)) return {};
    return {
      draggable: true,
      'data-queue-entry': entry,
      'aria-keyshortcuts': 'Alt+ArrowUp Alt+ArrowDown',
      onDragStart: (e: DragEvent<HTMLElement>) => {
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', entry);
        setDragging(entry);
      },
      onDragEnd: reset,
      onDragOver: (e: DragEvent<HTMLElement>) => {
        if (dragging === null) return; // not our drag (a file, a link)
        // another group is refused: no drop, no insertion line
        if (!sameGroup(dragging, entry)) {
          if (over !== null) setOver(null);
          if (endActive !== null) setEndActive(null);
          return;
        }
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        const target = dragging === entry ? null : entry;
        if (over !== target) setOver(target);
        if (endActive !== null) setEndActive(null);
      },
      onDrop: (e: DragEvent<HTMLElement>) => {
        if (dragging === null || !sameGroup(dragging, entry)) return;
        e.preventDefault();
        const from = dragging;
        reset();
        moveTo(from, beforeIndex(list, from, entry));
      },
      onKeyDown: (e: KeyboardEvent<HTMLElement>) => {
        // the popover is a portal: its keys bubble through React to the row, but they are not the row's
        if (!e.currentTarget.contains(e.target as Node)) return;
        if (!e.altKey || e.ctrlKey || e.metaKey || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
        if ((e.target as HTMLElement).closest('input, textarea, select')) return;
        e.preventDefault();
        e.stopPropagation();
        refocus.current = e.target as HTMLElement;
        step(entry, e.key === 'ArrowUp' ? 'up' : 'down');
      },
    };
  };

  const endProps = (group = ''): HTMLAttributes<HTMLElement> => ({
    onDragOver: (e) => {
      if (dragging === null || groupName(dragging) !== group) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
      if (endActive !== group) setEndActive(group);
      if (over !== null) setOver(null);
    },
    onDragLeave: () => setEndActive(null),
    onDrop: (e) => {
      if (dragging === null || groupName(dragging) !== group) return;
      e.preventDefault();
      const from = dragging;
      const last = own(from)[own(from).length - 1];
      reset();
      if (last !== undefined) moveTo(from, afterIndex(list, from, last));
    },
  });

  return {
    list, visible, dragging, dragGroup: dragging === null ? null : groupName(dragging), endActive, moveTo, step, canStep, rowProps, endProps,
    rowClass: (entry) => (dragging === entry ? 'queue-dragging' : over === entry ? 'queue-drop-before' : ''),
  };
}
