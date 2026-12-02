# 007 - Rename the internal ids kept from Twitch Drops Sentinel

Status: accepted. Date: 2026-12-02.

## Context

v4.0.0 renamed the product to Hell Harvest but kept every id that Windows or user data is keyed by, so upgrades could not break. Users still see the old name where Windows shows these ids: `TwitchDropsSentinel.exe` in Task Manager and in firewall or antivirus prompts, the `TwitchDropsSentinel` autostart value, the `FreeGamesClaimerStudio-*` task in Task Scheduler. Each id has its own upgrade path: the setup exe (Inno Setup, AppId), the in-app patch updater (a 4.4.x `core/updater.py` that only knows `TwitchDropsSentinel.update` and restarts `TwitchDropsSentinel.exe`), and the portable ZIP launcher. Copies of different versions can run side by side, so the single-instance check must work across the rename.

## Decision

Rename what the user sees and keep what stores their data.

| Id | Old | New | Why |
|---|---|---|---|
| Exe / AssemblyName | `TwitchDropsSentinel.exe` | `HellHarvest.exe` | shown in Task Manager, prompts, shortcuts |
| csproj / Inno script | `desktop/TwitchDropsSentinel.csproj`, `installer/TwitchDropsSentinel.iss` | `desktop/HellHarvest.csproj`, `installer/HellHarvest.iss` | file names only; `RootNamespace` stays `TwitchDropsSentinel` so resource names and the C# namespace do not move |
| Single-instance mutex | `Global\TwitchDropsSentinel_v3_Mutex` | `Global\HellHarvest_Mutex` | a new build holds **both**, so old builds still see it; setup's `AppMutex` lists both |
| HKCU Run value | `TwitchDropsSentinel` | `HellHarvest` | Task Manager's Startup tab and other tools show it; its `StartupApproved\Run` state (enabled or disabled by the user) moves with it |
| Giveaways task | `FreeGamesClaimerStudio-<hash>` (3.7.0: `FreeGamesClaimerStudio`) | `HellHarvestGiveaways-<hash>` | shown in Task Scheduler; same hash of the install folder |

Kept, deliberately:

- **Inno `AppId` `{18419608-...}`**: a new AppId makes setup treat the build as another app: a second uninstall entry, a second Start-menu item, the old uninstaller left behind. The id is invisible to the user.
- **`app.sentinel` origin**: WebView2 keys localStorage, cookies and IndexedDB by origin; a new host would sign the user out of Twitch and the giveaway stores and reset UI state. The local API's origin check (`core/local_access.py`) and token script follow the same origin.
- **`%LOCALAPPDATA%\TwitchDropsSentinel\WebView2Data` and `\WebView2Login`**: moving a WebView2 profile is a directory move that fails while any `msedgewebview2.exe` of it lives, and a failed or half move loses the same sign-ins. Invisible to the user.
- **AUMID `Mortuis_V_Studio.TwitchDropsSentinel.Luna.v3_1`**: a taskbar pin stores the AUMID of the window it was pinned from; a new AUMID would show the running window as a second taskbar button next to every existing pin. Setup's shortcuts now carry this same AUMID, so a pin made from them groups with the window too. Invisible to the user.
- **`WM_SENTINEL_SHOW_V3_0` / `WM_SENTINEL_HEALTH_V4_2` window messages**: an old copy wakes a new one (and the reverse) through them.
- Logger names, User-Agent strings and the `TwitchDropsSentinel` C# namespace: not user-facing, and other sessions edit those files.

## Migration

Every step is idempotent and only touches entries that point into the app's own folder; entries of another copy are left to `startup_copies`.

**Which names a folder uses.** An uninstaller only removes the names its own setup knew, and a patch zip cannot replace `unins000.exe`/`unins000.dat`. So the exe, Run value and task are renamed only where the uninstaller knows the new names: the new setup writes `uninstall-ids.txt` next to its uninstaller (and removes it on uninstall). A folder with `unins*.exe` but no marker (a setup install updated only by patch zips) keeps `TwitchDropsSentinel.exe`, the `TwitchDropsSentinel` Run value and `FreeGamesClaimerStudio-<hash>` until a new setup runs; an unreadable folder counts as such. Folders without an uninstaller (portable ZIP, dev checkout) and folders with the marker use the new names. The mutexes are runtime-only and change everywhere. One rule in `desktop/AppIds.cs` (`AppIds.KeepsLegacyIds`) and `core/app_ids.py` (`keeps_legacy_ids`).

