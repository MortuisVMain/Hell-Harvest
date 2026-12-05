"""
Hell Harvest — local service for the desktop app
Mortuis_V / Mortuis_V_Studio

Core Microservice & Asynchronous Engine:
- Runs headless Smartbox GQL / WebSocket Twitch Drops client
- Real-time Hardware Guard (monitors 138 installed games and battery status)
- Luna Auto-Shutdown Engine (executes power actions when farming completes)
- Local HTTP REST & WebSocket API on 127.0.0.1:28492
"""

from __future__ import annotations

import asyncio
import json
import logging
import logging.handlers
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import suppress

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from types import SimpleNamespace

import aiohttp
import copy
from aiohttp import web
import psutil

# Add core dir to sys.path
CORE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = CORE_DIR.parent
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))


import truststore
truststore.inject_into_ssl()

from gui_headless import STATE_BRIDGE, send_windows_toast
from translate import _
from twitch import Twitch
from android_login import TokenCheckFailed, TokenRejected, CookieSaveFailed, auth_client_name, sign_in_with_token
from settings import Settings, default_settings as devilxd_default_settings
from constants import COOKIES_PATH, LOG_PATH, SETTINGS_PATH, State, PriorityMode, DEFAULT_SERVICE_PORT, TEST_MODE, STEAM_IDLE_LIVE
from utils import json_load, json_save, smart_game_match, list_entry_matches, known_game_titles, clean_title, campaign_farmability, campaign_remaining_watch_minutes
from campaigns_fetcher import CAMPAIGNS_FETCHER
from giveaways_controller import ENGINE_INCOMPLETE_MARK, GiveawaysOrchestrator, BROWSER_CHOICES, parse_browser, resolve_fgc_root
from giveaways_controller import _refusal_text as giveaways_refusal_text
from steam_idle.controller import (SHUTDOWN_BUDGET_SECONDS as STEAM_IDLE_SHUTDOWN_BUDGET,
                                   create_controller as create_steam_idle_controller, steam_idle_backend_kind)
from steam_idle.protection import USER_DENYLIST_KEY as STEAM_IDLE_DENYLIST_KEY
from steam_idle.routes import SteamIdleRoutes
from atomic_json import atomic_write_json
from auto_shutdown import next_countdown, priority_drops_done, run_power_action
from settings_transaction import apply_change, save_transaction
from tab_visibility import apply_disabled_tabs, tab_enabled
import reward_campaigns
import reward_watch
from engine_flags import apply_engine_flags
from local_access import TOKEN_HEADER, host_allowed, origin_allowed, take_api_token, token_allowed
from profile_backup import BackupError, apply_pending_restore, profile_entries, stage_restore, write_backup
from updater import is_trusted_release_url
from giveaways_readiness import check_readiness as check_giveaways_readiness
from game_scanner import GameScanner, NON_GAME_NAMES, is_network_path
from updater import UPDATE_CHANNELS, UPDATER
import farm_schedule
from signin_watch import SignInWatch, lost_text
from version import __version__ as APP_VERSION
from dimmer_controller import DimmerController
from notifications import NOTIFIER, set_enabled as set_native_toasts
import health
import health_history
import health_watch
from webhooks import WEBHOOKS, WebhookError
from cover_keeper import COVER_KEEPER, cover_targets, covers_by_name, shelf_names
import copy_import
import startup_copies
from startup_copies_routes import StartupCopiesRoutes
from updater import RELEASES_PAGE_URL
from giveaways_controller import TASK_NAME as GIVEAWAYS_TASK_NAME

from service_system import (LOG_FILE_BACKUPS, LOG_FILE_MAX_BYTES, LiveLogCaptureHandler, generate_sanitized_diagnostic_report,
                            get_autostart_status, make_file_log_handler, build_log_handlers, is_hosted, report_log_tail, set_autostart_status, set_sleep_guard)

log_capture = LiveLogCaptureHandler()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[*build_log_handlers(CORE_DIR / "sentinel_service.log", is_hosted()), log_capture],
)
logger = logging.getLogger("SentinelService")

CONFIG_FILE = PROJECT_DIR / "config.json"
TROPHIES_FILE = PROJECT_DIR / "Trophies.md"
BACKUP_DIR = PROJECT_DIR / "data" / "backups"
RESTORE_PENDING_DIR = PROJECT_DIR / "data" / "restore_pending"


def pick_zip_file() -> str:
    """Windows file dialog for a backup .zip; '' when cancelled."""
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.OpenFileDialog; "
        "$f.Title = 'Выберите бэкап профиля Hell Harvest'; "
        "$f.Filter = 'Бэкап Hell Harvest (*.zip)|*.zip'; "
        "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.FileName }"
    )
    res = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps_script], capture_output=True, text=True, timeout=300)
    return res.stdout.strip()


def apply_import_at_start() -> None:
    """An import of an old copy's data, staged before the restart, is applied before settings, cookies or the engine load."""
    try:
        copied = copy_import.apply_pending_import(PROJECT_DIR)
        if copied:
            logger.info("Data of another copy imported at start: %d files", len(copied))
    except Exception as e:
        logger.error("Applying the staged import failed; this copy keeps its own data: %s", e, exc_info=True)


def apply_restore_at_start() -> None:
    """A restore staged before the restart is applied before settings, cookies or the engine load."""
    try:
        restored = apply_pending_restore(PROJECT_DIR, profile_entries(PROJECT_DIR, SETTINGS_PATH, COOKIES_PATH), RESTORE_PENDING_DIR)
        if restored:
            logger.info("Profile restored from backup at start: %s", ", ".join(restored))
    except Exception as e:
        logger.error("Applying the staged profile restore failed; the current profile stays: %s", e, exc_info=True)

from service_games import DEFAULT_GAMES_PROCESSES, SLUG_TO_GAME_NAME, SYSTEM_NON_GAME_EXES, normalize_game_name, normalize_priority_entry

def apply_reward_auto_queue(service: Any) -> Optional[list[str]]:
    """Appends the new farmable reward campaigns to the end of priority_games (when the switch is on) and saves; returns the
    campaign ids appended, None when there was nothing to add. A campaign appended once is never appended again."""
    new_priority, added = reward_campaigns.auto_queue_plan(STATE_BRIDGE, service.settings)
    if not added:
        return None
    apply_change(service.settings, lambda current: current.update({"priority_games": new_priority}), service.save_settings)
    reward_watch.REWARD_WATCH.ledger.mark_queued(added)
    logger.info("Reward auto-queue: %d campaign(s) added to the end of the queue: %s", len(added), ", ".join(added))
    STATE_BRIDGE.add_log("INFO", f"[НАГРАДА] В очередь добавлено кампаний наград: {len(added)}")
    return added



SUPERVISOR_DEFAULTS = {
    "auto_shutdown_on_complete": False,
    "auto_shutdown_mode": "shutdown",
    "pause_on_gaming": True,
    "pause_on_battery": True,
    "native_toasts": True,
    "health_watch_enabled": health_watch.DEFAULT_ENABLED,  # background check of sign-ins, Steam, giveaways and errors
    "health_watch_hours": health_watch.DEFAULT_HOURS,  # how often: 1, 4, 12 or 24
    "auto_repair_enabled": True,  # the service runs the safe fixes marked auto (restart-free: DNS flush, old logs, broken engine) by itself
    "update_channel": "stable",
    "farm_schedule": dict(farm_schedule.DEFAULT_SCHEDULE),
    "ui_sound_enabled": True,
    "claim_channel_points": True,
    "auto_claim_drops": True,
    "giveaways_enabled": True,
    "reward_campaigns_enabled": False,  # show Twitch reward campaigns on the dashboard and farm their watch time (subs are never bought)
    "reward_daily_slot": True,  # a queued reward campaign takes the daily slot before drops until today's goal is reached
    "farm_badge_campaigns": False,  # farm badge/emote drop campaigns of every game; queued games farm them anyway
    "reward_auto_queue": False,  # append new farmable reward campaigns (watch goal + category) to the end of the queue
    "hidden_reward_campaigns": [],  # reward campaign ids the user hid: kept in the state with hidden=true, never farmed
    "reward_campaign_categories": {},  # reward campaign id -> category name chosen by the user (empty name removes it)
    "disabled_tabs": [],  # optional tabs the user turned off: shelf, steamidle, dimmer (giveaways follows giveaways_enabled)
    "giveaways_selected_stores": ["epic", "gog", "steam", "fab", "unity"],
    "giveaways_headless": True,
    "giveaways_browser": "auto",
    "installer_hint_dismissed": False,  # the "use the installer" hint in Settings was closed
    "steam_idle_risk_ack": False,
    "steam_idle_achievements_ack": False,
    "steam_idle_hours_until_drops": 3.0,  # hours of playtime before a restricted account gets card drops; 0 = off
    "steam_idle_pause_while_playing": True,  # the farm steps aside while the user plays a game of their own
    "steam_idle_notify": True,  # Steam IDLE events go to the notifier (toast, Telegram/Discord)
    "steam_idle_unlock_min_minutes": 0,
    "steam_idle_unlock_max_minutes": 0,
    "steam_idle_unlock_skip_hidden": True,
    "steam_idle_user_denylist": [],  # the user's own anti-cheat app ids, merged with the built-in table
    "streamer_watchdog_enabled": True,
    "game_directories": [],
    "priority_games": ["Rust", "Path of Exile 2", "Cyberpunk 2077", "The Witcher 3: Wild Hunt", "Hunt: Showdown 1896", "No Man's Sky"],
    "user_linked_games": [],
    "excluded_games": [],
    "priority_mode": 0,  # 0 = PRIORITY_ONLY (farms strictly priority games)
    "games_to_pause": DEFAULT_GAMES_PROCESSES,
    "ignored_processes": [],
    "ignored_channels": [],
    "ui_theme": "titanium",
    "ui_backdrop_type": "3d",
    "ui_relief_mode": "hex-magma",
    "ui_relief_opacity": 85,
}

REFUSAL_LOG_EVERY = 10 * 60
REFUSAL_LOG_MAX_KEYS = 256
ENGINE_SHUTDOWN_TIMEOUT = 10


class RefusalLog:
    """Token refusals per "METHOD path": the first is logged, repeats at most once per REFUSAL_LOG_EVERY with a count, so a
    page left open without the token does not write two lines every 5 s."""

    def __init__(self) -> None:
        self._last: dict[str, float] = {}
        self._skipped: dict[str, int] = {}

    def note(self, key: str, now: float) -> str | None:
        last = self._last.get(key)
        if last is not None and now - last < REFUSAL_LOG_EVERY:
            self._skipped[key] = self._skipped.get(key, 0) + 1
            return None
        if len(self._last) >= REFUSAL_LOG_MAX_KEYS:  # keys are request paths: a scanner must not grow the dicts without bound
            fresh = {k: v for k, v in self._last.items() if now - v < REFUSAL_LOG_EVERY}
            self._last = fresh if len(fresh) < REFUSAL_LOG_MAX_KEYS else {}
            self._skipped = {k: v for k, v in self._skipped.items() if k in self._last}
        self._last[key] = now
        skipped = self._skipped.pop(key, 0)
        more = f" ({skipped} more since the last line)" if skipped else ""
        return f"Refused {key}: missing or wrong API token{more}"


_REFUSALS = RefusalLog()


EXCLUDED_REASON = "в исключениях: не фармится"


def mark_excluded(g: dict, excluded, known_titles: "set[str] | frozenset[str]" = frozenset()) -> None:
    """The engine never farms an excluded game, even a queued one (twitch.py wanted_games, same name matching): the
    state says so, so a game in both lists is not shown as running. The catalog dicts are cached between polls, so a
    game taken out of the exclusions loses the mark."""
    if any(list_entry_matches(g.get("name", ""), ex, known_titles) for ex in excluded):
        g["farmable"], g["not_farmable_reason"] = False, EXCLUDED_REASON
    elif g.get("not_farmable_reason") == EXCLUDED_REASON:
        g.pop("farmable", None)
        g.pop("not_farmable_reason", None)


_SECRET_SETTING = re.compile(r"token|webhook|password|secret|api_?key", re.IGNORECASE)


def settings_change_lines(old: dict, new: dict) -> list[str]:
    """One "key: old -> new" line per changed setting (lists as +added -removed); secrets only say "changed"."""
    lines = []
    for key, value in new.items():
        before = old.get(key)
        if before == value:
            continue
        if _SECRET_SETTING.search(key):
            lines.append(f"{key}: changed")
        elif isinstance(before, list) and isinstance(value, list):
            added = [v for v in value if v not in before]
            removed = [v for v in before if v not in value]
            lines.append(f"{key}: +{added} -{removed}" if added or removed else f"{key}: reordered")
        else:
            lines.append(f"{key}: {before} -> {value}")
    return lines


def game_drop_summary(best: Any, campaigns: list, remaining: Callable[[Any], Optional[int]] = campaign_remaining_watch_minutes) -> dict:
    """Drops of a game over all its active campaigns (Albion runs two weeks at once): totals, done only when every one is,
    and the watch time still needed. Without an active campaign the best one alone counts."""
    active = [c for c in campaigns if getattr(c, "active", False)] or [best]
    total = sum(getattr(c, "total_drops", 0) or 0 for c in active)
    claimed = sum(getattr(c, "claimed_drops", 0) or 0 for c in active)
    finished = all(getattr(c, "finished", False) for c in active)
    left = [m for c in active if not getattr(c, "finished", False) and (m := remaining(c)) is not None]
    return {"total": total, "claimed": claimed, "finished": finished, "remaining_minutes": sum(left) if left else None}


def better_campaign(current: Any, candidate: Any, horizon: datetime) -> Any:
    """Of two campaigns of one game, the one the shelf should show: farmable first, then active, then not finished."""
    if current is None:
        return candidate

    def rank(camp: Any) -> tuple:
        return (bool(camp.can_earn_within(horizon)), bool(getattr(camp, "active", False)), not getattr(camp, "finished", False))

    return candidate if rank(candidate) > rank(current) else current


def _dimmer_off_response() -> web.Response:
    """The Dimmer tab is turned off: its commands are refused (reading the state stays allowed)."""
    return web.json_response({"error": "module_disabled"}, status=409)


_TROPHIES_CACHE: tuple[tuple[str, int, int], list[dict]] | None = None


