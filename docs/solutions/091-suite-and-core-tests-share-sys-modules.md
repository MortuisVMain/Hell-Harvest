# Suite Gates and Core Tests Shared One sys.modules: 13 Failures Only in the Combined Run

## Symptom
`SENTINEL_NO_BROWSER=1 python -m pytest test_sentinel_suite.py core -q -p no:cacheprovider` failed in 13 tests that
all pass when run on their own (`python -m pytest core/steam_idle -q` is green):

- `test_steam_idle_package_unit_tests` (and in a worktree also `test_other_copies_cleanup_unit_tests_and_service_wiring`,
  `test_reward_campaigns_unit_tests`): `ImportError: 'test_achievement_index' module incorrectly imported from
  '<checkout>\core\steam_idle'. Expected '<Temp>\sentinel_suite_*\core\steam_idle'`.
- `core/steam_idle/test_achievements.py`, `test_batch.py`, `test_local_inventory.py`, `test_stats.py` (10 tests): a
  `mock.patch("steam_idle.x.NAME")` had no effect (`InventoryError not raised`, `unlock timeout must be at least 50
  seconds`), or an `except CommunityError` did not catch a `CommunityError`.
- In a worktree also: `resolve_fgc_root()` / `inventory.__file__` pointed at the checkout, not the sandbox.
- `test_giveaways_hub_integration`: `Inventory must contain claimed items` (a separate cause, see below).

## Root cause
One pytest process runs two worlds. pytest collects every file before it runs any test, so `core/**/test_*.py`, and
`steam_idle.*`, `inventory`, `giveaways_controller` they import, are already in `sys.modules` from the checkout's
`core` (prepend import mode puts `<checkout>\core` first on `sys.path`). The suite gates then:

1. run `unittest.discover` on the sandbox copy of `core`; the loader finds a module of the same name already imported
   from another folder and raises the ImportError above, or plain imports silently get the checkout copy;
2. purge `steam_idle*` (and other names) from `sys.modules` when they finish. The core tests that run afterwards still
   hold the module objects they were collected with, but `mock.patch("steam_idle.local_inventory.MAX_ITEMS")` and
   `from steam_idle.community import CommunityError` inside a test import a *fresh* copy, so the patch lands on a
   module the code under test never reads, and the exception class is a different object.

## Fix
`test_sentinel_suite.py` wraps every gate (pytest autouse fixture) in `sandbox_imports_first()`: it hides modules
loaded from the checkout's `core`, puts the sandbox `core` first on `sys.path`, brings back the sandbox modules of
earlier gates, and afterwards swaps everything back. Gates see only the sandbox (as in a plain `python
test_sentinel_suite.py` run, which is unchanged); the core tests keep their collected modules.

`test_giveaways_hub_integration` read the user's own giveaways database through the sandbox copy of
`giveaways_engine/data`, so it failed in a worktree or fresh clone (no claims). It now points `FGC_PATH` at its own
fixture with one claimed Epic game, asserts exactly that item, and stubs `notify_new_claims` so no toast is sent.

## Lesson
When `test_a.py` and a test tree that imports the same module names run in one process, never purge `sys.modules`
by name to "clean up": snapshot and restore. A test that passes alone and fails in the combined run is an import-state
problem first: compare `module.__file__` of the patched module and of the code under test.
