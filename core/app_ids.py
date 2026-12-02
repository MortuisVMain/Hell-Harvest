"""Names Windows keys the app by (exe, Run value, giveaways task) and which generation a folder uses.

A folder keeps the legacy names while it holds an old Inno uninstaller (unins*.exe) without the marker the new setup writes:
that uninstaller only knows the legacy names, so the new ones would be left behind on uninstall. Portable and dev folders
(no uninstaller) and folders set up by the new setup (marker present) use the new names. See docs/adr/007."""

from __future__ import annotations

from pathlib import Path

EXE_NAME = "HellHarvest.exe"
LEGACY_EXE_NAME = "TwitchDropsSentinel.exe"
RUN_VALUE = "HellHarvest"
LEGACY_RUN_VALUE = "TwitchDropsSentinel"
TASK_PREFIX = "HellHarvestGiveaways"
LEGACY_TASK_PREFIX = "FreeGamesClaimerStudio"
UNINSTALL_IDS_MARKER = "uninstall-ids.txt"


def keeps_legacy_ids(project_dir: Path) -> bool:
    project_dir = Path(project_dir)
    return any(project_dir.glob("unins*.exe")) and not (project_dir / UNINSTALL_IDS_MARKER).exists()


def run_value(project_dir: Path) -> str:
    return LEGACY_RUN_VALUE if keeps_legacy_ids(project_dir) else RUN_VALUE


def task_prefix(project_dir: Path) -> str:
    return LEGACY_TASK_PREFIX if keeps_legacy_ids(project_dir) else TASK_PREFIX


def exe_path(project_dir: Path, publish_fallback: bool = False) -> Path:
    """The exe of this folder: the new name, else the legacy one, else (dev) the published build, else the new name."""
    project_dir = Path(project_dir)
    candidates = [project_dir / EXE_NAME, project_dir / LEGACY_EXE_NAME]
    if publish_fallback:
        candidates.append(project_dir / "desktop" / "publish" / EXE_NAME)
    return next((c for c in candidates if c.exists()), candidates[0])
