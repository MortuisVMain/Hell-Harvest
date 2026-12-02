# 092: TV login catalog is built from finds, not the dashboard; failed refreshes retry 1/2/5 min

## Symptom
A friend's install of 4.4.x "does not work": the shelf catalog was empty or held one or two games. Since 4.4.0 the
catalog is built from Twitch's own data (`ViewerDropsDashboard` + `CampaignDetails`) instead of a third-party API.

## Root causes
1. **Before the first Twitch sign-in** there is no data at all, and nothing on the shelf said so or offered the sign-in.
2. **TV (device-code) login**: Twitch returns an empty `dropCampaigns` list for the TV client. The catalog published
   only dashboard ids plus the channel finds of *that* fetch. Three leaks made it near-empty:
   - channel discovery (`_maybe_discover_via_channels`) runs at most every 30 min and returns `{}` when not due, so the
     next inventory fetch published nothing new and the finds were never kept;
   - channel discovery skips ids already in `inventory_data`, i.e. the **started** campaigns, which the TV client does
     see (`dropCampaignsInProgress`) but were never dashboard ids, so the game being farmed was missing;
   - priority-game discovery ran *after* the publish, so its finds never reached the catalog.
   The 15-min `CatalogRefresher` then asked the (empty) dashboard and published nothing.
3. **A failed refresh** set `last_activity = now`, so a transient GQL error cost a full 15 min.

## Fix
- `CatalogRefresher.extra`: campaigns beyond the dashboard (TV: started + channel finds + priority finds, chosen by
  `Twitch._catalog_extra`; android: none). Merged across fetches, pruned when `endAt` passes, a dashboard copy wins.
  `CatalogRefresher.publish()` is the single publish path (inventory fetch and refresh both use it).
- `fetch_inventory` runs priority discovery before publishing.
- Retry ladder `RETRY_DELAYS = (60, 120, 300)` via `retry_at`/`failures`; after the third failed retry it falls back to
  `REFRESH_INTERVAL` and the ladder starts again. A success or an inventory fetch resets it.
- Shelf banner (`src/utils/catalogHint.ts`): not signed in + empty catalog -> "sign in to Twitch" with the window
  sign-in; TV login -> recommend the Twitch window (Android) sign-in. Hidden while a device code is pending (the
  dashboard already shows it).

## Decisions
- **No bundled seed snapshot.** Drop campaigns last days to a few weeks; a snapshot shipped in the installer is stale
  by the time it is installed, would show games that cannot be farmed, and the shelf drives queue choices. After the
  first sign-in the catalog is cached on disk (`active_campaigns_cache.json`), so only a brand-new install is ever empty. An
  honest hint with the sign-in action is clearer.
- **Refresh while the engine is "stopped".** There is no stopped-but-signed-in state: `run_twitch_engine` keeps the
  Twitch client alive for the whole service life; a pause (user, game, battery, schedule) only makes `_watch_loop`
  sleep (`sentinel_paused`). `_catalog_refresh_loop` is its own task and ignores the pause, so the catalog keeps
  refreshing while farming is paused (guarded by `CatalogWhileEnginePaused` in `core/test_twitch_catalog.py`). The only
  gap is the 5 s crash-restart window and the time before the first sign-in, when there is no token to ask Twitch with.
