"""Windows and diagnostics helpers of the local service: sleep guard, autostart, the sanitized diagnostic report and the
log handlers. Split out of sentinel_service.py without behavior change; sentinel_service re-exports every name."""

from __future__ import annotations

import ctypes
import logging
import logging.handlers
import os
import platform
import re
import sys
from datetime import datetime
from pathlib import Path

import psutil

from campaigns_fetcher import CAMPAIGNS_FETCHER
from app_ids import LEGACY_RUN_VALUE, RUN_VALUE, exe_path, run_value
from console_text import localize
from gui_headless import STATE_BRIDGE
from translate import _
from version import __version__ as APP_VERSION

PROJECT_DIR = Path(__file__).resolve().parent.parent
logger = logging.getLogger("SentinelService")


def set_sleep_guard(enable: bool):
    """
    Prevents Windows from entering sleep mode while farming is active.
    ES_CONTINUOUS: 0x80000000
    ES_SYSTEM_REQUIRED: 0x00000001
    Note: Does NOT set ES_DISPLAY_REQUIRED so user's monitor can turn off cleanly.
    """
    if sys.platform == "win32":
        try:
            ES_CONTINUOUS = 0x80000000
            ES_SYSTEM_REQUIRED = 0x00000001
            flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enable else ES_CONTINUOUS
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
        except Exception as e:
            logger.debug("SetThreadExecutionState failed: %s", e)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
AUTOSTART_VALUE = RUN_VALUE
LEGACY_AUTOSTART_VALUE = LEGACY_RUN_VALUE  # builds before the rename to Hell Harvest


def get_autostart_status() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            for name in (AUTOSTART_VALUE, LEGACY_AUTOSTART_VALUE):
                try:
                    val, _ = winreg.QueryValueEx(key, name)
                    return True, str(val)
                except FileNotFoundError:
                    continue
        return False, ""
    except FileNotFoundError:
        return False, ""
    except Exception:
        return False, ""


def _points_into(command: str, directory: Path) -> bool:
    """True when the command line of a Run value starts a program inside `directory`."""
    prefix = str(directory).casefold().replace("/", "\\").rstrip("\\") + "\\"
    return prefix in command.casefold().replace("/", "\\")


def _delete_value(winreg, root, subkey: str, name: str) -> None:
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError as e:
        logger.debug("Registry value %s: %s not present on delete: %s", subkey, name, e)


