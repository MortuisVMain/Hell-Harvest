export function moveQueueEntry(list: readonly string[], entry: string, toIndex: number): string[];
export function beforeIndex(list: readonly string[], entry: string, target: string): number | null;
export function afterIndex(list: readonly string[], entry: string, target: string): number | null;
export function stepIndex(list: readonly string[], entry: string, visible: readonly string[], direction: 'up' | 'down'): number | null;
export function groupRows(visible: readonly string[], groupOf: ((entry: string) => string) | undefined, entry: string): string[];
