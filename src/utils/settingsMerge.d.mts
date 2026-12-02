export function mergeIncomingSettings<T extends object>(
  prev: T,
  incoming: Partial<T> | null | undefined,
  pendingKeys: { has(key: string): boolean },
): T;