def apply_autostart(winreg, enabled: bool, command: str, project_dir: Path = PROJECT_DIR) -> None:
    """Writes or removes the Run values. Enabling writes the value this folder uses (the new name, or the legacy one
    while its old uninstaller is the only one that knows the names); under the new name it drops the legacy value when
    it points into project_dir (a value of another copy is left alone). Disabling drops this folder's value under
    either name."""
    root = winreg.HKEY_CURRENT_USER
    if enabled:
        name = run_value(project_dir)
        with winreg.OpenKey(root, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
            if name == LEGACY_AUTOSTART_VALUE:
                return
            try:
                legacy, _ = winreg.QueryValueEx(key, LEGACY_AUTOSTART_VALUE)
            except FileNotFoundError:
                return
        if _points_into(str(legacy), project_dir):
            _delete_value(winreg, root, RUN_KEY, LEGACY_AUTOSTART_VALUE)
            _delete_value(winreg, root, STARTUP_APPROVED_KEY, LEGACY_AUTOSTART_VALUE)
        return
    own = run_value(project_dir)
    for name in (AUTOSTART_VALUE, LEGACY_AUTOSTART_VALUE):
        if name != own:  # the other name counts only when it starts this folder: a value of another copy stays
            try:
                with winreg.OpenKey(root, RUN_KEY, 0, winreg.KEY_QUERY_VALUE) as key:
                    other, _ = winreg.QueryValueEx(key, name)
            except FileNotFoundError:
                continue
            if not _points_into(str(other), project_dir):
                continue
        _delete_value(winreg, root, RUN_KEY, name)
        _delete_value(winreg, root, STARTUP_APPROVED_KEY, name)


def set_autostart_status(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        apply_autostart(winreg, enabled, f'"{exe_path(PROJECT_DIR, publish_fallback=True).resolve()}" --minimized')
        return True
    except Exception:
        return False

_PROGRESS_COUNTER_RE = re.compile(r'^(.*?)\s*\((\d+)\s*/\s*(\d+)\)\s*$')


def report_log_tail(logs: list, limit: int = 120) -> list:
    """Journal entries for the report: level prefix shown once, counter runs folded, then the last `limit`."""
    entries = []
    for item in logs:
        level = str(item.get('level') or 'INFO')
        text = str(item.get('message', ''))
        stripped = re.sub(r'^\s*(\[' + re.escape(level) + r'\]\s*)+', '', text, flags=re.IGNORECASE)
        entries.append({'time': item.get('time', ''), 'level': level, 'message': stripped or text})
    folded = []
    for entry in entries:
        match = _PROGRESS_COUNTER_RE.match(entry['message'])
        if folded and match:
            prev = _PROGRESS_COUNTER_RE.match(folded[-1]['message'])
            if prev and prev.group(1) == match.group(1) and folded[-1]['level'] == entry['level']:
                folded[-1] = entry
                continue
        folded.append(entry)
    return folded[-limit:]


def generate_sanitized_diagnostic_report(settings: dict, hardware_state: dict) -> str:
    os_info = f"{platform.system()} {platform.release()} (Build {platform.version()})"
    py_info = f"Python {platform.python_version()} ({platform.architecture()[0]})"
    try:
        ram = psutil.virtual_memory()
        ram_info = f"Total: {round(ram.total / (1024**3), 1)} GB, Available: {round(ram.available / (1024**3), 1)} GB"
    except Exception:
        ram_info = "N/A"

    active_drop = STATE_BRIDGE.active_drop or {}
    streamer = STATE_BRIDGE.watching_channel or "None"
    user_id_raw = STATE_BRIDGE.user_id or "Not logged in"
    masked_user = f"{user_id_raw[:3]}***" if len(user_id_raw) > 3 else user_id_raw

    log_lines = []
    for log_item in report_log_tail(STATE_BRIDGE.recent_logs):
        msg = f"[{log_item.get('time', '')}] [{log_item.get('level', 'INFO')}] {log_item.get('message', '')}"
        sanitized_msg = re.sub(r'oauth:[a-zA-Z0-9]+', 'oauth:[REDACTED]', msg, flags=re.IGNORECASE)
        sanitized_msg = re.sub(r'(auth_token|client_secret|token|password)=["\']?[a-zA-Z0-9_\-]+["\']?', r'\1=[REDACTED]', sanitized_msg, flags=re.IGNORECASE)
        sanitized_msg = re.sub(r'cookies\.jar', 'cookies.jar [PRESENT]', sanitized_msg)
        log_lines.append(sanitized_msg)

    report_lines = [
        "==================================================",
        f"TWITCH DROPS SENTINEL v{APP_VERSION} — DIAGNOSTIC REPORT",
        "==================================================",
        f"Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"OS: {os_info}",
        f"Runtime: {py_info}",
        f"RAM: {ram_info}",
        f"CPU Load: {hardware_state.get('cpu_percent', 0)}%",
        f"Battery Status: {'On Battery' if hardware_state.get('on_battery') else 'AC Connected'}",
        f"Gaming Guard: {'Active (Playing: ' + str(hardware_state.get('detected_game')) + ')' if hardware_state.get('is_gaming') else 'Idle'}",
        "",
        "--- TWITCH & FARMING STATUS ---",
        f"Session User: {masked_user}",
        f"Streamer Watching: {streamer}",
        f"Active Drop Game: {active_drop.get('game', 'None')}",
        f"Active Drop Name: {active_drop.get('name', 'None')}",
        f"Progress: {active_drop.get('current_minutes', 0)} / {active_drop.get('required_minutes', 0)} min ({active_drop.get('progress_percent', 0)}%)" if active_drop else "Progress: no active drop",
        f"Priority Games: {', '.join(settings.get('priority_games', [])) or 'None'}",
        f"Installed Games Detected: {len([g for g in CAMPAIGNS_FETCHER.get_catalog() if g.get('is_installed')])}",
        f"Game Directories: {len(settings.get('game_directories', []))} configured",
        "",
        "--- RECENT LOGS (SANITIZED) ---",
        "\n".join(log_lines) if log_lines else "[No logs recorded yet]",
        "==================================================",
        "END OF DIAGNOSTIC REPORT"
    ]
    return "\n".join(report_lines)


# One file grows without limit (70 MB seen: Notepad cannot open it). The current file plus 5 backups
# (sentinel_service.log.1 ... .5), 10 MB each, 60 MB at most, is plenty for support. Only this process writes them.
LOG_FILE_MAX_BYTES = 10 * 1024 * 1024
LOG_FILE_BACKUPS = 5


def make_file_log_handler(path, max_bytes: int = LOG_FILE_MAX_BYTES, backups: int = LOG_FILE_BACKUPS) -> logging.Handler:
    return logging.handlers.RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")


def is_hosted(env=None) -> bool:
    """True when the desktop app started this service (it sets SENTINEL_HOSTED=1) and captures stdout into sentinel_stdout.log."""
    return (os.environ if env is None else env).get("SENTINEL_HOSTED") == "1"


def build_log_handlers(log_path, hosted: bool) -> list[logging.Handler]:
    """sentinel_service.log always; the console too when started by hand (the host already writes stdout, a console handler would double every record)."""
    handlers: list[logging.Handler] = [] if hosted else [logging.StreamHandler(sys.stdout)]
    handlers.append(make_file_log_handler(log_path))
    return handlers


class LiveLogCaptureHandler(logging.Handler):
    def emit(self, record):
        try:
            msg = record.getMessage()
            if msg and not msg.startswith("GET /api/state"):
                lvl = record.levelname
                if "[WATCH]" in msg or "[WATCHING]" in msg or "Watching:" in msg or "Просмотр канала:" in msg or "Подключен к трансляции" in msg:
                    lvl = "WATCH"
                elif "[CLAIM]" in msg or "Claimed drop" in msg or "Drop получено" in msg or "Забран трофей" in msg:
                    lvl = "CLAIM"
                elif "[PROGRESS]" in msg or "Прогресс" in msg:
                    lvl = "PROGRESS"
                elif "[LOGIN]" in msg or "OAuth" in msg or "код" in msg.lower():
                    lvl = "AUTH"
                elif "[STATUS]" in msg:
                    lvl = "STATUS"
                STATE_BRIDGE.add_log(lvl, localize(msg, russian=_.current == "Русский"))  # the file keeps the original
        except Exception:
            pass