def _parse_trophies() -> list[dict]:
    trophies = []
    try:
        with open(TROPHIES_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception as e:
        logger.error(f"Error reading Trophies.md: {e}")
        return trophies
    for i, raw_line in enumerate(lines):
        line = raw_line.strip()
        if not line.startswith("|"):
            continue
        parts = [p.strip() for p in line.split("|")[1:-1]]
        if len(parts) >= 5:
            first_col = parts[0].lower()
            second_col = parts[1].lower().replace("**", "")
            if any(marker in first_col for marker in ("дата", "date", ":---", "---")):
                continue
            if second_col in ("игра", "game", "title"):
                continue
            trophies.append({
                "id": f"tr-{i}",
                "date": parts[0],
                "game": parts[1].replace("**", ""),
                "drop_name": parts[2],
                "campaign": parts[3],
                "status": "Claimed" if ("Забран" in parts[4] or "Claimed" in parts[4]) else parts[4],
            })
    return trophies[::-1]  # Latest first


class SentinelSupervisor:
    def __init__(self):
        self.api_token = take_api_token()  # first, so no child process created below inherits it
        logger.info("Local API token: %s", "required" if self.api_token else "not set (development or test run)")
        self.app = web.Application()
        self.twitch_client: Optional[Twitch] = None
        self.scanner = GameScanner()
        self.settings: dict = self.load_settings()
        reward_campaigns.apply_setting(STATE_BRIDGE, self.settings)
        STATE_BRIDGE.reward_auto_queue_hook = lambda: apply_reward_auto_queue(self)
        set_native_toasts(self.settings.get("native_toasts", True))
        UPDATER.set_channel(self.settings.get("update_channel", "stable"))
        NOTIFIER.add_listener(WEBHOOKS.deliver)
        self.ws_clients: set[web.WebSocketResponse] = set()
        self.is_running = True
        self.force_paused = False
        self.hardware_state = {
            "is_gaming": False,
            "detected_game": None,
            "on_battery": False,
            "is_paused": False,
            "ping_ms": None,  # not measured yet; the UI shows "—"
            "cpu_percent": 12,
            "gpu_percent": None,  # never measured
        }
        self.luna_countdown: Optional[int] = None
        self.luna_fired = False
        self.giveaways = GiveawaysOrchestrator()
        self._module_sync_tasks: set = set()
        self._module_sync_lock = asyncio.Lock()
        self._android_login_lock = asyncio.Lock()
        self.dimmer = DimmerController(module_enabled=lambda: tab_enabled(self.settings, "dimmer"))
        self.steam_idle = create_steam_idle_controller(
            PROJECT_DIR, resolve_fgc_root(), lambda key, default=False: self.settings.get(key, default),
            lambda key, value: apply_change(self.settings, lambda current: current.__setitem__(key, value), self.save_settings),
            inert=steam_idle_backend_kind(TEST_MODE, STEAM_IDLE_LIVE) == "inert",
            module_enabled=lambda: tab_enabled(self.settings, "steamidle"), notify=NOTIFIER.notify)
        self.steam_idle_routes = SteamIdleRoutes(self.steam_idle)
        (PROJECT_DIR / "data").mkdir(exist_ok=True)
        self.startup_copies = startup_copies.StartupCopies(
            startup_copies.NullBackend() if TEST_MODE else startup_copies.SystemBackend(), PROJECT_DIR, GIVEAWAYS_TASK_NAME,
            PROJECT_DIR / "data" / "startup_cleanup_backup.json", set_autostart_status,
            notify=lambda key, text: NOTIFIER.notify("startup_copies", key, "Hell Harvest", text))
        self.startup_copies_routes = StartupCopiesRoutes(
            self.startup_copies, PROJECT_DIR, self._config_defaults(), lambda: bool(self.settings.get("installer_hint_dismissed", False)),
            lambda: apply_change(self.settings, lambda current: current.__setitem__("installer_hint_dismissed", True), self.save_settings),
            startup_copies.downloads_dir(), APP_VERSION, RELEASES_PAGE_URL)
        self.health_history = health_history.HealthHistory(PROJECT_DIR / "data" / "health_history.json", time.time)
        self.health_watch = health_watch.HealthWatch(
            PROJECT_DIR / "data" / "health_watch.json", time.time, lambda: health_watch.enabled_from(self.settings),
            lambda: health_watch.hours_from(self.settings), self._health_watch_run,
            lambda key, message: NOTIFIER.notify("health_watch", key, "Hell Harvest", message, launch="health"),
            lambda: "en" if self.settings.get("language") == "English" else "ru", history=self.health_history)
        self.auto_repair = health.AutoRepair(
            lambda: health.run_health(self._health_context(self._health_lang())),
            lambda fix_id: health.run_fix(fix_id, self._fix_context(self._health_lang(), None, auto=True)),
            lambda: self.settings.get("auto_repair_enabled") is not False,
            lambda key, message: NOTIFIER.notify("auto_repair", key, "Hell Harvest", message, launch="health"), self._health_lang)
        self.app.on_shutdown.append(self._on_app_shutdown)
        self._setup_routes()

    @staticmethod
    def _config_defaults() -> dict:
        """What a fresh config.json holds: the built-in defaults over config.default.json (to tell the user's choices from untouched ones)."""
        defaults = copy.deepcopy(SUPERVISOR_DEFAULTS)
        try:
            defaults.update(json.loads((PROJECT_DIR / "config.default.json").read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as exc:
            logger.warning("config.default.json is not readable; every setting counts as the user's: %s", exc)
        return defaults

    async def startup_copies_check(self) -> None:
        """Once per start: dead autostart entries of other copies are removed, live ones are announced."""
        try:
            outcome = await asyncio.to_thread(self.startup_copies.startup_check)
            logger.info("Other copies check: %d dead entries removed, %d findings left", len(outcome["cleaned"]), outcome["remaining"])
        except Exception as exc:
            logger.error("Checking for other copies failed: %s", exc, exc_info=True)

    def load_settings(self) -> dict:
        default_settings = copy.deepcopy(SUPERVISOR_DEFAULTS)
        if not CONFIG_FILE.exists():
            default_template = PROJECT_DIR / "config.default.json"
            if default_template.exists():
                try:
                    shutil.copy2(default_template, CONFIG_FILE)
                except Exception as exc:
                    logger.warning("Failed copying default config template: %s", exc)

        if CONFIG_FILE.exists():
            try:
                # utf-8-sig: Notepad and PowerShell save a BOM, which plain utf-8 refuses to parse
                with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                    reward_campaigns.drop_invalid_setting(data)
                    default_settings.update(data)
                    apply_disabled_tabs(default_settings)
                health.note_settings_error(None)
            except Exception as e:
                logger.warning(f"Could not load config.json: {e}")
                health.note_settings_error(f"{type(e).__name__}: {e}")

        # Sanitize games_to_pause: remove any non-game system utilities or ignored processes
        raw_pause_games = default_settings.get("games_to_pause", DEFAULT_GAMES_PROCESSES)
        ignored = set(p.lower() for p in default_settings.get("ignored_processes", []))
        if len(raw_pause_games) > 60:
            logger.info("Auto-pruning legacy bloated games_to_pause list to curated AAA defaults.")
            raw_pause_games = DEFAULT_GAMES_PROCESSES
        cleaned_pause_games = [
            g for g in raw_pause_games
            if g and g.lower() not in SYSTEM_NON_GAME_EXES and g.lower() not in ignored
        ]
        if not cleaned_pause_games:
            cleaned_pause_games = [g for g in DEFAULT_GAMES_PROCESSES if g.lower() not in ignored]
        default_settings["games_to_pause"] = cleaned_pause_games
        default_settings.setdefault("ignored_processes", [])

        # Normalize priority_games from config.json
        if "priority_games" in default_settings:
            norm_list = [normalize_priority_entry(g) for g in default_settings["priority_games"]]
            seen = set()
            default_settings["priority_games"] = [g for g in norm_list if not (g in seen or seen.add(g))]

        # Sync with DevilXD core settings.json if present
        try:
            devilxd_settings = json_load(SETTINGS_PATH, devilxd_default_settings)
            if devilxd_settings.get("priority"):
                p_list = [normalize_priority_entry(g) for g in devilxd_settings["priority"]]
                seen = set()
                default_settings["priority_games"] = [g for g in p_list if not (g in seen or seen.add(g))]
            if devilxd_settings.get("exclude"):
                default_settings["excluded_games"] = [normalize_game_name(g) for g in devilxd_settings["exclude"]]
            if "priority_mode" in devilxd_settings:
                pm_val = devilxd_settings["priority_mode"]
                default_settings["priority_mode"] = pm_val.value if hasattr(pm_val, "value") else int(pm_val)
        except Exception as e:
            logger.warning(f"Could not read DevilXD settings.json: {e}")

        return default_settings

    def save_settings(self):
        # 1. Normalize priority games list
        priority_list = [normalize_priority_entry(g) for g in self.settings.get("priority_games", [])]
        seen = set()
        deduped_priority = [g for g in priority_list if not (g in seen or seen.add(g))]
        self.settings["priority_games"] = deduped_priority

        exclude_list = [normalize_game_name(g) for g in self.settings.get("excluded_games", [])]
        self.settings["excluded_games"] = exclude_list

        # Sanitize games_to_pause
        raw_pause_games = self.settings.get("games_to_pause", DEFAULT_GAMES_PROCESSES)
        ignored = set(p.lower() for p in self.settings.get("ignored_processes", []))
        self.settings["games_to_pause"] = [
            g for g in raw_pause_games
            if g and g.lower() not in SYSTEM_NON_GAME_EXES and g.lower() not in ignored
        ]

        priority_mode_val = int(self.settings.get("priority_mode", 0))
        set_native_toasts(self.settings.get("native_toasts", True))
        UPDATER.set_channel(self.settings.get("update_channel", "stable"))

        # 2-3. Supervisor config and DevilXD engine settings.json (full type serialization): both or neither
        def write_supervisor():
            atomic_write_json(CONFIG_FILE, self.settings)

        def write_engine():
            devilxd_settings = json_load(SETTINGS_PATH, devilxd_default_settings)
            devilxd_settings["priority"] = deduped_priority
            devilxd_settings["exclude"] = set(exclude_list)
            try:
                devilxd_settings["priority_mode"] = PriorityMode(priority_mode_val)
            except Exception:
                devilxd_settings["priority_mode"] = PriorityMode.ENDING_SOONEST
            json_save(SETTINGS_PATH, devilxd_settings, sort=True)
            logger.info(f"Synchronized {len(deduped_priority)} priority games (mode={priority_mode_val}) into {SETTINGS_PATH.name}")

        try:
            save_transaction([CONFIG_FILE, SETTINGS_PATH], [write_supervisor, write_engine])
        except Exception as e:
            logger.error(f"Failed to save settings, the previous files were restored: {e}", exc_info=True)
            raise

        # 4. Notify active Twitch client
        if self.twitch_client and hasattr(self.twitch_client, "settings"):
            try:
                self.twitch_client.settings.priority = deduped_priority
                self.twitch_client.settings.exclude = set(exclude_list)
                self.twitch_client.settings.ignored_channels = self.settings.get("ignored_channels", [])
                try:
                    self.twitch_client.settings.priority_mode = PriorityMode(priority_mode_val)
                except Exception as exc:
                    logger.debug("Failed setting PriorityMode(%s): %s", priority_mode_val, exc)
                apply_engine_flags(self.twitch_client, self.settings)
                self.twitch_client.settings.save(force=True)
                if hasattr(self.twitch_client, "change_state"):
                    self.twitch_client.change_state(State.INVENTORY_FETCH)
                logger.info("Live Twitch client notified of updated priority games.")
            except Exception as e:
                logger.error(f"Error updating live twitch client settings: {e}")

    def load_trophies(self) -> list[dict]:
        """Trophies.md parsed newest first; re-read only when the file's (mtime, size) changed."""
        global _TROPHIES_CACHE
        try:
            st = TROPHIES_FILE.stat()
        except FileNotFoundError:
            _TROPHIES_CACHE = None
            return []
        except OSError as e:
            logger.error(f"Error reading Trophies.md: {e}")
            return []
        key = (str(TROPHIES_FILE), st.st_mtime_ns, st.st_size)
        cached = _TROPHIES_CACHE
        if cached is None or cached[0] != key:
            cached = _TROPHIES_CACHE = (key, _parse_trophies())
        return list(cached[1])

    def _setup_routes(self):
        self.app.router.add_get("/api/state", self.handle_get_state)
        self.app.router.add_get("/api/ping", self.handle_ping)
        self.app.router.add_get("/api/v1/health", self.handle_get_health)
        self.app.router.add_post("/api/v1/health/fix", self.handle_post_health_fix)
        self.app.router.add_get("/api/v1/health/history", self.handle_get_health_history)
        self.app.router.add_get("/api/logs", self.handle_get_logs)
        self.app.router.add_get("/api/catalog", self.handle_get_catalog)
        self.app.router.add_get("/api/verify-game", self.handle_verify_game)
        self.app.router.add_get("/api/search-games", self.handle_search_games)
        self.app.router.add_post("/api/settings", self.handle_post_settings)
        self.app.router.add_post("/api/games/toggle-linked", self.handle_toggle_game_linked)
        self.app.router.add_post("/api/claim", self.handle_claim)
        self.app.router.add_post("/api/switch-streamer", self.handle_switch_streamer)
        self.app.router.add_post("/api/farm/force", self.handle_force_farm)
        self.app.router.add_post("/api/farm/cancel-force", self.handle_cancel_force_farm)
        self.app.router.add_post("/api/farm/clear-force", self.handle_cancel_force_farm)

        self.app.router.add_post("/api/rescan", self.handle_rescan)
        self.app.router.add_post("/api/scan-games", self.handle_scan_games)
        self.app.router.add_post("/api/hardware/ignore-process", self.handle_ignore_process)
        self.app.router.add_post("/api/installed-games/clear", self.handle_clear_installed_games)
        self.app.router.add_post("/api/installed-games/remove", self.handle_remove_installed_game)
        self.app.router.add_post("/api/installed-games/restore", self.handle_restore_installed_game)
        self.app.router.add_get("/api/ignored-games", self.handle_get_ignored_games)
        self.app.router.add_post("/api/ignored-games/restore", self.handle_restore_installed_game)
        self.app.router.add_post("/api/open-vault", self.handle_open_vault)
        self.app.router.add_post("/api/open-trophies-file", self.handle_open_vault)
        self.app.router.add_post("/api/trophies/clear", self.handle_clear_trophies)
        self.app.router.add_post("/api/sync", self.handle_sync)
        self.app.router.add_post("/api/campaigns/sync", self.handle_sync)
        self.app.router.add_get("/api/game-directories", self.handle_get_game_directories)
        self.app.router.add_post("/api/game-directories/add", self.handle_add_game_directory)
        self.app.router.add_post("/api/game-directories/remove", self.handle_remove_game_directory)
        self.app.router.add_post("/api/browse-folder", self.handle_browse_folder)
        self.app.router.add_post("/api/shutdown", self.handle_shutdown)
        self.app.router.add_post("/api/auth/logout", self.handle_logout)
        self.app.router.add_post("/api/auth/android-token", self.handle_android_token)
        self.app.router.add_post("/api/logout", self.handle_logout)
        self.app.router.add_post("/api/backup", self.handle_backup_profile)
        self.app.router.add_get("/api/webhooks", self.handle_get_webhooks)
        self.app.router.add_post("/api/webhooks", self.handle_post_webhooks)
        self.app.router.add_post("/api/webhooks/test", self.handle_test_webhook)
        self.app.router.add_get("/api/backups", self.handle_list_backups)
        self.app.router.add_post("/api/backup/restore", self.handle_restore_backup)
        self.app.router.add_post("/api/game-directories/clear-cache", self.handle_clear_installed_games)
        self.app.router.add_post("/api/settings/reset", self.handle_reset_settings)
        self.app.router.add_post("/api/restart", self.handle_restart)
        self.app.router.add_post("/api/system/restart", self.handle_restart)
        self.app.router.add_post("/api/toggle-daemon", self.handle_toggle_daemon)
        self.app.router.add_get("/api/autostart", self.handle_get_autostart)
        self.app.router.add_post("/api/autostart", self.handle_post_autostart)
        self.app.router.add_get("/api/diagnostic-report", self.handle_get_diagnostic_report)
        copies = self.startup_copies_routes
        self.app.router.add_get("/api/startup-copies", copies.get_state)
        self.app.router.add_post("/api/startup-copies/remove", copies.remove)
        self.app.router.add_post("/api/startup-copies/move-autostart", copies.move_autostart)
        self.app.router.add_post("/api/startup-copies/close", copies.close)
        self.app.router.add_post("/api/startup-copies/import", copies.import_data)
        self.app.router.add_post("/api/startup-copies/dismiss-hint", copies.dismiss_hint)
        self.app.router.add_post("/api/clipboard/copy", self.handle_clipboard_copy)
        self.app.router.add_get("/api/updates/check", self.handle_check_updates)
        self.app.router.add_post("/api/updates/apply", self.handle_apply_update)
        self.app.router.add_get("/api/updates/status", self.handle_get_update_status)
        self.app.router.add_get("/api/updates/rollback", self.handle_get_rollback)
        self.app.router.add_post("/api/updates/rollback", self.handle_apply_rollback)
        self.app.router.add_get("/ws", self.handle_ws)
        self.app.router.add_get("/api/v1/giveaways/state", self.handle_giveaways_state)
        self.app.router.add_post("/api/v1/giveaways/claim", self.handle_giveaways_claim)
        self.app.router.add_post("/api/v1/giveaways/abort", self.handle_giveaways_abort)
        self.app.router.add_post("/api/v1/giveaways/toggle-scheduler", self.handle_giveaways_toggle_scheduler)
        self.app.router.add_post("/api/v1/giveaways/scheduler-days", self.handle_giveaways_scheduler_days)
        self.app.router.add_post("/api/v1/giveaways/auth/{store}", self.handle_giveaways_auth)
        self.app.router.add_get("/api/v1/giveaways/stream", self.handle_giveaways_stream)
        self.app.router.add_get("/api/v1/giveaways/readiness", self.handle_giveaways_readiness)
        self.app.router.add_post("/api/v1/giveaways/install-engine", self.handle_giveaways_install_engine)
        self.app.router.add_post("/api/v1/giveaways/browser", self.handle_giveaways_browser)
        self.app.router.add_get("/api/v1/dimmer/state", self.handle_dimmer_state)
        self.app.router.add_post("/api/v1/dimmer/brightness", self.handle_dimmer_brightness)
        self.app.router.add_post("/api/v1/dimmer/blackout", self.handle_dimmer_blackout)
        self.app.router.add_post("/api/v1/dimmer/timer", self.handle_dimmer_timer)
        self.app.router.add_post("/api/v1/dimmer/ultradark", self.handle_dimmer_ultradark)
        self.app.router.add_post("/api/v1/dimmer/mute", self.handle_dimmer_mute)
        self.app.router.add_post("/api/v1/dimmer/save-baseline", self.handle_dimmer_save_baseline)
        self.app.router.add_post("/api/v1/dimmer/restore-baseline", self.handle_dimmer_restore_baseline)
        steam_idle = self.steam_idle_routes
        self.app.router.add_get("/api/v1/steam-idle/state", steam_idle.state)
        self.app.router.add_get("/api/v1/steam-idle/log", steam_idle.log)
        self.app.router.add_post("/api/v1/steam-idle/log/clear", steam_idle.log_clear)
        self.app.router.add_post("/api/v1/steam-idle/ack", steam_idle.ack)
        self.app.router.add_post("/api/v1/steam-idle/login", steam_idle.login)
        self.app.router.add_post("/api/v1/steam-idle/check", steam_idle.check)
        self.app.router.add_post("/api/v1/steam-idle/scan", steam_idle.scan)
        self.app.router.add_post("/api/v1/steam-idle/farm/start", steam_idle.farm_start)
        self.app.router.add_post("/api/v1/steam-idle/farm/stop", steam_idle.farm_stop)
        self.app.router.add_post("/api/v1/steam-idle/farm/pause", steam_idle.farm_pause)
        self.app.router.add_post("/api/v1/steam-idle/farm/resume", steam_idle.farm_resume)
        self.app.router.add_post("/api/v1/steam-idle/farm/skip", steam_idle.farm_skip)
        self.app.router.add_post("/api/v1/steam-idle/farm/release", steam_idle.farm_release)
        self.app.router.add_post("/api/v1/steam-idle/farm/settings", steam_idle.farm_settings)
        self.app.router.add_post("/api/v1/steam-idle/denylist/add", steam_idle.denylist_add)
        self.app.router.add_post("/api/v1/steam-idle/denylist/remove", steam_idle.denylist_remove)
        self.app.router.add_post("/api/v1/steam-idle/achievements/ack", steam_idle.achievements_ack)
        self.app.router.add_post("/api/v1/steam-idle/achievements/settings", steam_idle.achievements_settings)
        self.app.router.add_post("/api/v1/steam-idle/library/scan", steam_idle.library_scan)
        self.app.router.add_get("/api/v1/steam-idle/library", steam_idle.library)
        self.app.router.add_get("/api/v1/steam-idle/stats", steam_idle.stats)
        self.app.router.add_post("/api/v1/steam-idle/stats/reset", steam_idle.stats_reset)
        self.app.router.add_get("/api/v1/steam-idle/achievements", steam_idle.achievements_read)
        self.app.router.add_post("/api/v1/steam-idle/achievements/start", steam_idle.achievements_start)
        self.app.router.add_post("/api/v1/steam-idle/achievements/resume-interrupted", steam_idle.achievements_resume_interrupted)
        self.app.router.add_post("/api/v1/steam-idle/achievements/discard-interrupted", steam_idle.achievements_discard_interrupted)
        self.app.router.add_post("/api/v1/steam-idle/achievements/stop", steam_idle.achievements_stop)
        self.app.router.add_post("/api/v1/steam-idle/achievements/pause", steam_idle.achievements_pause)
        self.app.router.add_post("/api/v1/steam-idle/achievements/resume", steam_idle.achievements_resume)
        self.app.router.add_post("/api/v1/steam-idle/achievements/skip", steam_idle.achievements_skip)

        # CORS preflight middleware
        self.app.middlewares.append(self.cors_middleware)

    @web.middleware
    async def cors_middleware(self, request, handler):
        origin = request.headers.get("Origin")
        if not origin_allowed(origin) or not host_allowed(request.headers.get("Host")):
            logger.warning(f"Refused {request.method} {request.path} from origin={origin!r} host={request.headers.get('Host')!r}")
            return web.json_response({"status": "error", "message": "Forbidden"}, status=403)

        def allow(headers):
            if origin:
                headers["Access-Control-Allow-Origin"] = origin
                headers["Vary"] = "Origin"
                headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS, PUT, DELETE"
                headers["Access-Control-Allow-Headers"] = f"Content-Type, Authorization, X-Requested-With, {TOKEN_HEADER}"

        if request.method == "OPTIONS":  # a preflight carries no custom headers: the origin and host checks above are its only gate
            response = web.Response()
            allow(response.headers)
            return response
        if not token_allowed(self.api_token, request.path, request.headers, request.query):
            if line := _REFUSALS.note(f"{request.method} {request.path}", time.monotonic()):
                logger.warning(line)
            response = web.json_response({"error": "unauthorized"}, status=401)
            allow(response.headers)
            return response
        try:
            response = await handler(request)
        except web.HTTPException as ex:
            allow(ex.headers)
            raise ex
        except Exception as err:
            logger.error(f"Unhandled exception in request {request.path}: {err}", exc_info=True)
            ex = web.HTTPInternalServerError(
                text=json.dumps({"error": str(err)}, ensure_ascii=False),
                content_type="application/json"
            )
            allow(ex.headers)
            raise ex

        allow(response.headers)
        return response

    def get_app_version(self) -> str:
        try:
            v_file = PROJECT_DIR / "core" / "version.py"
            if v_file.exists():
                text = v_file.read_text(encoding="utf-8")
                match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', text)
                if match:
                    return match.group(1)
        except Exception as exc:
            logger.debug("Failed reading version.py: %s", exc)
        from version import __version__
        return __version__

    async def get_full_state(self) -> dict:
        trophies = self.load_trophies()
        uptime_hours = round((datetime.now().timestamp() - STATE_BRIDGE.start_time) / 3600, 1)
        traffic_saved_mb = round(uptime_hours * 3.5 * 3600 / 8, 0) if uptime_hours > 0 else 0

        # Return actual active drop from STATE_BRIDGE without fake mocks
        active_drop = STATE_BRIDGE.active_drop

        # Authentic Twitch Drops catalog + detected installed games
        # utilities that an older scan listed as installed games stay in the user's files but are not shown as games
        catalog_games = [
            g for g in CAMPAIGNS_FETCHER.get_catalog()
            if g.get("has_drops") or not NON_GAME_NAMES.search(str(g.get("name", "")))
        ]
        if self.twitch_client and hasattr(self.twitch_client, "inventory"):
            raw_inv = self.twitch_client.inventory
            inv_list = raw_inv if isinstance(raw_inv, list) else list(getattr(raw_inv, "campaigns", {}).values())
            camp_map = {}
            camps_of_game: dict[str, list] = {}
            horizon = datetime.now(timezone.utc) + timedelta(hours=1)
            for camp in inv_list:
                if hasattr(camp, "game") and camp.game and camp.game.name:
                    key = camp.game.name.strip().lower()
                    camp_map[key] = better_campaign(camp_map.get(key), camp, horizon)
                    camps_of_game.setdefault(key, []).append(camp)
            user_linked_set = {str(k).strip().lower() for k in self.settings.get("user_linked_games", [])}
            trophy_games_set = {t.get("game", "").strip().lower() for t in trophies if t.get("game")}
            excluded = self.settings.get("excluded_games", [])
            # the engine's own source, so the "excluded" mark agrees with what it farms
            known_titles = known_game_titles(inv_list)

            for g in catalog_games:
                gn = g.get("name", "").strip().lower()
                # 1. Smart campaign lookup (Hunt: Showdown 1896 matches Hunt: Showdown)
                matched_camp, matched_key = camp_map.get(gn), gn
                if not matched_camp:
                    for c_name, camp_obj in camp_map.items():
                        if smart_game_match(c_name, gn):
                            matched_camp, matched_key = camp_obj, c_name
                            break

                is_user_linked = (
                    gn in user_linked_set or
                    any(smart_game_match(k, gn) for k in user_linked_set)
                )
                is_in_trophies = (
                    gn in trophy_games_set or
                    any(smart_game_match(t, gn) for t in trophy_games_set)
                )

                if matched_camp:
                    camp = matched_camp
                    claimed = getattr(camp, "claimed_drops", 0) or 0
                    finished = getattr(camp, "finished", False)
                    twitch_linked = getattr(camp, "linked", False) is True

                    # Universal Link Detection:
                    # 1. Twitch native OAuth link
                    # 2. Drops claimed in Twitch inventory (user proved connection)
                    # 3. Campaign completed (finished)
                    # 4. User manually confirmed link or trophy exists in Trophies.md
                    # only this poll's campaigns count: the catalog dicts are cached, so last poll's values would stick
                    summary = game_drop_summary(camp, camps_of_game.get(matched_key, [camp]))
                    is_linked = bool(
                        twitch_linked or
                        claimed > 0 or
                        finished or
                        summary["claimed"] > 0 or
                        is_user_linked or
                        is_in_trophies
                    )
                    g["is_account_connected"] = is_linked
                    g["account_link_url"] = getattr(camp, "link_url", "") or "https://www.twitch.tv/settings/connections"
                    is_camp_finished = bool(summary["finished"] or (summary["total"] > 0 and summary["claimed"] >= summary["total"]))
                    g["is_finished"] = is_camp_finished
                    g["total_drops"] = summary["total"]
                    g["claimed_drops"] = summary["claimed"]
                    if is_camp_finished:
                        g["progress_percent"] = 100.0
                        g["remaining_watch_minutes"] = 0
                    else:
                        g["progress_percent"] = round(getattr(camp, "progress", 0.0) * 100, 1)
                        watch_left = summary["remaining_minutes"]
                        if watch_left is not None:
                            g["remaining_watch_minutes"] = watch_left
                        else:
                            g.pop("remaining_watch_minutes", None)  # catalog dicts are cached: no stale value from an earlier poll
                    if hasattr(camp, "allowed_channels") and camp.allowed_channels:
                        g["allowed_channels"] = [ch.name for ch in camp.allowed_channels]
                    try:
                        g["farmable"], g["not_farmable_reason"] = campaign_farmability(camp)
                    except Exception as exc:
                        logger.warning("Could not judge farmability of %s: %s", g.get("name"), exc, exc_info=True)
                else:
                    # no campaign in the inventory now: drop the values an earlier poll cached in this dict
                    g.pop("remaining_watch_minutes", None)
                    for stale in ("is_finished", "claimed_drops", "total_drops", "progress_percent"):
                        g.pop(stale, None)
                    if is_user_linked or is_in_trophies:
                        g["is_account_connected"] = True
                    if inv_list and g.get("has_drops"):
                        # the public catalog lists it, but the engine's inventory has no such campaign: it cannot be farmed
                        g["farmable"] = False
                        g["not_farmable_reason"] = "кампании нет в инвентаре Twitch"
                mark_excluded(g, excluded, known_titles)

            # Also synthesize any campaigns from inventory that have claimed drops or are finished, but not yet in catalog
            matched_cat_names = {g.get("name", "").strip().lower() for g in catalog_games}
            for camp in inv_list:
                c_game_name = getattr(camp.game, "name", "") if hasattr(camp, "game") and camp.game else ""
                if not c_game_name:
                    continue
                c_claimed = getattr(camp, "claimed_drops", 0) or 0
                c_finished = getattr(camp, "finished", False)
                if c_claimed > 0 or c_finished:
                    if not any(smart_game_match(c_game_name, cn) for cn in matched_cat_names):
                        catalog_games.append({
                            "id": f"inv-{clean_title(c_game_name).replace(' ', '-')}",
                            "name": c_game_name,
                            "is_installed": False,
                            "has_drops": False,
                            "is_active_now": False,
                            "category": f"Собрано ({c_claimed})",
                            "box_art": getattr(camp.game, "box_art", "") or "",
                            "claimed_drops": c_claimed,
                            "total_drops": getattr(camp, "total_drops", c_claimed) or c_claimed,
                            "is_account_connected": getattr(camp, "linked", True),
                            "is_finished": c_finished,
                        })
                        matched_cat_names.add(c_game_name.strip().lower())

        for g in catalog_games:
            cover = COVER_KEEPER.pick(g.get("name", ""), g.get("box_art"))
            if cover != g.get("box_art"):
                g["box_art"] = cover

        installed_games = [g for g in catalog_games if g.get("is_installed")]
        slot_minutes, slot_budget = reward_campaigns.slot_status(STATE_BRIDGE, self.settings)

        return {
            "version": self.get_app_version(),
            "connected": True,
            "user_id": STATE_BRIDGE.user_id,
            "username": STATE_BRIDGE.username,
            "status_text": STATE_BRIDGE.status_text,
            "watching_channel": STATE_BRIDGE.watching_channel,
            "available_channels": STATE_BRIDGE.available_channels,
            "active_drop": active_drop,
            "forced_game": getattr(self.twitch_client, "forced_game", None) or getattr(STATE_BRIDGE, "forced_game", None),
            "watchdog_status": getattr(STATE_BRIDGE, "watchdog_status", None),
            "oauth_code": getattr(STATE_BRIDGE, "oauth_code", None),
            "oauth_uri": getattr(STATE_BRIDGE, "oauth_uri", None),
            "auth_client": auth_client_name(self.twitch_client),  # "android": full campaign list; "tv": only started campaigns
            "hardware": self.hardware_state,
            "stats": {
                "traffic_saved_mb": int(traffic_saved_mb),
                "total_drops_claimed": len(trophies),
                "channel_points_earned": STATE_BRIDGE.channel_points_earned,
                "total_farm_hours": uptime_hours,
            },
            "settings": self.settings,
            "health_watch": self.health_watch.state(),
            "reward_campaigns": reward_campaigns.state_list(STATE_BRIDGE, self.settings),
            "reward_watching": getattr(STATE_BRIDGE, "reward_watching", None) if self.settings.get("reward_campaigns_enabled") is True else None,
            "slot_minutes_today": slot_minutes,
            "slot_budget_today": slot_budget,
            "trophies": trophies,
            **STATE_BRIDGE.state_log_fields(),
            "all_catalog_games": catalog_games,
            "catalog_source": CAMPAIGNS_FETCHER.catalog_source,
            "catalog_updated_at": CAMPAIGNS_FETCHER.catalog_updated_at,
            "installed_games": installed_games,
            "ignored_games": sorted(list(self.scanner.load_ignored_games())) if hasattr(self.scanner, "load_ignored_games") else [],
            # found covers by name, for any game the app shows without working art (no campaign, dead link)
            "covers": covers_by_name(COVER_KEEPER, [g.get("name", "") for g in catalog_games] + self.shelf_game_names(trophies)),
        }

    async def handle_get_state(self, request: web.Request) -> web.Response:
        state = await self.get_full_state()
        return web.json_response(state)

    async def handle_ping(self, request: web.Request) -> web.Response:
        """Cheap liveness for the host watchdog (every ~4 s): in-memory fields only, shaped like the part of /api/state its tray tooltip reads."""
        drop = STATE_BRIDGE.active_drop
        active = None
        if isinstance(drop, dict):
            try:
                pct = int(drop.get("progress_percent") or 0)
            except (TypeError, ValueError):
                pct = 0
            active = {"game": drop.get("game") or "", "progress_percent": pct}
        return web.json_response({
            "ok": True,
            "version": APP_VERSION,
            "hardware": {"is_paused": self.hardware_state.get("is_paused") is True},
            "active_drop": active,
        })

    def _health_context(self, lang: str) -> health.HealthContext:
        """What the read-only health checks may look at: the service's own memory and cached state, nothing that acts."""
        return health.HealthContext(
            project_dir=PROJECT_DIR, log_dir=CORE_DIR, bridge=STATE_BRIDGE, steam_state=self.steam_idle.state,
            giveaways_readiness=lambda: check_giveaways_readiness(self.giveaways, full=False),
            # disk work stays inside the callable: the check runs it in a worker thread, not on the event loop
            giveaways_marker=lambda: (resolve_fgc_root() / "data" / ENGINE_INCOMPLETE_MARK).exists(),
            cached_update=lambda: UPDATER._cached_result, version=APP_VERSION, lang=lang)

    def _health_lang(self) -> str:
        return "en" if self.settings.get("language") == "English" else "ru"

    async def auto_repair_loop(self):
        """Once a second looks whether the background self-repair is due (see health.AutoRepair); it ends with the service."""
        while self.is_running:
            try:
                await self.auto_repair.tick()
            except Exception as exc:  # tick contains its own failures; this is the last guard for the loop
                logger.error("Auto repair loop pass failed: %s", exc, exc_info=True)
            await asyncio.sleep(1)

    async def handle_get_health(self, request: web.Request) -> web.Response:
        """Read-only checks for the "Проверка работы" panel. Runs only when asked; ?lang=en for English texts."""
        lang = "en" if request.query.get("lang") == "en" else "ru"
        result = await health.run_health(self._health_context(lang))
        self.health_watch.record_manual(result["checks"])  # the dot on the menu button follows what the panel just showed
        return web.json_response({**result, "auto_fixes": self.auto_repair.results()})

    async def handle_get_health_history(self, request: web.Request) -> web.Response:
        """The last 20 problems found or fixed by background and manual checks, newest first."""
        return web.json_response({"events": self.health_history.events()})

    async def _health_watch_run(self, lang: str) -> dict:
        """The background watch: the same checks as the panel, without the network ones."""
        return await health.run_health(self._health_context(lang), health.background_checks())

    async def health_watch_loop(self):
        """Once a second looks whether a background health run is due (see health_watch); it stops with the service."""
        while self.is_running:
            try:
                await self.health_watch.tick()
            except Exception as exc:  # tick contains its own failures; this is the last guard for the loop
                logger.error("Health watch loop pass failed: %s", exc, exc_info=True)
            await asyncio.sleep(1)

    def _fix_context(self, lang: str, request: Optional[web.Request], auto: bool = False) -> health.FixContext:
        """What a health fix may do: this service's own functions, called directly (no HTTP to itself), nothing the whitelist in health.py does not name."""
        async def through(handler) -> None:
            if request is None:  # the background self-repair has no request, and runs none of the fixes that need one
                raise health.FixFailed("This fix needs the page's request.")
            response = await handler(request)
            if response.status != 200:
                try:
                    data = json.loads(response.text)
                except (TypeError, ValueError):
                    data = {}
                raise health.FixFailed(str(data.get("error") or data.get("message") or f"HTTP {response.status}"))

        async def steam_login() -> None:
            refusal = self.steam_idle.login()
            if refusal:
                raise health.FixFailed(str(refusal))

        async def install_engine() -> str:
            try:
                return str((await self.giveaways.install_engine()).get("status", ""))
            except web.HTTPException as exc:
                raise health.FixFailed(giveaways_refusal_text(exc)) from exc

        async def apply_update() -> tuple[bool, str]:
            """The same release the Settings page installs: what is installed comes from the release metadata."""
            info = await asyncio.to_thread(UPDATER.check_for_updates)
            url, asset_api_url = info.get("download_url"), info.get("asset_api_url") or None
            if not info.get("update_available") or not url:
                return False, "Нет доступного обновления."
            return await asyncio.to_thread(UPDATER.apply_update_from_url, url, asset_api_url)

        def save_profile_backup() -> Path:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            path = BACKUP_DIR / f"sentinel_profile_before_health_fix_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
            write_backup(path, profile_entries(PROJECT_DIR, SETTINGS_PATH, COOKIES_PATH))  # whatever of the profile exists, config.json included
            return path

        def list_backups() -> list[Path]:
            if not BACKUP_DIR.is_dir():
                return []
            # the fix's own safety copies are the damaged profile itself: never what a restore should pick
            return sorted((p for p in BACKUP_DIR.glob("*.zip") if "_before_health_fix_" not in p.name), key=lambda p: p.stat().st_mtime, reverse=True)

        return health.FixContext(
            health=self._health_context(lang),
            actions=health.FixActions(
                sign_out_twitch=lambda: through(self.handle_logout), steam_login=steam_login, install_engine=install_engine,
                enable_autostart=lambda: set_autostart_status(True), reset_settings=lambda: through(self.handle_reset_settings),
                save_profile_backup=save_profile_backup, list_backups=list_backups,
                stage_restore=lambda zip_path: stage_restore(zip_path, profile_entries(PROJECT_DIR, SETTINGS_PATH, COOKIES_PATH), RESTORE_PENDING_DIR),
                apply_update=apply_update, start_steam=health.system_start_steam, flush_dns=health.system_flush_dns),
            claim_log_dirs=lambda: [PROJECT_DIR, resolve_fgc_root()], engine_root=resolve_fgc_root, auto=auto)

    async def handle_post_health_fix(self, request: web.Request) -> web.Response:
        """One whitelisted fix: {"id": "..."}; ?lang=en for English texts. 400 unknown id or bad body, 409 does not apply now, 500 failed (see health.run_fix)."""
        lang = "en" if request.query.get("lang") == "en" else "ru"
        try:
            body = await request.json()
        except ValueError:
            body = None
        fix_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(fix_id, str):
            return web.json_response({"ok": False, "message": "Expected {\"id\": \"<fix id>\"}." if lang == "en" else "Ожидалось {\"id\": \"<номер исправления>\"}.", "checks": []}, status=400)
        status, payload = await health.run_fix(fix_id, self._fix_context(lang, request))
        return web.json_response(payload, status=status)

    async def handle_get_logs(self, request: web.Request) -> web.Response:
        """The console journal after a cursor: ?after=<seq>&session=<id>. A missing cursor means everything."""
        raw = request.query.get("after", "0")
        if not raw.isascii() or not raw.isdigit():
            raise web.HTTPBadRequest(text=json.dumps({"detail": "after must be a whole number, 0 or more"}), content_type="application/json")
        return web.json_response(STATE_BRIDGE.logs_after(int(raw), request.query.get("session")))

    async def handle_get_catalog(self, request: web.Request) -> web.Response:
        catalog = CAMPAIGNS_FETCHER.get_catalog()
        return web.json_response(catalog, headers={"X-Catalog-Source": CAMPAIGNS_FETCHER.catalog_source})

    async def handle_verify_game(self, request: web.Request) -> web.Response:
        query = request.query.get("query", "").strip()
        result = CAMPAIGNS_FETCHER.verify_game(query)
        return web.json_response(result)

    async def handle_search_games(self, request: web.Request) -> web.Response:
        query = request.query.get("query", "").strip() or request.query.get("q", "").strip()
        results = await asyncio.to_thread(CAMPAIGNS_FETCHER.search_games, query)
        return web.json_response(results)

    async def handle_toggle_game_linked(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            game_name = str(data.get("game") or data.get("name") or "").strip()
            if not game_name:
                return web.json_response({"status": "error", "message": "game name required"}, status=400)
            
            user_linked = list(self.settings.get("user_linked_games", []))
            is_existing = any(smart_game_match(g, game_name) for g in user_linked)
            if is_existing:
                user_linked = [g for g in user_linked if not smart_game_match(g, game_name)]
                is_linked = False
            else:
                user_linked.append(game_name)
                is_linked = True
            
            self.settings["user_linked_games"] = user_linked
            self.save_settings()
            return web.json_response({"status": "ok", "game": game_name, "is_linked": is_linked, "user_linked_games": user_linked})
        except Exception as e:
            logger.error(f"Error in handle_toggle_game_linked: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def _sync_steam_idle_module(self, was_on: bool, now_on: bool | None = None) -> None:
        """Tells the Steam IDLE controller when the setting flipped; a failure is logged and never fails the settings update.
        `now_on` is the state the change that scheduled this sync produced; without it the setting is read now."""
        if now_on is None:
            now_on = tab_enabled(self.settings, "steamidle")
        if now_on == was_on:
            return
        try:
            await self.steam_idle.set_module_enabled(now_on)
        except Exception:
            logger.error("Steam IDLE did not follow the tab switch (now %s)", "on" if now_on else "off", exc_info=True)

    async def _sync_dimmer_module(self, was_on: bool, now_on: bool | None = None) -> None:
        """Tells the dimmer controller when the setting flipped; a failure is logged and never fails the settings update."""
        if now_on is None:
            now_on = tab_enabled(self.settings, "dimmer")
        if now_on == was_on:
            return
        try:
            await self.dimmer.set_module_enabled(now_on)
        except Exception:
            logger.error("Dimmer did not follow the tab switch (now %s)", "on" if now_on else "off", exc_info=True)

    def _schedule_module_sync(self, steam_idle_was_on: bool, dimmer_was_on: bool) -> None:
        """Runs the module syncs in the background (stopping Steam IDLE can take ~16 s) so the settings answer is not held.
        One sync at a time and in order, so a quick off-then-on cannot interleave; the task is kept until it ends."""
        # the state this change produced is fixed now: a later change schedules its own sync, and a quick off-then-on
        # must still stop the module before it starts again
        steam_idle_now, dimmer_now = tab_enabled(self.settings, "steamidle"), tab_enabled(self.settings, "dimmer")
        task = asyncio.create_task(self._run_module_sync(steam_idle_was_on, dimmer_was_on, steam_idle_now, dimmer_now))
        self._module_sync_tasks.add(task)
        task.add_done_callback(self._module_sync_finished)

    async def _run_module_sync(self, steam_idle_was_on: bool, dimmer_was_on: bool,
                               steam_idle_now: bool | None = None, dimmer_now: bool | None = None) -> None:
        async with self._module_sync_lock:
            await self._sync_steam_idle_module(steam_idle_was_on, steam_idle_now)
            await self._sync_dimmer_module(dimmer_was_on, dimmer_now)

    def _module_sync_finished(self, task: "asyncio.Task[None]") -> None:
        self._module_sync_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Module sync after a settings change failed", exc_info=task.exception())

    async def _cancel_module_syncs(self) -> None:
        """Shutdown: cancel the syncs still running and wait for them to end."""
        pending = list(self._module_sync_tasks)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    async def handle_post_settings(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            if "priority_games" in data:
                norm_p = [normalize_priority_entry(g) for g in data["priority_games"]]
                seen = set()
                data["priority_games"] = [g for g in norm_p if not (g in seen or seen.add(g))]
            if "excluded_games" in data:
                data["excluded_games"] = [normalize_game_name(g) for g in data["excluded_games"]]
            apply_disabled_tabs(data)
            if "update_channel" in data and data["update_channel"] not in UPDATE_CHANNELS:
                data["update_channel"] = "stable"
            if "farm_schedule" in data:
                data["farm_schedule"] = farm_schedule.normalize(data["farm_schedule"])
            reward_campaigns.drop_invalid_setting(data)
            health_watch.normalize_settings(data)
            steam_idle_was_on = tab_enabled(self.settings, "steamidle")
            dimmer_was_on = tab_enabled(self.settings, "dimmer")
            before = {key: copy.deepcopy(self.settings.get(key)) for key in data}
            apply_change(self.settings, lambda current: current.update(data), self.save_settings)
            for line in settings_change_lines(before, data):
                logger.info("Setting changed: %s", line)
            reward_campaigns.apply_setting(STATE_BRIDGE, self.settings, getattr(self, "twitch_client", None))
            try:
                apply_reward_auto_queue(self)
            except Exception as exc:  # the settings are saved already: a failing auto-queue must not turn the POST into an error
                logger.error("Reward auto-queue failed after saving the settings: %s", exc, exc_info=True)
            self._schedule_module_sync(steam_idle_was_on, dimmer_was_on)
            if "language" in data:
                self.apply_engine_language()
            n_games = len(self.settings.get("priority_games", []))
            mode_val = self.settings.get("priority_mode", 0)
            mode_label = "Приоритет + любые активные" if mode_val == 1 else ("Только приоритетные" if mode_val == 0 else "Редкие дропы")
            STATE_BRIDGE.add_log("INFO", f"Настройки обновлены: {n_games} игр в приоритете ({mode_label})")
            logger.info(f"Settings updated: {n_games} priority games, mode={mode_val}")

            return web.json_response({"status": "ok", "settings": self.settings})
        except Exception as e:
            logger.error("Error saving settings: %s", e, exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=400)

    async def handle_claim(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            drop_id = data.get("drop_id")
            logger.info(f"Manual claim triggered for: {drop_id}")
            claimed_any = False
            claim_error = ""
            if self.twitch_client:
                for campaign in list(self.twitch_client.inventory):
                    for drop in list(campaign.timed_drops.values()):
                        is_target = (drop.id == drop_id) if drop_id else (drop.current_minutes >= drop.required_minutes)
                        if is_target and not drop.is_claimed:
                            logger.info(f"Processing manual claim for drop '{drop.name}' ({drop.id})...")
                            if drop.claim_id is None:
                                await drop.generate_claim()
                            res = await drop.claim()
                            if not res:
                                logger.warning(f"Twitch rejected the manual claim for drop '{drop.name}' ({drop.id}); not marked as claimed.")
                                claim_error = f"Twitch rejected the claim for '{drop.name}'"
                                break
                            claimed_any = True
                            break
                    if claimed_any or claim_error:
                        break
                # Trigger state update to move to next priority game immediately
                self.twitch_client.change_state(State.GAMES_UPDATE)
            body = {"status": "claimed", "success": claimed_any}
            if claim_error:
                body["message"] = claim_error
            return web.json_response(body)
        except Exception as e:
            logger.error(f"Error handling claim: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_toggle_daemon(self, request: web.Request) -> web.Response:
        self.force_paused = not self.force_paused
        return web.json_response({"force_paused": self.force_paused})

    async def handle_shutdown(self, request: web.Request) -> web.Response:
        logger.info("Shutdown requested via API.")
        set_sleep_guard(False)
        self.is_running = False
        if self.twitch_client:
            self.twitch_client.close()
        self._stop_task = asyncio.create_task(self._delayed_stop())  # keep a reference so it cannot be collected
        return web.json_response({"status": "shutting_down"})

    async def handle_restart(self, request: web.Request) -> web.Response:
        logger.info("Restart requested via API.")
        set_sleep_guard(False)
        self.is_running = False
        if self.twitch_client:
            self.twitch_client.close()
        self._stop_task = asyncio.create_task(self._delayed_stop())  # keep a reference so it cannot be collected
        return web.json_response({"status": "restarting"})

    async def _delayed_stop(self):
        await self._cancel_module_syncs()
        # Stop the Node giveaways tree first, otherwise it outlives the service.
        try:
            await asyncio.wait_for(self.giveaways.abort_claim(), timeout=2.5)
        except Exception as e:
            logger.warning(f"Could not abort giveaways process on shutdown: {e}")
        try:  # closes the steam-idle queue first, then waits for an unlock call in flight (never kills it)
            await asyncio.wait_for(self.steam_idle.shutdown(), timeout=STEAM_IDLE_SHUTDOWN_BUDGET)
        except Exception as e:
            logger.warning(f"Steam idle did not shut down cleanly: {e!r}")
        await self._shutdown_crashed_client(self.twitch_client)  # saves cookies and closes the session; logs its own errors
        await asyncio.sleep(0.5)
        sys.exit(0)

    async def handle_get_autostart(self, request: web.Request) -> web.Response:
        enabled, cmd = get_autostart_status()
        return web.json_response({"enabled": enabled, "command": cmd})

    async def handle_post_autostart(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            enable = bool(data.get("enabled", False))
            success = set_autostart_status(enable)
            enabled, cmd = get_autostart_status()
            return web.json_response({"status": "ok" if success else "error", "enabled": enabled, "command": cmd})
        except Exception as e:
            logger.error(f"Error updating autostart: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_get_diagnostic_report(self, request: web.Request) -> web.Response:
        report = generate_sanitized_diagnostic_report(self.settings, self.hardware_state)
        return web.Response(text=report, content_type="text/plain", charset="utf-8")

    async def handle_clipboard_copy(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            text = str(data.get("text", ""))
            if not text:
                return web.json_response({"status": "error", "message": "Текст не передан"}, status=400)
            if TEST_MODE:
                # Sandboxed test service: validate the input but leave the user's clipboard alone.
                return web.json_response({"status": "ok", "message": "Тестовый режим: буфер обмена не изменён"})

            def copy_to_windows_clipboard() -> bool:
                # 1. Try native clip.exe (standard Windows utility)
                try:
                    p = subprocess.Popen(["clip.exe"], stdin=subprocess.PIPE)
                    try:
                        p.communicate(input=text.encode("utf-16le"), timeout=3)
                    except subprocess.TimeoutExpired:
                        logger.warning("clip.exe did not finish in 3 s, killing it")
                        p.kill()
                        p.communicate()
                        raise
                    if p.returncode == 0:
                        return True
                except Exception as exc:
                    logger.debug("clip.exe copy attempt failed: %s", exc)
                # 2. Try PowerShell Set-Clipboard
                try:
                    res = subprocess.run(
                        ["powershell", "-NoProfile", "-STA", "-Command", "$input | Set-Clipboard"],
                        input=text,
                        text=True,
                        timeout=5
                    )
                    if res.returncode == 0:
                        return True
                except Exception as exc:
                    logger.debug("PowerShell Set-Clipboard copy attempt failed: %s", exc)
                return False

            success = await asyncio.to_thread(copy_to_windows_clipboard)
            if success:
                return web.json_response({"status": "ok", "message": "Скопировано в буфер обмена Windows"})
            return web.json_response({"status": "error", "message": "Не удалось записать в буфер обмена"}, status=500)
        except Exception as e:
            logger.error(f"Error copying to clipboard: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_check_updates(self, request: web.Request) -> web.Response:
        try:
            force = request.query.get("force", "0") in ("1", "true")
            res = await asyncio.to_thread(UPDATER.check_for_updates, force=force)
            return web.json_response(res)
        except Exception as e:
            logger.warning(f"Failed to check for updates (network or timeout): {e}")
            return web.json_response({
                "has_update": False,
                "update_available": False,
                "local_version": APP_VERSION,
                "remote_version": APP_VERSION,
                "current_version": APP_VERSION,
                "latest_version": APP_VERSION,
                "error": str(e)
            })

    async def handle_apply_update(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            requested = str(data.get("download_url", "")).strip()
            if requested and not is_trusted_release_url(requested):
                logger.warning(f"Update refused, foreign address: {requested}")
                return web.json_response({"status": "error", "message": "Некорректная ссылка на скачивание обновления."}, status=400)
            # The page only asks for the update: what gets installed comes from the release metadata
            info = await asyncio.to_thread(UPDATER.check_for_updates)
            url, asset_api_url = info.get("download_url"), info.get("asset_api_url") or None
            if not info.get("update_available") or not url:
                return web.json_response({"status": "error", "message": "Нет доступного обновления."}, status=409)
            if requested and requested not in (url, asset_api_url):
                return web.json_response({"status": "error", "message": "Сведения об обновлении устарели, проверьте обновления ещё раз."}, status=409)
            success, message = await asyncio.to_thread(UPDATER.apply_update_from_url, url, asset_api_url)
            return web.json_response({"status": "ok" if success else "error", "message": message})
        except Exception as e:
            logger.error(f"Error applying update: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_get_update_status(self, request: web.Request) -> web.Response:
        return web.json_response(UPDATER.get_status())

    async def handle_force_farm(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            game = (data.get("game") or "").strip()
            if not game:
                return web.json_response({"status": "error", "message": "Game name is required"}, status=400)
            if reward_watch.is_reward_key(game):
                problem = reward_campaigns.force_problem(STATE_BRIDGE, self.settings, reward_watch.reward_id(game))
                if problem:
                    return web.json_response({"status": "error", "message": problem}, status=400)
            logger.info(f"API Force Farm: Requesting manual farm override for '{game}'")
            STATE_BRIDGE.forced_game = game
            if self.twitch_client:
                if hasattr(self.twitch_client, "set_forced_game"):
                    self.twitch_client.set_forced_game(game)
                else:
                    self.twitch_client.forced_game = game
                    if hasattr(self.twitch_client, "stop_watching"):
                        self.twitch_client.stop_watching()
                    self.twitch_client.change_state(State.GAMES_UPDATE)
            await self.broadcast_ws()
            return web.json_response({"status": "ok", "forced_game": game})
        except Exception as e:
            logger.error(f"Error forcing farm for game: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_cancel_force_farm(self, request: web.Request) -> web.Response:
        try:
            logger.info("API Cancel Force Farm: Reverting manual farm override back to auto priority queue")
            STATE_BRIDGE.forced_game = None
            if self.twitch_client:
                if hasattr(self.twitch_client, "clear_forced_game"):
                    self.twitch_client.clear_forced_game()
                else:
                    self.twitch_client.forced_game = None
                    if hasattr(self.twitch_client, "stop_watching"):
                        self.twitch_client.stop_watching()
                    self.twitch_client.change_state(State.GAMES_UPDATE)
            await self.broadcast_ws()
            return web.json_response({"status": "ok", "forced_game": None})
        except Exception as e:
            logger.error(f"Error cancelling force farm: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_switch_streamer(self, request: web.Request) -> web.Response:
        try:
            body = {}
            with suppress(Exception):
                body = await request.json()
            skip_game = body.get("skip_game", False) if isinstance(body, dict) else False

            if self.twitch_client:
                channel_holder = getattr(self.twitch_client, "watching_channel", None)
                cur_channel = channel_holder.get_with_default(None) if (channel_holder and hasattr(channel_holder, "get_with_default")) else None
                cur_game = cur_channel.game.name if (cur_channel and getattr(cur_channel, "game", None)) else None
                if not cur_game and STATE_BRIDGE.active_drop:
                    cur_game = STATE_BRIDGE.active_drop.get("game")
                if skip_game and cur_game and hasattr(self.twitch_client, "game_cooldowns"):
                    self.twitch_client.game_cooldowns[cur_game] = time.time() + 1800.0
                    logger.info(f"API Switch Streamer: Put '{cur_game}' on 30m cooldown to force rotation to next game.")
                if cur_channel and hasattr(self.twitch_client, "streamer_cooldowns"):
                    self.twitch_client.streamer_cooldowns[cur_channel.id] = time.time() + 900.0
                    logger.info(f"API Switch Streamer: Streamer {cur_channel.name} placed on 15m cooldown.")
                if hasattr(self.twitch_client, "stop_watching"):
                    self.twitch_client.stop_watching()
                self.twitch_client.change_state(State.CHANNEL_SWITCH if not skip_game else State.GAMES_UPDATE)
            return web.json_response({"status": "switched"})
        except Exception as e:
            logger.error("Error switching streamer: %s", e, exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_logout(self, request: web.Request) -> web.Response:
        logger.info("[AUTH] Пользователь запросил выход / смену аккаунта Twitch.")
        try:
            failures: list[str] = []
            jar_cleared = True
            # 1. Stop watching and drop the session: the token leaves memory, the in-memory cookie jar is emptied and the
            #    jar file removed, so the restart below cannot save or reload the old account
            if self.twitch_client:
                if hasattr(self.twitch_client, "stop_watching"):
                    self.twitch_client.stop_watching()
                # The session's jar is emptied first and on its own: if invalidate() raises before it gets there, the restart's
                # shutdown would save the old account back into the cookie file
                session = getattr(self.twitch_client, "_session", None)
                if session is not None:
                    try:
                        session.cookie_jar.clear()
                    except Exception as exc:
                        logger.error("Logout: could not empty the cookie jar: %s", exc, exc_info=True)
                        failures.append(f"cookie jar: {exc}")
                        jar_cleared = False
                auth_state = getattr(self.twitch_client, "_auth_state", None)
                if auth_state is not None:
                    try:
                        auth_state.invalidate(delete_cookies=True)
                    except Exception as exc:
                        logger.error("Logout: could not invalidate the session: %s", exc, exc_info=True)
                        failures.append(f"session: {exc}")

            # 2. The engine's own cookie file (and the copies next to the code); the working directory plays no part
            code_dir = Path(__file__).resolve().parent
            #    and the updater's copy of the cookies in .backup_state
            for c_path in dict.fromkeys([COOKIES_PATH, code_dir / "cookies.jar", code_dir.parent / "cookies.jar",
                                         PROJECT_DIR / ".backup_state" / "cookies.jar"]):
                try:
                    c_path.unlink(missing_ok=True)
                except Exception as exc:
                    logger.error("Logout: could not delete %s: %s", c_path, exc, exc_info=True)
                    failures.append(f"{c_path.name}: {exc}")

            if failures:
                # The old account would be restored from the file: say so instead of reporting a sign-out that did not happen
                # (not while the old jar is still in memory: the restart's shutdown would write it to the file)
                if jar_cleared and self.twitch_client and hasattr(self.twitch_client, "change_state"):
                    self.twitch_client.change_state(State.RESTART)
                return web.json_response({"success": False, "error": "Не удалось полностью выйти из аккаунта Twitch: " + "; ".join(failures)}, status=500)

            # 3. Reset STATE_BRIDGE
            STATE_BRIDGE.user_id = ""
            STATE_BRIDGE.username = ""
            STATE_BRIDGE.status_text = "Требуется авторизация Twitch"
            STATE_BRIDGE.active_drop = None
            STATE_BRIDGE.watching_channel = None
            STATE_BRIDGE.available_channels = []
            STATE_BRIDGE.watchdog_status = "Ожидание авторизации"

            # 4. Trigger reload/restart of client loop to enter OAuth login flow
            if self.twitch_client and hasattr(self.twitch_client, "change_state"):
                self.twitch_client.change_state(State.RESTART)

            await self.broadcast_ws()
            reply: dict[str, Any] = {"success": True, "message": "Успешный выход из аккаунта Twitch"}
            if any((PROJECT_DIR / "data" / "backups").glob("sentinel_profile_backup_*.zip")):
                # The user's own files: not deleted here, but they can still hold the old account's cookies
                reply["note"] = "В data/backups остались резервные копии профиля: в них могут быть cookies прежнего аккаунта. Удалите их вручную, если они не нужны."
            return web.json_response(reply)
        except Exception as e:
            logger.error("Error during logout: %s", e, exc_info=True)
            return web.json_response({"success": False, "error": str(e)}, status=500)

    async def handle_android_token(self, request: web.Request) -> web.Response:
        """The host's twitch.tv sign-in window hands over its token: check it, store it, restart the client with the android login."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        token = body.get("token") if isinstance(body, dict) else None
        if not isinstance(token, str):
            return web.json_response({"success": False, "error": "Нет токена входа"}, status=400)
        lock = getattr(self, "_android_login_lock", None)
        if lock is None:
            lock = self._android_login_lock = asyncio.Lock()
        async with lock:
            session = getattr(self.twitch_client, "_session", None)
            live_jar = session.cookie_jar if session is not None and not session.closed else aiohttp.CookieJar()
            proxy = getattr(getattr(self.twitch_client, "settings", None), "proxy", None) or None
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as http:
                    if proxy:
                        info = await sign_in_with_token(token, http, live_jar, COOKIES_PATH, proxy=proxy)
                    else:
                        info = await sign_in_with_token(token, http, live_jar, COOKIES_PATH)
            except TokenRejected as err:
                logger.warning("[AUTH] Вход через окно Twitch отклонён: %s", err)
                return web.json_response({"success": False, "error": str(err)}, status=400)
            except TokenCheckFailed as err:
                logger.warning("[AUTH] Токен входа не удалось проверить: %s", err)
                return web.json_response({"success": False, "error": str(err)}, status=502)
            except CookieSaveFailed as err:
                logger.error("[AUTH] Вход через окно Twitch не сохранён: %s", err)
                return web.json_response({"success": False, "error": str(err)}, status=500)
            STATE_BRIDGE.user_id = ""
            STATE_BRIDGE.username = ""
            STATE_BRIDGE.oauth_code = None
            STATE_BRIDGE.oauth_uri = None
            STATE_BRIDGE.status_text = "Вход через окно Twitch выполнен, загрузка кампаний"
            STATE_BRIDGE.active_drop = None
            STATE_BRIDGE.watching_channel = None
            STATE_BRIDGE.available_channels = []
            if self.twitch_client and hasattr(self.twitch_client, "change_state"):
                if hasattr(self.twitch_client, "stop_watching"):
                    self.twitch_client.stop_watching()
                self.twitch_client.change_state(State.RESTART)  # a waiting device code ends too: twitch.py checks for RESTART
            await self.broadcast_ws()
            return web.json_response({"success": True, "login": info["login"]})

    async def handle_backup_profile(self, request: web.Request) -> web.Response:
        try:
            backup_dir = BACKUP_DIR
            backup_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            zip_filename = f"sentinel_profile_backup_{ts}.zip"
            zip_path = backup_dir / zip_filename
            missing = await asyncio.to_thread(write_backup, zip_path, profile_entries(PROJECT_DIR, SETTINGS_PATH, COOKIES_PATH))
            if missing:
                logger.error(f"Profile backup is incomplete, missing: {missing}")
                return web.json_response({
                    "status": "partial",
                    "message": "Backup is incomplete",
                    "missing": missing,
                    "filename": zip_filename,
                    "path": str(zip_path)
                })
            logger.info(f"Profile backup created successfully: {zip_path}")
            return web.json_response({
                "status": "ok",
                "message": "Backup created successfully",
                "filename": zip_filename,
                "path": str(zip_path)
            })
        except Exception as e:
            logger.error(f"Error creating backup: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_list_backups(self, request: web.Request) -> web.Response:
        """Profile backups in data/backups, newest first."""
        try:
            items = []
            if BACKUP_DIR.is_dir():
                for p in BACKUP_DIR.glob("*.zip"):
                    st = p.stat()
                    items.append({"name": p.name, "size": st.st_size, "modified": st.st_mtime})
            items.sort(key=lambda i: i["modified"], reverse=True)
            return web.json_response({"status": "ok", "backups": items, "folder": str(BACKUP_DIR)})
        except Exception as e:
            logger.error("Listing profile backups failed: %s", e, exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_restore_backup(self, request: web.Request) -> web.Response:
        """Stages a profile backup to be applied at the next start: {"name": "<file in data/backups>"} or
        {"pick": true} for a file dialog. The current profile is backed up first. The app must restart."""
        try:
            data = await request.json()
            if not isinstance(data, dict):
                return web.json_response({"status": "error", "message": "ожидался объект"}, status=400)
            if data.get("pick"):
                chosen = await asyncio.to_thread(pick_zip_file)
                if not chosen:
                    return web.json_response({"status": "cancelled"})
                zip_path = Path(chosen)
            else:
                name = data.get("name")
                if not isinstance(name, str) or not name or Path(name).name != name or not name.lower().endswith(".zip"):
                    return web.json_response({"status": "error", "message": "неверное имя бэкапа"}, status=400)
                zip_path = BACKUP_DIR / name
            if not zip_path.is_file():
                return web.json_response({"status": "error", "message": f"файл не найден: {zip_path.name}"}, status=404)
            entries = profile_entries(PROJECT_DIR, SETTINGS_PATH, COOKIES_PATH)
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            safety_name = f"sentinel_profile_before_restore_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
            await asyncio.to_thread(write_backup, BACKUP_DIR / safety_name, entries)
            try:
                staged = await asyncio.to_thread(stage_restore, zip_path, entries, RESTORE_PENDING_DIR)
            except BackupError as e:
                logger.warning("Profile restore refused for %s: %s", zip_path, e)
                return web.json_response({"status": "error", "message": str(e), "safety": safety_name}, status=400)
            logger.info("Profile restore staged from %s (%d files); current profile saved as %s", zip_path, len(staged), safety_name)
            STATE_BRIDGE.add_log("INFO", f"Бэкап {zip_path.name} будет восстановлен при перезапуске. Текущий профиль сохранён в {safety_name}.")
            return web.json_response({"status": "ok", "files": staged, "safety": safety_name, "restart_required": True})
        except Exception as e:
            logger.error("Profile restore failed: %s", e, exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_get_webhooks(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "webhooks": WEBHOOKS.public()})

    async def handle_post_webhooks(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            public = await asyncio.to_thread(WEBHOOKS.update, data)
            logger.info("Webhook settings saved: telegram=%s discord=%s", public["telegram"]["enabled"], public["discord"]["enabled"])
            return web.json_response({"status": "ok", "webhooks": public})
        except WebhookError as e:
            return web.json_response({"status": "error", "message": str(e)}, status=400)
        except Exception as e:
            logger.error("Saving webhook settings failed: %s", e, exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_test_webhook(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            await asyncio.to_thread(WEBHOOKS.send_test, str(data.get("channel", "")) if isinstance(data, dict) else "")
            return web.json_response({"status": "ok"})
        except WebhookError as e:
            logger.warning("Webhook test failed: %s", e)
            return web.json_response({"status": "error", "message": str(e)}, status=400)
        except Exception as e:
            logger.error("Webhook test failed: %s", e, exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)
    async def handle_get_rollback(self, request: web.Request) -> web.Response:
        """The update that can be rolled back ({from_version, to_version, created}) or null."""
        from updater import rollback_info
        return web.json_response({"status": "ok", "rollback": await asyncio.to_thread(rollback_info)})

    async def handle_apply_rollback(self, request: web.Request) -> web.Response:
        from updater import apply_rollback
        if UPDATER.get_status().get("is_updating"):
            return web.json_response({"status": "error", "message": "Сейчас устанавливается обновление"}, status=409)
        ok, message = await asyncio.to_thread(apply_rollback)
        if ok:
            UPDATER.forget_cached_check()
            STATE_BRIDGE.add_log("INFO", message)
        return web.json_response({"status": "ok" if ok else "error", "message": message, "restart_required": ok}, status=200 if ok else 400)

    async def handle_reset_settings(self, request: web.Request) -> web.Response:
        try:
            def to_defaults(current):
                # the user's anti-cheat list is a safety list, like a blocklist: a reset keeps it
                keep = copy.deepcopy(current.get(STEAM_IDLE_DENYLIST_KEY, []))
                current.clear()
                current.update(copy.deepcopy(SUPERVISOR_DEFAULTS))
                current[STEAM_IDLE_DENYLIST_KEY] = keep

            steam_idle_was_on = tab_enabled(self.settings, "steamidle")
            dimmer_was_on = tab_enabled(self.settings, "dimmer")
            apply_change(self.settings, to_defaults, self.save_settings)
            self._schedule_module_sync(steam_idle_was_on, dimmer_was_on)
            reward_campaigns.apply_setting(STATE_BRIDGE, self.settings, getattr(self, "twitch_client", None))
            STATE_BRIDGE.add_log("INFO", "Настройки сброшены к заводским значениям. Список исключений античита Steam IDLE сохранён.")
            await self.broadcast_ws()
            return web.json_response({"status": "ok", "settings": self.settings})
        except Exception as e:
            logger.error(f"Error resetting settings: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_scan_games(self, request: web.Request) -> web.Response:
        logger.info("Rescanning local game libraries (Steam, Epic, GOG, Custom folders)...")
        custom_dirs = self.settings.get("game_directories", [])
        installed = await self.scanner.scan_all_async(custom_dirs)
        CAMPAIGNS_FETCHER.refresh_installed_games()
        if self.twitch_client:
            if hasattr(self.twitch_client, "game_cooldowns"):
                self.twitch_client.game_cooldowns.clear()
            if hasattr(self.twitch_client, "streamer_cooldowns"):
                self.twitch_client.streamer_cooldowns.clear()
            if hasattr(self.twitch_client, "game_accumulated_stall"):
                self.twitch_client.game_accumulated_stall.clear()
            if hasattr(self.twitch_client, "change_state"):
                self.twitch_client.change_state(State.INVENTORY_FETCH)
        STATE_BRIDGE.add_log("INFO", f"Библиотеки просканированы: найдено {len(installed)} установленных игр.")
        return web.json_response({
            "status": "rescanned",
            "installed_count": len(installed),
            "games": [g.get("name", "") if isinstance(g, dict) else getattr(g, "name", "") for g in installed]
        })

    async def handle_rescan(self, request: web.Request) -> web.Response:
        return await self.handle_scan_games(request)

    async def handle_ignore_process(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            proc = str(data.get("process") or data.get("process_name") or "").strip()
            if not proc:
                return web.json_response({"status": "error", "message": "Process name is required"}, status=400)
            
            proc_lower = proc.lower()
            # 1. Remove from games_to_pause
            cur_games = self.settings.get("games_to_pause", [])
            self.settings["games_to_pause"] = [g for g in cur_games if g.lower() != proc_lower]
            
            # 2. Add to ignored_processes
            ignored = self.settings.setdefault("ignored_processes", [])
            if proc_lower not in [p.lower() for p in ignored]:
                ignored.append(proc)
            
            # 3. Save settings
            self.save_settings()
            
            # 4. Clear detected game state immediately if it was this process
            if str(self.hardware_state.get("detected_game") or "").lower() == proc_lower:
                self.hardware_state["detected_game"] = None
                self.hardware_state["is_gaming"] = False
                on_battery = self.hardware_state.get("on_battery", False)
                self.hardware_state["is_paused"] = self.force_paused or (on_battery and self.settings.get("pause_on_battery", True)) or bool(self.hardware_state.get("schedule_paused"))
                if self.twitch_client and not self.hardware_state["is_paused"]:
                    self.twitch_client.sentinel_paused = False
                    logger.info(f"Hardware Guard: Process '{proc}' ignored by user. Resumed farming.")
            
            # 5. Broadcast updated state
            await self.broadcast_ws()
            STATE_BRIDGE.add_log("INFO", f"Процесс {proc} добавлен в список исключений Hardware Guard.")
            return web.json_response({"status": "ok", "ignored": proc, "games_to_pause": self.settings["games_to_pause"]})
        except Exception as e:
            logger.error(f"Error ignoring process: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_clear_installed_games(self, request: web.Request) -> web.Response:
        try:
            if hasattr(self.scanner, "clear_cache"):
                self.scanner.clear_cache()
            else:
                cache_file = PROJECT_DIR / "data" / "installed_games.json"
                if cache_file.exists():
                    cache_file.write_text("[]", encoding="utf-8")
            
            CAMPAIGNS_FETCHER.refresh_installed_games()
            STATE_BRIDGE.add_log("INFO", "Список установленных игр очищен.")
            await self.broadcast_ws()
            return web.json_response({"status": "ok", "cleared": True, "installed_count": 0})
        except Exception as e:
            logger.error(f"Error clearing installed games: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_remove_installed_game(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            game_id = str(data.get("id") or data.get("game_id") or "").strip()
            name = str(data.get("name") or data.get("game") or "").strip()
            if not game_id and not name:
                return web.json_response({"status": "error", "message": "id or name required"}, status=400)
            if hasattr(self.scanner, "remove_installed_game"):
                self.scanner.remove_installed_game(game_id, name)
            CAMPAIGNS_FETCHER.refresh_installed_games()
            STATE_BRIDGE.add_log("INFO", f"Игра '{name or game_id}' удалена из списка установленных.")
            await self.broadcast_ws()
            return web.json_response({"status": "ok", "removed": name or game_id})
        except Exception as e:
            logger.error(f"Error removing installed game: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_get_ignored_games(self, request: web.Request) -> web.Response:
        ignored = list(self.scanner.load_ignored_games()) if hasattr(self.scanner, "load_ignored_games") else []
        return web.json_response({"status": "ok", "ignored_games": sorted(ignored)})

    async def handle_restore_installed_game(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            game_id = str(data.get("id") or data.get("game_id") or "").strip()
            name = str(data.get("name") or data.get("game") or "").strip()
            if not game_id and not name:
                return web.json_response({"status": "error", "message": "id or name required"}, status=400)
            if hasattr(self.scanner, "unignore_game"):
                self.scanner.unignore_game(game_id, name)
            custom_dirs = self.settings.get("game_directories", [])
            await self.scanner.scan_all_async(custom_dirs)
            CAMPAIGNS_FETCHER.refresh_installed_games()
            STATE_BRIDGE.add_log("INFO", f"Игра '{name or game_id}' восстановлена на полку.")
            await self.broadcast_ws()
            return web.json_response({"status": "ok", "restored": name or game_id})
        except Exception as e:
            logger.error(f"Error restoring installed game: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_sync(self, request: web.Request) -> web.Response:
        logger.info(_("sentinel", "sync_started"))
        try:
            CAMPAIGNS_FETCHER.refresh_installed_games()  # rebuilds the catalog once; the metrics below reuse it
            res = await asyncio.to_thread(CAMPAIGNS_FETCHER.sync_active_drops, False)
            await self.broadcast_ws()
            active_count = res.get("active_drops_count", 0)
            total_cat = res.get("total_catalog", 0)
            STATE_BRIDGE.add_log("INFO", f"Раздачи Twitch синхронизированы: {active_count} активных кампаний онлайн.")
            return web.json_response({
                "status": "ok",
                "synced": True,
                "active_drops_count": active_count,
                "total_catalog": total_cat,
                "message": f"Синхронизировано {active_count} действующих раздач Twitch",
            })
        except Exception as e:
            logger.error(f"Error syncing campaigns: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_get_game_directories(self, request: web.Request) -> web.Response:
        dirs = self.settings.get("game_directories", [])
        return web.json_response({"status": "ok", "directories": dirs})

    async def handle_add_game_directory(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            folder_path = str(data.get("path", "")).strip()
            if not folder_path:
                return web.json_response({"status": "error", "message": "Path is empty"}, status=400)
            if is_network_path(folder_path):
                return web.json_response({"status": "error", "message": "Network paths are not supported"}, status=400)
            p = Path(folder_path)
            if not p.exists() or not p.is_dir():
                return web.json_response({"status": "error", "message": f"Directory not found: {folder_path}"}, status=400)
            dirs = list(self.settings.get("game_directories", []))
            norm_path = str(p.resolve())
            if norm_path not in dirs:
                dirs.append(norm_path)
                apply_change(self.settings, lambda current: current.__setitem__("game_directories", list(dirs)), self.save_settings)
                logger.info(f"Added custom game directory: {norm_path}")
            installed = await self.scanner.scan_all_async(dirs)
            CAMPAIGNS_FETCHER.refresh_installed_games()
            STATE_BRIDGE.add_log("INFO", f"Добавлена папка с играми: {norm_path} (всего игр: {len(installed)})")
            return web.json_response({"status": "ok", "directories": dirs, "installed_count": len(installed)})
        except Exception as e:
            logger.error(f"Error adding game directory: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_remove_game_directory(self, request: web.Request) -> web.Response:
        try:
            data = await request.json()
            folder_path = str(data.get("path", "")).strip()
            dirs = list(self.settings.get("game_directories", []))
            dirs = [d for d in dirs if d.lower() != folder_path.lower()]
            apply_change(self.settings, lambda current: current.__setitem__("game_directories", list(dirs)), self.save_settings)
            logger.info(f"Removed custom game directory: {folder_path}")
            installed = await self.scanner.scan_all_async(dirs)
            CAMPAIGNS_FETCHER.refresh_installed_games()
            STATE_BRIDGE.add_log("INFO", f"Удалена папка: {folder_path} (осталось игр: {len(installed)})")
            return web.json_response({"status": "ok", "directories": dirs, "installed_count": len(installed)})
        except Exception as e:
            logger.error(f"Error removing game directory: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_browse_folder(self, request: web.Request) -> web.Response:
        try:
            def show_picker_sync():
                ps_script = (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
                    "$f.Description = 'Выберите папку с играми для Hell Harvest'; "
                    "$f.ShowNewFolderButton = $false; "
                    "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.SelectedPath }"
                )
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                    capture_output=True,
                    text=True,
                    timeout=60
                )
                return res.stdout.strip()

            selected_path = await asyncio.to_thread(show_picker_sync)
            if selected_path and Path(selected_path).is_dir():
                return web.json_response({"status": "ok", "path": selected_path})
            return web.json_response({"status": "cancelled", "path": ""})
        except Exception as e:
            logger.error(f"Error browsing folder: {e}", exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_open_vault(self, request: web.Request) -> web.Response:
        try:
            if not TROPHIES_FILE.exists():
                with open(TROPHIES_FILE, "w", encoding="utf-8") as f:
                    f.write("# 🏆 Журнал Трофеев Hell Harvest\n\n| Дата и Время | Игра | Награда (Дроп) | Кампания | Статус |\n| :--- | :--- | :--- | :--- | :--- |\n")
            os.startfile(str(TROPHIES_FILE))
            return web.json_response({"status": "opened"})
        except Exception as e:
            logger.error("Error opening trophies file: %s", e, exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_clear_trophies(self, request: web.Request) -> web.Response:
        try:
            clean_header = (
                "# 🏆 Журнал Трофеев Hell Harvest\n\n"
                "| Дата и Время | Игра | Награда (Дроп) | Кампания | Статус |\n"
                "| :--- | :--- | :--- | :--- | :--- |\n"
            )
            with open(TROPHIES_FILE, "w", encoding="utf-8") as f:
                f.write(clean_header)
            STATE_BRIDGE.drops_claimed_session = 0
            STATE_BRIDGE.add_log("INFO", "Журнал трофеев очищен.")
            await self.broadcast_ws()
            return web.json_response({"status": "ok", "cleared": True})
        except Exception as e:
            logger.error("Error clearing trophies: %s", e, exc_info=True)
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_giveaways_state(self, request: web.Request) -> web.Response:
        force = request.query.get("force_refresh", "0") in ("1", "true")
        state = await self.giveaways.get_state(force_refresh=force)
        return web.json_response(state)

    async def handle_giveaways_claim(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            body = {}
        stores = body.get("stores")
        headless = body.get("headless", True)
        res = await self.giveaways.start_claim(stores=stores, headless=headless)
        return web.json_response(res)

    async def handle_giveaways_abort(self, request: web.Request) -> web.Response:
        res = await self.giveaways.abort_claim()
        return web.json_response(res)

    async def handle_giveaways_toggle_scheduler(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            body = {}
        enable = body.get("enable")
        sched = await self.giveaways.toggle_scheduler(enable=enable)
        return web.json_response({"status": "ok", "scheduler": sched})

    async def handle_giveaways_scheduler_days(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            body = {}
        days = body.get("days", [])
        sched = await self.giveaways.update_scheduler_days(days=days)
        return web.json_response({"status": "ok", "scheduler": sched})

    async def handle_giveaways_auth(self, request: web.Request) -> web.Response:
        store = request.match_info.get("store", "epic")
        res = await self.giveaways.start_auth(store=store, switch_account=request.query.get("switch") == "1")
        return web.json_response(res)

    async def handle_giveaways_readiness(self, request: web.Request) -> web.Response:
        return web.json_response(await check_giveaways_readiness(self.giveaways, full=request.query.get("quick") != "1"))

    async def handle_giveaways_install_engine(self, request: web.Request) -> web.Response:
        return web.json_response(await self.giveaways.install_engine())

    async def handle_giveaways_browser(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            body = None
        browser = parse_browser(body.get("browser")) if isinstance(body, dict) else None
        if browser is None:
            raise web.HTTPBadRequest(
                text=json.dumps({"detail": f"Неизвестный браузер. Допустимые значения: {', '.join(BROWSER_CHOICES)}."}, ensure_ascii=False),
                content_type="application/json",
            )

        def write() -> None:
            apply_change(self.settings, lambda current: current.__setitem__("giveaways_browser", browser), self.save_settings)

        try:
            res = await self.giveaways.change_browser(browser, write)
        except web.HTTPException:
            raise
        except Exception as e:
            logger.error("Could not save the giveaways browser: %s", e, exc_info=True)
            raise web.HTTPInternalServerError(
                text=json.dumps({"detail": "Не удалось сохранить выбор браузера. Подробности в журнале приложения."}, ensure_ascii=False),
                content_type="application/json",
            )
        logger.info(f"Giveaways browser set to {browser}")
        return web.json_response(res)

    async def handle_giveaways_stream(self, request: web.Request) -> web.StreamResponse:
        return await self.giveaways.handle_stream(request)

    async def handle_dimmer_state(self, request: web.Request) -> web.Response:
        state = self.dimmer.get_state()
        return web.json_response({"status": "ok", "state": state, **state})

    async def handle_dimmer_brightness(self, request: web.Request) -> web.Response:
        if not self.dimmer.enabled():
            return _dimmer_off_response()
        try:
            body = await request.json()
        except Exception:
            body = {}
        monitor_id = body.get("monitorId") or body.get("monitor_id")
        if not monitor_id and ("monitor_index" in body or "monitorIndex" in body):
            idx = body.get("monitor_index") if "monitor_index" in body else body.get("monitorIndex")
            if idx is not None:
                try:
                    i = int(idx)
                    if 0 <= i < len(self.dimmer._monitors):
                        monitor_id = self.dimmer._monitors[i].get("id")
                    else:
                        monitor_id = str(i)
                except (ValueError, TypeError):
                    pass
        if not monitor_id:
            monitor_id = "master"
        level = body.get("level") if body.get("level") is not None else body.get("brightness", 80)
        level = int(level)
        state = await self.dimmer.set_brightness(monitor_id, level)
        return web.json_response({"status": "ok", "state": state, **state})

    async def handle_dimmer_blackout(self, request: web.Request) -> web.Response:
        if not self.dimmer.enabled():
            return _dimmer_off_response()
        try:
            body = await request.json()
        except Exception:
            body = {}
        if "enabled" in body:
            enabled = bool(body.get("enabled"))
        elif "blackout" in body:
            enabled = bool(body.get("blackout"))
        else:
            enabled = True
        solo_index = body.get("soloIndex") if "soloIndex" in body else body.get("solo_index")
        if solo_index is not None:
            try:
                solo_index = int(solo_index)
            except (ValueError, TypeError):
                solo_index = None
        state = await self.dimmer.set_blackout(enabled, solo_index)
        return web.json_response({"status": "ok", "state": state, **state})

    async def handle_dimmer_timer(self, request: web.Request) -> web.Response:
        if not self.dimmer.enabled():
            return _dimmer_off_response()
        try:
            body = await request.json()
        except Exception:
            body = {}
        minutes = int(body.get("minutes", 0))
        state = await self.dimmer.set_timer(minutes)
        return web.json_response({"status": "ok", "state": state, **state})

    async def handle_dimmer_ultradark(self, request: web.Request) -> web.Response:
        if not self.dimmer.enabled():
            return _dimmer_off_response()
        try:
            body = await request.json()
        except Exception:
            body = {}
        enabled = bool(body.get("enabled", False))
        tint = body.get("tint")
        state = await self.dimmer.set_ultra_dark(enabled, tint)
        return web.json_response({"status": "ok", "state": state, **state})

    async def handle_dimmer_mute(self, request: web.Request) -> web.Response:
        if not self.dimmer.enabled():
            return _dimmer_off_response()
        try:
            body = await request.json()
        except Exception:
            body = {}
        enabled = bool(body.get("enabled", False))
        state = await self.dimmer.set_mute_audio(enabled)
        return web.json_response({"status": "ok", "state": state, **state})

    async def handle_dimmer_save_baseline(self, request: web.Request) -> web.Response:
        if not self.dimmer.enabled():
            return _dimmer_off_response()
        state = await self.dimmer.save_baseline()
        return web.json_response({"status": "ok", "state": state, **state})

    async def handle_dimmer_restore_baseline(self, request: web.Request) -> web.Response:
        if not self.dimmer.enabled():
            return _dimmer_off_response()
        state = await self.dimmer.restore_baseline()
        return web.json_response({"status": "ok", "state": state, **state})

    async def _on_app_shutdown(self, app):
        logger.info("Cleaning up Giveaways processes on shutdown...")
        await self._cancel_module_syncs()
        await self.giveaways.abort_claim()
        await self.steam_idle.shutdown()

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.ws_clients.add(ws)
        try:
            async for msg in ws:
                pass
        finally:
            self.ws_clients.discard(ws)  # broadcast_ws may have dropped it already
        return ws

    async def broadcast_ws(self):
        if not self.ws_clients:
            return
        state = await self.get_full_state()
        data = json.dumps(state)
        for ws in list(self.ws_clients):
            try:
                await asyncio.wait_for(ws.send_str(data), 2)
            except Exception as exc:  # TimeoutError: a stuck client must not stall every broadcast
                self.ws_clients.discard(ws)
                logger.debug("WebSocket client dropped: %r", exc)
                try:  # closed, not just forgotten: the page reconnects instead of polling HTTP forever on an open but dead socket
                    await asyncio.wait_for(ws.close(), 1)
                except Exception as close_exc:
                    logger.debug("WebSocket close after drop failed: %r", close_exc)

    # Background Hardware Guard loop
    @staticmethod
    def _inspect_hardware_sync():
        procs = set()
        for p in psutil.process_iter(['name']):
            try:
                name = p.name()
                if name:
                    procs.add(name.lower())
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        bat = psutil.sensors_battery()
        bat_on = bat is not None and not bat.power_plugged
        cpu = psutil.cpu_percent()
        return procs, bat_on, cpu

    # Background Hardware Guard loop
    async def hardware_guard_loop(self):
        logger.info("Hardware Guard loop activated (138 games detection & Battery Eco).")
        while self.is_running:
            try:
                # 1. Non-blocking hardware and gaming process inspection
                running_procs, on_battery, cpu_pct = await asyncio.to_thread(self._inspect_hardware_sync)
                detected_game = None
                ignored = set(p.lower() for p in self.settings.get("ignored_processes", []))
                for game_exe in self.settings.get("games_to_pause", DEFAULT_GAMES_PROCESSES):
                    if not game_exe:
                        continue
                    exe_lower = game_exe.lower()
                    if exe_lower in ignored or exe_lower in SYSTEM_NON_GAME_EXES:
                        continue
                    if exe_lower in running_procs:
                        detected_game = game_exe
                        break

                is_gaming = detected_game is not None
                schedule = farm_schedule.normalize(self.settings.get("farm_schedule"))
                local_now = datetime.now()
                outside_schedule = not farm_schedule.in_window(schedule, local_now)
                schedule_next = farm_schedule.next_change(schedule, local_now)
                try:  # any detected game suspends Steam IDLE, even with pause_on_gaming off: a held game blocks launching it
                    self.steam_idle.set_suspended(is_gaming)
                except Exception:
                    logger.error("Steam IDLE suspend hook failed", exc_info=True)

                self.hardware_state.update({
                    "is_gaming": is_gaming,
                    "detected_game": detected_game,
                    "on_battery": on_battery,
                    "cpu_percent": round(cpu_pct),
                    "is_paused": self.force_paused or (is_gaming and self.settings.get("pause_on_gaming", True)) or (on_battery and self.settings.get("pause_on_battery", True)) or outside_schedule,
                    "schedule_paused": outside_schedule,
                    "schedule_next": schedule_next.isoformat(timespec="minutes") if schedule_next else None,
                })

                # Pause/Resume twitch client if active
                if self.twitch_client:
                    should_pause = self.hardware_state["is_paused"]
                    if should_pause != getattr(self.twitch_client, "sentinel_paused", False):
                        self.twitch_client.sentinel_paused = should_pause
                        if should_pause:
                            if detected_game and self.settings.get("pause_on_gaming", True):
                                reason, toast = detected_game, f"Пауза: обнаружена игра {detected_game}"
                            elif outside_schedule:
                                resume = f" Фарм продолжится в {schedule_next.strftime('%H:%M')}." if schedule_next else ""
                                reason, toast = "Schedule", f"Пауза по расписанию фарма.{resume}"
                            elif self.force_paused:
                                reason, toast = "User", None
                            else:
                                reason, toast = "Battery", "Пауза: ноутбук работает от батареи"
                            logger.info(f"Hardware Guard: Paused farming (Reason: {reason})")
                            if toast and self.settings.get("native_toasts", True):
                                send_windows_toast("Hell Harvest", toast)
                        else:
                            logger.info("Hardware Guard: Resumed farming.")

                # Sleep Guard: Keep Windows awake while actively farming
                is_actively_farming = (
                    self.twitch_client is not None
                    and not self.hardware_state.get("is_paused", False)
                    and STATE_BRIDGE.active_drop is not None
                )
                set_sleep_guard(is_actively_farming)

                # Broadcast to UI
                await self.broadcast_ws()

            except Exception as e:
                logger.error(f"Hardware Guard check error: {e}")

            await asyncio.sleep(5)

    # Luna Auto-Shutdown Engine loop
    async def luna_autoshutdown_loop(self):
        while self.is_running:
            try:
                enabled = bool(self.settings.get("auto_shutdown_on_complete", False))
                done = bool(self.twitch_client) and priority_drops_done(self.twitch_client.inventory, self.settings.get("priority_games", []), reward_campaigns.queue_pending(STATE_BRIDGE, self.settings))
                was_counting = self.luna_countdown is not None
                step = next_countdown(self.luna_countdown, enabled, done, self.luna_fired)
                self.luna_countdown = step.countdown
                self.luna_fired = step.fired
                if step.cancelled:
                    logger.info(f"Luna Auto-Shutdown cancelled: enabled={enabled}, all priority drops claimed={done}")
                    send_windows_toast("Luna Auto-Shutdown", "Автовыключение отменено.")
                elif step.countdown is not None and not was_counting:
                    logger.info("All priority drops completed! Triggering Luna Auto-Shutdown in 60s...")
                    send_windows_toast("Luna Auto-Shutdown", "Все дропы собраны! Выключение через 60 секунд.")
                if step.fire:
                    mode = self.settings.get("auto_shutdown_mode", "shutdown")
                    logger.info(f"Luna Auto-Shutdown executing: {mode}")
                    run_power_action(mode)

            except Exception as e:
                logger.error(f"Luna shutdown loop error: {e}")

            await asyncio.sleep(1)

    def signin_snapshot(self) -> dict:
        """source -> account (signed in), None (known signed out); unknown sources are left out. See signin_watch."""
        current: dict = {}
        if STATE_BRIDGE.oauth_code:
            current["twitch"] = None
        elif STATE_BRIDGE.username:
            current["twitch"] = STATE_BRIDGE.username
        stores, _inventory = self.giveaways._read_inventory_sync()
        for store, meta in stores.items():
            current[store] = meta.get("account") or None
        farm_state = self.steam_idle.farm_state()
        session = self.steam_idle.community_session()
        if farm_state == "needs_login" or session == "signed_out":
            current["steam_idle"] = None
        elif session == "signed_in" or farm_state not in ("idle", "done", "stopped"):
            current["steam_idle"] = "Steam IDLE"
        return current

    async def signin_watch_loop(self):
        """Every 5 minutes: a sign-in that was there and is gone now is announced once (toast, Telegram/Discord)."""
        from notifications import NOTIFIER
        watch = SignInWatch()
        await asyncio.sleep(20)
        while self.is_running:
            try:
                current = await asyncio.to_thread(self.signin_snapshot)
                for source, account in watch.observe(current):
                    text = lost_text(source, account)
                    logger.warning("Sign-in lost: %s", text)
                    STATE_BRIDGE.add_log("WARN", text)
                    NOTIFIER.notify("signin_lost", f"{source}:{account}:{int(time.time())}", "Hell Harvest", text)
            except Exception as exc:
                logger.warning("Sign-in watch pass failed: %s", exc, exc_info=True)
            await asyncio.sleep(300)

    async def games_folder_rescan_loop(self):
        """Silently scans game libraries every 30 minutes for newly installed titles."""
        logger.info(_("sentinel", "scanner_started"))
        await asyncio.sleep(5)
        while self.is_running:
            try:
                custom_dirs = self.settings.get("game_directories", [])
                installed_games = await self.scanner.scan_all_async(custom_dirs)
                CAMPAIGNS_FETCHER.refresh_installed_games()
                logger.info(_("sentinel", "scanner_refreshed").format(count=len(installed_games)))
            except Exception as e:
                logger.error(f"Games folder rescan error: {e}")
            await asyncio.sleep(1800)

    async def run_twitch_engine(self):
        logger.info("Launching Twitch Drops Streamless Engine...")
        while self.is_running:
            self.twitch_client = None  # a crash before the new client exists must not shut the previous one down twice
            try:
                # Create minimal settings namespace
                args = SimpleNamespace(tray=False, log=True, dump=False, logging_level=logging.INFO, debug_ws=0, debug_gql=0)
                settings = Settings(args)
                settings.priority = list(self.settings.get("priority_games", []))
                settings.exclude = set(self.settings.get("excluded_games", []))
                settings.available_drops_check = True
                with suppress(Exception):
                    settings.priority_mode = PriorityMode(self.settings.get("priority_mode", 0))
                settings.save(force=True)
                self.twitch_client = Twitch(settings)
                apply_engine_flags(self.twitch_client, self.settings)
                STATE_BRIDGE.add_log("INFO", _("sentinel", "engine_activated").format(count=len(settings.priority)))
                await self.twitch_client.run()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.exception(f"Twitch Engine crashed: {e}")
                STATE_BRIDGE.add_log("ERROR", f"Ошибка движка Twitch: {e}. Перезапуск через 5 сек...")
                await self._shutdown_crashed_client(self.twitch_client)

            if not self.is_running:
                break
            await asyncio.sleep(5)

    @staticmethod
    async def _shutdown_crashed_client(client) -> None:
        """A client whose run() raised still owns its aiohttp session, websocket pool and tasks: release them before a new one starts."""
        if client is None:
            return
        try:
            await asyncio.wait_for(client.shutdown(), ENGINE_SHUTDOWN_TIMEOUT)
        except Exception as exc:
            logger.warning("Engine client shutdown failed: %r", exc, exc_info=True)

    def apply_engine_language(self) -> None:
        """Engine and console messages follow config.json "language" (default: Russian, like the UI)."""
        language = str(self.settings.get("language") or "Русский")
        try:
            _.set_language(language)
        except ValueError:
            logger.warning(f"Unknown language '{language}' in config.json, keeping {_.current}.")

    def shelf_game_names(self, trophies: list) -> list:
        """Games the app shows without a campaign: queue, excluded, linked, hidden and trophy games."""
        ignored = self.scanner.load_ignored_games() if hasattr(self.scanner, "load_ignored_games") else []
        return shelf_names(self.settings, trophies, sorted(ignored))

    async def resume_steam_idle_farm(self):
        """A card farm an update or a restart interrupted continues by itself (see SteamIdleController.resume_after_restart)."""
        try:
            await self.steam_idle.resume_after_restart()
        except Exception as exc:
            logger.error("Steam IDLE farm could not be continued after the restart: %s", exc, exc_info=True)
        try:  # after the resume, which checks the session itself when it needs it
            await self.steam_idle.check_on_start()
        except Exception as exc:
            logger.error("Steam Community session could not be checked at start: %s", exc, exc_info=True)

    async def cover_keeper_loop(self):
        """Every half hour: check the covers of games not judged yet and find replacements for the broken or missing ones."""
        from box_art_resolver import keep_covers_alive
        await asyncio.sleep(60)
        while self.is_running:
            try:
                found = await keep_covers_alive(cover_targets(list(CAMPAIGNS_FETCHER.get_catalog()), self.shelf_game_names(self.load_trophies())))
                if found:
                    logger.info("Cover keeper: found %d replacement covers", found)
            except Exception as exc:
                logger.warning("Cover keeper pass failed: %s", exc, exc_info=True)
            await asyncio.sleep(1800)

    async def start(self):
        self.apply_engine_language()
        runner = web.AppRunner(self.app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", DEFAULT_SERVICE_PORT)
        await site.start()
        logger.info(f"Hell Harvest API running on http://127.0.0.1:{DEFAULT_SERVICE_PORT}")

        # Concurrently run hardware guard, luna, twitch client, and game rescan loop
        loops = [
            self.hardware_guard_loop(),
            self.luna_autoshutdown_loop(),
            self.games_folder_rescan_loop(),
            self.signin_watch_loop(),
            self.health_watch_loop(),
            self.auto_repair_loop(),
            self.startup_copies_check(),
        ]
        if TEST_MODE:
            logger.info("SENTINEL_TEST_MODE: Twitch engine and campaign fetcher are disabled.")
        else:
            loops += [self.run_twitch_engine(), self.cover_keeper_loop(), self.giveaways.repair_task_paths(), self.resume_steam_idle_farm()]
        await asyncio.gather(*loops, return_exceptions=True)

if __name__ == "__main__":
    try:
        from updater import check_and_apply_pending_exe_update
        check_and_apply_pending_exe_update()
    except Exception as e:
        logger.warning(f"Error checking pending exe update: {e}")
    apply_import_at_start()
    apply_restore_at_start()
    supervisor = SentinelSupervisor()
    try:
        asyncio.run(supervisor.start())
    except KeyboardInterrupt:
        logger.info("Hell Harvest shutting down gracefully.")