- **Setup exe (upgrade over 4.4.x)**: `AppMutex` stops for an old or new running copy. `[InstallDelete]` removes `TwitchDropsSentinel.exe`, `.exe.old` and `.update`; `[Icons]` rewrites the Start-menu and desktop shortcuts to `HellHarvest.exe`. At `ssPostInstall` setup moves the Run value (command re-pointed to `HellHarvest.exe`, arguments kept) and its StartupApproved state. The scheduled task needs nothing at install time: it runs `conhost.exe node runner.js`, not the exe.
- **Patch zip (in-app updater of 4.4.x)**: the zip keeps carrying the exe as `TwitchDropsSentinel.update`, the only name old updaters swap in. The old shell restarts `TwitchDropsSentinel.exe`, which is now the new build. In a setup install with the old uninstaller it simply keeps running under the old names (see above). Elsewhere it sees it runs under the old name, copies itself to `HellHarvest.exe`, starts that with the same arguments (the `--restarted` handoff included) and exits before taking the mutex. `HellHarvest.exe` then, after holding both mutexes, moves the Run value, re-points `.lnk` files that target the old exe in this folder (Start menu, desktop, taskbar pins, Startup folder) and deletes `TwitchDropsSentinel.exe` and `.exe.old` once the old process is gone. If the copy fails, the build keeps running under the old name and tries again at the next start.
- **First start of `HellHarvest.exe`** (after either path): re-points a `HellHarvest` Run value that still starts the old exe, re-points `.lnk` files to the old exe (taskbar pins and Startup links that setup does not own), deletes the old exe, then writes `data\legacy-ids-migrated.txt` so later starts skip the shortcut scan. If the `HellHarvest` value already starts another copy, this folder keeps its autostart under the old name, re-pointed to the new exe (setup does the same), so it never loses autostart.
- **New updater**: swaps `HellHarvest.update` or the legacy `TwitchDropsSentinel.update` into the folder's exe (`HellHarvest.exe`, or `TwitchDropsSentinel.exe` in a folder that keeps the old names), so releases can keep the legacy entry for as long as 4.4.x clients exist.
- **Rollback across the rename** is not offered where the folder already runs `HellHarvest.exe`: the rollback copy of that update holds `TwitchDropsSentinel.exe`, and putting it back would leave the Run value, shortcuts and task under names the old build does not know. Going back means running the older setup. Folders that kept the old names roll back as before.
- **Giveaways task**: at service start the task of this install under either old name is re-registered under the new name (`-InputObject`, so triggers, enabled state and settings are kept) and the old one removed.
- **Portable ZIP**: the launcher starts `HellHarvest.exe` (falls back to the old name) and applies either `.update` name; the shell migration above covers a ZIP copy updated in place. Setup's ZIP import accepts either exe name.
- **A running old copy**: the new build holds the old mutex too, so an old copy started later wakes the new one; a new copy started while an old one runs finds the old mutex taken and goes through the start-conflict dialog, which now looks for both exe names.
- **Uninstall**: removes the Run value under either name (and its StartupApproved entry), tasks under all three name forms that point into the folder, and both exe names with their `.old` / `.update` leftovers.
- **Installer check build**: `/DTEST_BUILD` gets an AppId of its own, so `tools/check_installer.ps1` can install, upgrade and uninstall in scratch folders on a machine where the app is installed without touching that install's uninstall entry.

## Alternatives considered

- **Rename everything, including AppId, origin and WebView2 folder**: complete, but costs every user their sign-ins and leaves a duplicate uninstall entry. Rejected.
- **Keep the exe name, rename only registry and task names**: least risk, but the most visible old name stays. Rejected.
- **Ship the exe twice in the patch zip (old and new name)**: no self-copy step, but the zip grows by a full self-contained exe (~70 MB) for every release while 4.4.x clients exist. Rejected for the self-copy.
- **A `TwitchDropsSentinel.exe` stub that forwards to the new exe**: keeps hand-made shortcuts working forever, but leaves the old name on disk and in Task Manager. Rejected; shortcuts are re-pointed instead.

## Consequences

- Setup installs that are updated only in the app (patch zips) keep `TwitchDropsSentinel.exe`, the `TwitchDropsSentinel` autostart value and the `FreeGamesClaimerStudio-<hash>` task until the user runs a setup of this or a later version; only the mutex changes for them.
- Hand-made shortcuts outside the four scanned folders stop working once the old exe is deleted.
- New builds must keep holding `Global\TwitchDropsSentinel_v3_Mutex` and keep the legacy `.update` swap while any 4.4.x install may exist.
- The first start after a patch update briefly starts two processes (the old-name exe hands over and exits).
- `RootNamespace` must stay explicit in the csproj: it no longer equals the project name.
