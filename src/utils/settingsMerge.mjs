// Merge a settings snapshot pushed by the service into the page state without
// clobbering optimistic values whose POST is still in flight (pendingKeys).
export function mergeIncomingSettings(prev, incoming, pendingKeys) {
  const merged = { ...prev, ...(incoming || {}) };
  for (const key of Object.keys(incoming || {})) {
    if (!pendingKeys.has(key)) continue;
    if (key in prev) merged[key] = prev[key];
    else delete merged[key];
  }
  merged.ignored_channels = pendingKeys.has('ignored_channels')
    ? (prev.ignored_channels || [])
    : (Array.isArray(incoming?.ignored_channels) ? incoming.ignored_channels : (prev.ignored_channels || []));
  return merged;
}
