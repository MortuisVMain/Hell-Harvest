"""Health checks behind GET /api/v1/health, and the whitelist of one-click fixes behind POST /api/v1/health/fix.

Every check returns rows {id, area, status: ok|warn|fail, title, detail, advice, fix?}. The checks are read-only: they sign in nothing,
install nothing, write nothing and open no browser (Twitch sign-in is read from the service's memory, since validating the token could
start a new sign-in; Steam from its cached state; the Windows registry is only read). A row may offer a fix {id, label, confirm?}; the
fix itself runs only through run_fix, from FIXES, and only with the actions the service hands in (FixActions). Texts follow ?lang= (ru by
default, en on request), kept here because the service has no translation table for user-facing texts of this kind.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import sys
import stat as stat_mod
import threading
import time
import zipfile
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, NamedTuple, Optional
from urllib.parse import urlsplit

import aiohttp

from app_ids import LEGACY_RUN_VALUE, RUN_VALUE, exe_path

logger = logging.getLogger("sentinel.health")

AREAS = ("twitch", "steam", "giveaways", "network", "updates", "settings", "system")
RUN_BUDGET_SECONDS = 10.0
NET_PROBE_SECONDS = 5.0
REUSE_SECONDS = 3.0
NET_SLOW_MS = 2000
CODE_LOOP_WINDOW_SECONDS = 600
CODE_LOOP_COUNT = 3
DISK_FAIL_BYTES = 1 * 1024 ** 3
DISK_WARN_BYTES = 5 * 1024 ** 3
LOGS_WARN_BYTES = 200 * 1024 * 1024
LOG_TAIL_BYTES = 512 * 1024
LOG_ERRORS_SHOWN = 5
AUTOSTART_VALUE, LEGACY_AUTOSTART_VALUE = RUN_VALUE, LEGACY_RUN_VALUE
NET_TARGETS = (
    ("net_twitch", "https://www.twitch.tv", "twitch.tv"),
    ("net_gql", "https://gql.twitch.tv", "gql.twitch.tv"),
    ("net_steam", "https://steamcommunity.com", "steamcommunity.com"),
    ("net_github", "https://api.github.com", "api.github.com"),
)


def _t(lang: str, ru: str, en: str) -> str:
    return en if lang == "en" else ru


STEP_ACTION_TYPES = ("open_proxy_settings", "open_logs_folder", "open_disk_cleanup", "open_app_folder", "open_windows_security")
MAX_STEPS = 8  # manual steps a row shows


def row(check_id: str, area: str, status: str, title: str, detail: str = "", advice: str = "", fix: Optional[dict] = None,
        steps: Optional[list[str]] = None, step_actions: Optional[list[dict]] = None) -> dict:
    """A check result. steps: what the user does by hand (max 8); step_actions: buttons beside them, only the types the host knows."""
    out = {"id": check_id, "area": area, "status": status, "title": title, "detail": sanitize(detail), "advice": advice}
    if fix:
        out["fix"] = fix
    cleaned = [sanitize(str(step)).strip() for step in (steps or [])]
    cleaned = [step for step in cleaned if step][:MAX_STEPS]
    if cleaned:
        out["steps"] = cleaned
    actions = [{"label": sanitize(str(a.get("label", ""))), "type": a["type"]} for a in (step_actions or []) if isinstance(a, dict) and a.get("type") in STEP_ACTION_TYPES]
    if actions:
        out["stepActions"] = actions
    return out


def fix_spec(lang: str, fix_id: str, label: tuple[str, str], confirm: Optional[tuple[str, str]] = None, auto: bool = False, elevated: bool = False, **extra: Any) -> dict:
    """What a row shows for its fix: id, button label and, for anything that erases, the text naming exactly what is lost.
    auto: safe to run with no click (the background self-repair may); elevated: needs administrator rights (the host does it)."""
    spec: dict[str, Any] = {"id": fix_id, "label": sanitize(_t(lang, *label))}
    if confirm:
        spec["confirm"] = _t(lang, *confirm)
    if auto:
        spec["auto"] = True
    if elevated:
        spec["elevated"] = True
    spec.update(extra)
    return spec


def step_action(lang: str, action_type: str, label: tuple[str, str]) -> dict:
    return {"label": _t(lang, *label), "type": action_type}


def steps_text(lang: str, *lines: tuple[str, str]) -> list[str]:
    return [_t(lang, ru, en) for ru, en in lines]


CONFIRM_RELOGIN = ("Вход в Twitch будет сброшен, понадобится ввести новый код", "Twitch sign-in will be reset, you will need to enter a new code")
CONFIRM_SETTINGS = (
    "Текущий config.json сохранится в резервную копию. Затем настройки заменит последняя пригодная резервная копия (она применится после перезапуска, "
    "вместе с ней вернутся входы и данные из копии), а если копий нет, настройки сбросятся к заводским. Всё, что менялось после той копии, пропадёт.",
    "The current config.json is saved to a backup first. Then the settings are replaced by the newest usable backup (applied after a restart, together "
    "with the sign-ins and data stored in it), or reset to factory values if there is no backup. Anything changed after that backup is lost.")
CONFIRM_LOGS = (
    "Будут удалены старые журналы: sentinel_service.log.1, .2 и так далее, sentinel_*.log.old, а также ClaimOutput_*.log старше 7 дней. Текущие журналы не затрагиваются.",
    "Old logs will be deleted: sentinel_service.log.1, .2 and so on, sentinel_*.log.old, and ClaimOutput_*.log older than 7 days. The current logs are not touched.")
CONFIRM_LOGS_BIG = (
    "Будут удалены старые журналы: sentinel_service.log.1, .2 и так далее, sentinel_*.log.old, ClaimOutput_*.log старше 7 дней, а также sentinel_stdout.log "
    "и sentinel_stderr.log, если они больше 50 МБ (приложение само ротирует их на 5 МБ, такой размер оставила старая версия). Текущий журнал службы не затрагивается.",
    "Old logs will be deleted: sentinel_service.log.1, .2 and so on, sentinel_*.log.old, ClaimOutput_*.log older than 7 days, and sentinel_stdout.log and "
    "sentinel_stderr.log when they are over 50 MB (the app rotates them at 5 MB itself, so this size was left by an older version). The service's current log is not touched.")
CONFIRM_DISK = (
    "Будут удалены только собственные кэши программы: старые журналы (sentinel_service.log.1, .2, *.log.old, ClaimOutput_*.log старше 7 дней), резервная копия "
    "отката в data\rollback старше 30 дней, остатки обновления (*.tmp старше часа, *.update старше 7 дней) и кэш браузера раздач (папки Cache, Code Cache, GPUCache). "
    "Входы, куки, профили и настройки не затрагиваются.",
    "Only the app's own caches are deleted: old logs (sentinel_service.log.1, .2, *.log.old, ClaimOutput_*.log older than 7 days), the update rollback copy in "
    "data\rollback older than 30 days, leftovers of an update (*.tmp older than an hour, *.update older than 7 days) and the giveaways browser cache (Cache, "
    "Code Cache and GPUCache folders). Sign-ins, cookies, profiles and settings are not touched.")
CONFIRM_UPDATE_INSTALL = ("Приложение скачает и применит новую версию, затем перезапустится.", "The app downloads and applies the new version, then restarts.")
CONFIRM_UPDATE_PENDING = ("Приложение перезапустится, чтобы применить скачанное обновление.", "The app restarts to apply the downloaded update.")
CONFIRM_TIME = ("Время Windows будет синхронизировано с сервером времени. Нужны права администратора.", "The Windows clock is synchronized with the time server. Administrator rights are needed.")
ACTIVATE_URI = "https://www.twitch.tv/activate"
_CODE_TEXT = re.compile(r"^[A-Za-z0-9-]{1,32}$")


def activation_uri(raw: Any) -> str:
    """The sign-in page the panel may open: the address from the state when it is https on twitch.tv, otherwise the usual one."""
    text = str(raw or "").strip()
    if not text or any(ch.isspace() or ord(ch) < 32 for ch in text):
        return ACTIVATE_URI
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return ACTIVATE_URI
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return ACTIVATE_URI
    return text if host == "twitch.tv" or host.endswith(".twitch.tv") else ACTIVATE_URI


# ---- state the service feeds in from where it happens ----

class CodeTracker:
    """New Twitch sign-in codes with the moment each was first seen: a code that keeps changing means the sign-in restarts."""

    def __init__(self) -> None:
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()  # the sign-in writes from the service loop, the health run reads from its own

    def note(self, code: Any, now: Optional[float] = None) -> None:
        code = str(code)
        stamp = time.time() if now is None else now
        with self._lock:
            self._seen.setdefault(code, stamp)
            for old in [c for c, at in self._seen.items() if stamp - at > 6 * CODE_LOOP_WINDOW_SECONDS]:
                del self._seen[old]

    def recent(self, now: Optional[float] = None, window: float = CODE_LOOP_WINDOW_SECONDS) -> int:
        stamp = time.time() if now is None else now
        with self._lock:
            return sum(1 for at in self._seen.values() if stamp - at <= window)

    def clear(self) -> None:
        with self._lock:
            self._seen.clear()


OAUTH_CODES = CodeTracker()
_settings_error: Optional[str] = None


def note_settings_error(message: Optional[str]) -> None:
    """load_settings reports here: the parse error when config.json fell back to defaults, None when it was read."""
    global _settings_error
    _settings_error = message


def settings_error() -> Optional[str]:
    return _settings_error


@dataclass
class HealthContext:
    project_dir: Path
    log_dir: Path
    bridge: Any
    steam_state: Callable[[], dict]
    giveaways_readiness: Callable[[], Awaitable[dict]]
    giveaways_marker: Callable[[], bool]
    cached_update: Callable[[], Optional[dict]]
    version: str
    lang: str = "ru"
    now: Callable[[], datetime] = datetime.now


# ---- things tests replace ----

def disk_free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def read_autostart() -> tuple[bool, str]:
    """(enabled, command) of the Run value; read only."""
    if sys.platform != "win32":
        return False, ""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ) as key:
            for name in (AUTOSTART_VALUE, LEGACY_AUTOSTART_VALUE):
                try:
                    value, _kind = winreg.QueryValueEx(key, name)
                    return True, str(value)
                except FileNotFoundError:
                    continue
        return False, ""
    except FileNotFoundError:
        return False, ""


async def _http_probe(url: str, timeout: float) -> int:
    """Milliseconds to any HTTP answer (a 403 from bot protection counts); raises when nothing answers."""
    started = time.perf_counter()

    async def attempt() -> None:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout), trust_env=True) as session:
            try:
                async with session.head(url, allow_redirects=False):
                    pass
            except asyncio.TimeoutError:
                raise  # HEAD already used the whole budget: a GET would only run past the check's own limit
            except aiohttp.ClientError:
                async with session.get(url, allow_redirects=False):
                    pass

    await asyncio.wait_for(attempt(), timeout)  # one deadline for HEAD and GET together
    return int((time.perf_counter() - started) * 1000)


def mask_name(value: Any) -> str:
    """First character and ***; an e-mail keeps its domain (a***@mail.com). Accounts never appear in full in a row."""
    text = str(value or "")
    if not text:
        return ""
    local, at, domain = text.rpartition("@")
    return f"{local[:1]}***@{domain}" if at and local else f"{text[:1]}***"


_SECRET_KEYS = r"access_token|refresh_token|id_token|token|client_secret|password"


def sanitize(text: str) -> str:
    """Profile path, Steam IDs, tokens, auth headers and cookies out of anything shown or copied into a report."""
    home = str(Path.home())
    if home:  # plain, JSON-escaped (doubled backslashes) and forward-slash spellings of the same path
        for spelling in (home.replace("\\", "\\\\"), home.replace("\\", "/"), home):
            text = re.sub(re.escape(spelling), "%USERPROFILE%", text, flags=re.IGNORECASE)
    text = re.sub(r"\b7656\d{13}\b", lambda m: m.group(0)[:4] + "*" * 13, text)
    text = re.sub(r"\b(Authorization|Set-Cookie|Cookie)\s*:\s*[^\r\n]+", r"\1: [REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(r"\bBearer\s+[A-Za-z0-9._~+/=\-]+", "Bearer [REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(r"oauth:[A-Za-z0-9]+", "oauth:[REDACTED]", text, flags=re.IGNORECASE)
    text = re.sub(rf'("(?:{_SECRET_KEYS})"\s*:\s*)"(?:[^"\\]|\\.)*"', r'\1"[REDACTED]"', text, flags=re.IGNORECASE)
    text = re.sub(rf"\b({_SECRET_KEYS})\s*:\s*['\"]?[^\s'\",;}}]+", r"\1: [REDACTED]", text, flags=re.IGNORECASE)
    return re.sub(r"""(auth_token|client_secret|token|password)=['"]?[A-Za-z0-9_\-]+['"]?""", r"\1=[REDACTED]", text, flags=re.IGNORECASE)


# ---- twitch ----

async def check_twitch_login(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Вход в Twitch", "Twitch sign-in")
    if ctx.bridge.user_id:
        name = mask_name(ctx.bridge.username or ctx.bridge.user_id)
        return [row("twitch_login", "twitch", "ok", title,
                    t(f"Вход выполнен: {name}. Состояние взято из памяти службы, токен запросом к Twitch не проверялся.",
                      f"Signed in as {name}. Read from the service's memory; the token was not checked with a request to Twitch."))]
    fix = None if ctx.bridge.oauth_code else fix_spec(ctx.lang, "twitch_relogin", ("Войти в Twitch заново", "Sign in to Twitch again"), CONFIRM_RELOGIN)
    steps = steps_text(ctx.lang, ("Откройте twitch.tv/activate в браузере.", "Open twitch.tv/activate in a browser."),
                       ("Войдите в нужный аккаунт Twitch и введите код с панели.", "Sign in to your Twitch account and enter the code shown on the dashboard."))
    return [row("twitch_login", "twitch", "warn", title, t("Вход в Twitch не выполнен.", "Not signed in to Twitch."),
                t("Подождите несколько секунд после запуска. Если не проходит, войдите по коду на панели.",
                  "Wait a few seconds after the start. If it stays, sign in with the code shown on the dashboard."), fix, steps)]


async def check_twitch_code(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Код входа Twitch", "Twitch sign-in code")
    code = ctx.bridge.oauth_code
    if not code:
        return [row("twitch_code", "twitch", "ok", title, t("Ввод кода не требуется.", "No code is waiting."))]
    uri = ctx.bridge.oauth_uri or "twitch.tv/activate"
    extra: dict[str, Any] = {"client": True, "uri": activation_uri(ctx.bridge.oauth_uri)}  # the page opens it through the host and copies the code
    if _CODE_TEXT.match(str(code)):
        extra["code"] = str(code)
    return [row("twitch_code", "twitch", "warn", title, t(f"Служба ждёт ввода кода {code} на странице {uri}.", f"The service waits for code {code} on {uri}."),
                t("Откройте страницу и введите код. Код действует ограниченное время.", "Open the page and enter the code. The code expires after a while."),
                fix_spec(ctx.lang, "twitch_open_code", ("Открыть страницу и скопировать код", "Open the page and copy the code"), **extra))]


async def check_twitch_code_loop(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Код входа не меняется по кругу", "The sign-in code is stable")
    count = OAUTH_CODES.recent()
    if count >= CODE_LOOP_COUNT:
        return [row("twitch_code_loop", "twitch", "fail", t("Код входа меняется по кругу", "The sign-in code keeps changing"),
                    t(f"За последние 10 минут выдано новых кодов: {count}.", f"New codes in the last 10 minutes: {count}."),
                    t("Так бывает, когда служба на медленном ПК перезапускается, не дождавшись ответа. Обновитесь до 4.0.1 или новее, "
                      "введите последний код и отправьте отчёт («Скопировать отчёт»), если не помогло.",
                      "This happens when the service restarts on a slow PC before it answers. Update to 4.0.1 or newer, enter the latest code "
                      "and send the report (Copy report) if it does not help."),
                    fix_spec(ctx.lang, "twitch_relogin", ("Войти в Twitch заново", "Sign in to Twitch again"), CONFIRM_RELOGIN))]
    return [row("twitch_code_loop", "twitch", "ok", title, t(f"Новых кодов за 10 минут: {count}.", f"New codes in 10 minutes: {count}."))]


# ---- steam ----

async def check_steam(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    state = await asyncio.to_thread(ctx.steam_state)
    if not state.get("available"):
        reason = state.get("unavailableReason") or "unknown"
        if reason == "module_disabled":
            return [row("steam_module", "steam", "ok", t("Модуль Steam IDLE", "Steam IDLE module"), t("Выключен в настройках.", "Turned off in settings."))]
        return [row("steam_module", "steam", "warn", t("Модуль Steam IDLE", "Steam IDLE module"), t(f"Недоступен: {reason}.", f"Unavailable: {reason}."),
                    t("Откройте вкладку Steam IDLE и установите недостающие компоненты.", "Open the Steam IDLE tab and install the missing components."),
                    steps=steps_text(ctx.lang, ("Откройте вкладку Steam IDLE.", "Open the Steam IDLE tab."),
                                     ("Нажмите кнопку установки недостающих компонентов и дождитесь конца.", "Press the install button for the missing components and wait for it to finish."),
                                     ("Вернитесь сюда и нажмите «Проверить снова».", "Come back here and press Check again.")))]
    rows = [row("steam_module", "steam", "ok", t("Модуль Steam IDLE", "Steam IDLE module"), t("Доступен.", "Available."))]
    client = state.get("steam") or {}
    client_title = t("Клиент Steam", "Steam client")
    if not client.get("running"):
        rows.append(row("steam_client", "steam", "warn", client_title, t("Steam не запущен.", "Steam is not running."), t("Запустите Steam.", "Start Steam."),
                        fix_spec(ctx.lang, "steam_start", ("Запустить Steam", "Start Steam")),
                        steps_text(ctx.lang, ("Запустите Steam с ярлыка на рабочем столе или из меню «Пуск».", "Start Steam from the desktop shortcut or the Start menu."))))
    elif not client.get("signedIn"):
        rows.append(row("steam_client", "steam", "warn", client_title, t("Steam запущен, но вход не выполнен.", "Steam is running but not signed in."),
                        t("Войдите в аккаунт Steam.", "Sign in to Steam."),
                        steps=steps_text(ctx.lang, ("Откройте окно Steam.", "Open the Steam window."), ("Войдите в свой аккаунт и дождитесь загрузки библиотеки.", "Sign in and wait for the library to load."))))
    else:
        rows.append(row("steam_client", "steam", "ok", client_title, t("Запущен, вход выполнен.", "Running and signed in.")))
    session = (state.get("community") or {}).get("session")
    session_title = t("Сессия сообщества Steam", "Steam community session")
    if session in ("signed_out", "account_mismatch", "engine_missing"):
        fix = fix_spec(ctx.lang, "steam_login", ("Войти в Steam", "Sign in to Steam")) if session != "engine_missing" else None
        rows.append(row("steam_session", "steam", "warn", session_title, t(f"Состояние: {session}.", f"State: {session}."),
                        t("Войдите в Steam во вкладке Steam IDLE.", "Sign in to Steam on the Steam IDLE tab."), fix,
                        steps_text(ctx.lang, ("Откройте вкладку Steam IDLE.", "Open the Steam IDLE tab."),
                                   ("Установите недостающие компоненты кнопкой на вкладке.", "Install the missing components with the button on the tab.") if session == "engine_missing"
                                   else ("Нажмите «Войти в Steam» и войдите в тот же аккаунт, что в клиенте Steam.", "Press Sign in to Steam and use the same account as in the Steam client."))))
    else:
        rows.append(row("steam_session", "steam", "ok", session_title, t(f"Состояние: {session or 'unknown'}.", f"State: {session or 'unknown'}.")))
    last_error = (state.get("farm") or {}).get("lastError")
    if last_error:
        rows.append(row("steam_farm", "steam", "warn", t("Последний запуск фарма", "Last card farm run"), t(f"Остановился с ошибкой: {last_error}.", f"Stopped with an error: {last_error}."),
                        t("Откройте журнал Steam IDLE и запустите фарм снова.", "Open the Steam IDLE log and start the farm again."),
                        steps=steps_text(ctx.lang, ("Откройте вкладку Steam IDLE и прочитайте журнал.", "Open the Steam IDLE tab and read its log."),
                                         ("Устраните названную в ошибке причину и запустите фарм снова.", "Fix the cause named in the error and start the farm again."))))
    return rows


# ---- giveaways ----

_GIVEAWAY_TITLES = {
    "module": ("Модуль раздач", "Giveaways module"), "node": ("Node.js", "Node.js"), "engine": ("Движок раздач", "Giveaways engine"),
    "browser": ("Браузер для раздач", "Browser for giveaways"), "selection": ("Выбор магазинов", "Store selection"),
    "login": ("Вход в магазин", "Store sign-in"), "scheduler": ("Запуск по расписанию", "Scheduled run"), "site": ("Доступность магазина", "Store reachable"),
}
_GIVEAWAY_STATUS = {"ok": "ok", "todo": "warn", "warning": "warn", "info": "ok"}


def _giveaway_steps(lang: str, kind: Any) -> list[str]:
    """What the user does by hand for a giveaways row the app cannot repair itself."""
    if kind == "node":
        return steps_text(lang, ("Скачайте Node.js (версия LTS) с nodejs.org и установите.", "Download Node.js (the LTS version) from nodejs.org and install it."),
                          ("Полностью закройте Hell Harvest и запустите снова.", "Close Hell Harvest completely and start it again."),
                          ("Нажмите «Проверить снова».", "Press Check again."))
    if kind == "login":
        return steps_text(lang, ("Откройте вкладку «Раздачи».", "Open the Giveaways tab."), ("Нажмите «Войти» у нужного магазина и войдите в аккаунт в открывшемся окне.", "Press Sign in next to the store and sign in in the window that opens."))
    if kind == "engine":
        return steps_text(lang, ("Убедитесь, что установлен Node.js 20 или новее (nodejs.org).", "Make sure Node.js 20 or newer is installed (nodejs.org)."),
                          ("Откройте вкладку «Раздачи» и нажмите «Установить движок».", "Open the Giveaways tab and press Install engine."))
    return steps_text(lang, ("Откройте вкладку «Раздачи».", "Open the Giveaways tab."), ("Нажмите кнопку у этого шага и дождитесь конца.", "Press the button of this step and wait for it to finish."))


def _giveaway_detail(ctx: HealthContext, entry: dict) -> str:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    params = entry.get("params") or {}
    kind = entry.get("id")
    if kind == "login":
        return mask_name(params.get("account")) or t("Вход не выполнен.", "Not signed in.")
    if kind == "node" and params.get("version"):
        return f"{params['version']}"
    if kind == "scheduler" and params.get("lastRunTime"):
        return t(f"Последний запуск: {params['lastRunTime']}.", f"Last run: {params['lastRunTime']}.")
    reason = params.get("reason")
    if reason:
        return str(reason)
    return "" if entry.get("status") in ("ok", "info") else t("Шаг не выполнен.", "Step not done.")


async def check_giveaways(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    readiness = await ctx.giveaways_readiness()
    marker = await asyncio.to_thread(ctx.giveaways_marker)
    rows = []
    logins = []
    for entry in readiness.get("items") or []:
        kind = entry.get("id")
        if kind == "site":
            continue
        if kind == "login":
            logins.append(entry)
            continue
        status = _GIVEAWAY_STATUS.get(entry.get("status"), "warn")
        advice = t("Откройте вкладку «Раздачи»: там есть кнопка для этого шага.", "Open the Giveaways tab: it has a button for this step.") if status != "ok" else ""
        if kind == "selection" and (entry.get("params") or {}).get("reason") == "disabled":
            status, advice = "ok", ""
        title_ru, title_en = _GIVEAWAY_TITLES.get(kind, (str(kind), str(kind)))
        title = t(title_ru, title_en)
        check_id = f"giveaways_{kind}"
        detail = _giveaway_detail(ctx, entry)
        if kind == "engine" and marker:
            status = "fail"
            detail = t("Установка движка не завершилась: остался маркер .engine-install-incomplete.", "The engine install did not finish: the .engine-install-incomplete marker is left.")
            advice = t("Во вкладке «Раздачи» нажмите «Установить движок» ещё раз.", "On the Giveaways tab press Install engine again.")
        fix = None
        if kind in ("engine", "browser") and status != "ok":
            fix = fix_spec(ctx.lang, "giveaways_reinstall", ("Переустановить движок раздач", "Reinstall the giveaways engine"), auto=(kind == "engine" and marker))
        steps = None
        if status != "ok":
            steps = _giveaway_steps(ctx.lang, kind)
        rows.append(row(check_id, "giveaways", status, title, detail, advice, fix, steps))
    if logins:
        missing = [e.get("store") or "?" for e in logins if e.get("status") != "ok"]
        signed = [e.get("store") or "?" for e in logins if e.get("status") == "ok"]
        detail = t(f"Вход не выполнен: {', '.join(missing)}. ", f"Not signed in: {', '.join(missing)}. ") if missing else ""
        detail += t(f"Вход выполнен: {', '.join(signed)}.", f"Signed in: {', '.join(signed)}.") if signed else ""
        rows.append(row("giveaways_login", "giveaways", "warn" if missing else "ok", t("Вход в магазины", "Store sign-ins"), detail.strip(),
                        t("Откройте вкладку «Раздачи» и войдите в нужные магазины; остальные можно не трогать.", "Open the Giveaways tab and sign in to the stores you need; leave the others.") if missing else "",
                        steps=_giveaway_steps(ctx.lang, "login") if missing else None))
    if marker and not any(r["id"] == "giveaways_engine" for r in rows):
        rows.append(row("giveaways_engine", "giveaways", "fail", t("Движок раздач", "Giveaways engine"),
                        t("Установка движка не завершилась.", "The engine install did not finish."), t("Установите движок ещё раз.", "Install the engine again."),
                        fix_spec(ctx.lang, "giveaways_reinstall", ("Переустановить движок раздач", "Reinstall the giveaways engine"), auto=True),
                        _giveaway_steps(ctx.lang, "engine")))
    return rows


# ---- network ----

def _net_fix(lang: str) -> dict:
    return fix_spec(lang, "net_repair", ("Сбросить кэш DNS и проверить снова", "Flush the DNS cache and check again"), auto=True)


def _net_steps(lang: str) -> list[str]:
    return steps_text(lang, ("Проверьте, что интернет работает в браузере.", "Check that the internet works in a browser."),
                      ("Если включён VPN или прокси, выключите его или смените сервер.", "If a VPN or proxy is on, turn it off or change the server."),
                      ("Разрешите Hell Harvest в фаерволе и антивирусе.", "Allow Hell Harvest in the firewall and antivirus."),
                      ("Нажмите «Проверить снова».", "Press Check again."))


def _net_actions(lang: str) -> list[dict]:
    return [step_action(lang, "open_proxy_settings", ("Настройки прокси", "Proxy settings"))]


async def _net_check(ctx: HealthContext, check_id: str, url: str, host: str) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t(f"Доступность {host}", f"{host} reachable")
    advice_fail = t("Проверьте интернет, VPN или прокси и настройки DNS; антивирус и фаервол тоже могут блокировать.",
                    "Check the internet, VPN or proxy and the DNS settings; an antivirus or firewall may block it too.")
    try:
        ms = await _http_probe(url, NET_PROBE_SECONDS)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as exc:
        reason = f"{type(exc).__name__}: {exc}".rstrip(": ")
        return [row(check_id, "network", "fail", title, t(f"Не отвечает ({reason}).", f"No answer ({reason})."), advice_fail,
                    _net_fix(ctx.lang), _net_steps(ctx.lang), _net_actions(ctx.lang))]
    if ms > NET_SLOW_MS:
        return [row(check_id, "network", "warn", title, t(f"Отвечает медленно: {ms} мс.", f"Slow answer: {ms} ms."),
                    t("Медленный канал, VPN или прокси; на загрузке сети проверки могут не успевать.", "A slow link, VPN or proxy; checks may time out on a busy network."),
                    _net_fix(ctx.lang), _net_steps(ctx.lang), _net_actions(ctx.lang))]
    return [row(check_id, "network", "ok", title, t(f"Отвечает за {ms} мс.", f"Answers in {ms} ms."))]


def _net_fn(check_id: str, url: str, host: str) -> Callable[[HealthContext], Awaitable[list[dict]]]:
    async def check(ctx: HealthContext) -> list[dict]:
        return await _net_check(ctx, check_id, url, host)
    check.__name__ = f"check_{check_id}"
    return check


# ---- updates ----

async def check_updates_version(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Версия приложения", "App version")
    cached = ctx.cached_update()
    if cached and cached.get("update_available"):
        latest = cached.get("latest_version") or "?"
        return [row("updates_version", "updates", "warn", title, t(f"Установлена {ctx.version}, доступна {latest}.", f"Installed {ctx.version}, available {latest}."),
                    t("Обновите приложение в настройках.", "Update the app in Settings."),
                    fix_spec(ctx.lang, "update_install", ("Обновить сейчас", "Update now"), CONFIRM_UPDATE_INSTALL),
                    steps_text(ctx.lang, ("Откройте страницу релизов Hell Harvest на GitHub.", "Open the Hell Harvest releases page on GitHub."),
                               ("Скачайте установщик последней версии и запустите его поверх текущей.", "Download the installer of the latest version and run it over the current one.")))]
    return [row("updates_version", "updates", "ok", title, t(f"Версия {ctx.version}.", f"Version {ctx.version}."))]


def _path_exists(path: Path) -> bool:
    return path.exists()


async def check_updates_pending(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Обновление применено до конца", "Update fully applied")
    pending = [await asyncio.to_thread(_path_exists, ctx.project_dir / name) for name in ("HellHarvest.update", "TwitchDropsSentinel.update")]
    if any(pending):
        return [row("updates_pending", "updates", "warn", title, t("Рядом с программой лежит неприменённый файл HellHarvest.update.", "An unapplied HellHarvest.update file sits next to the app."),
                    t("Полностью закройте приложение (в том числе из трея) и запустите снова: файл применится при старте.", "Close the app completely (also from the tray) and start it again: the file is applied at the start."),
                    fix_spec(ctx.lang, "update_apply_pending", ("Перезапустить и применить обновление", "Restart and apply the update"), CONFIRM_UPDATE_PENDING),
                    steps_text(ctx.lang, ("Закройте Hell Harvest, в том числе из значка в трее.", "Close Hell Harvest, also from the tray icon."),
                               ("Запустите Hell Harvest снова: обновление применится при старте.", "Start Hell Harvest again: the update is applied at the start.")),
                    [step_action(ctx.lang, "open_app_folder", ("Открыть папку программы", "Open the app folder"))])]
    return [row("updates_pending", "updates", "ok", title, t("Застрявших обновлений нет.", "No stuck update."))]


# ---- settings ----

async def check_settings(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Файл настроек config.json", "Settings file config.json")
    error = settings_error()
    if error:
        return [row("settings_config", "settings", "fail", title, t(f"Файл не прочитан, взяты значения по умолчанию: {error}", f"The file could not be read, defaults are used: {error}"),
                    t("Восстановите настройки из резервной копии (Настройки, раздел резервных копий) или удалите повреждённый config.json.",
                      "Restore the settings from a backup (Settings, backups section) or delete the damaged config.json."),
                    fix_spec(ctx.lang, "settings_restore", ("Восстановить настройки", "Restore the settings"), CONFIRM_SETTINGS))]
    return [row("settings_config", "settings", "ok", title, t("Читается без ошибок.", "Read without errors."))]


# ---- system ----

def _disk_fix(lang: str) -> dict:
    return fix_spec(lang, "disk_cleanup", ("Очистить кэши программы", "Clean the app's caches"), CONFIRM_DISK)


def _disk_steps(lang: str) -> list[str]:
    return steps_text(lang, ("Откройте «Очистку диска» и отметьте временные файлы и корзину.", "Open Disk Cleanup and tick temporary files and the recycle bin."),
                      ("Удалите игры и программы, которыми не пользуетесь.", "Uninstall games and programs you do not use."),
                      ("Перенесите крупные файлы на другой диск.", "Move big files to another drive."))


def _disk_actions(lang: str) -> list[dict]:
    return [step_action(lang, "open_disk_cleanup", ("Очистка диска", "Disk Cleanup"))]


async def check_disk(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Свободное место на диске", "Free disk space")
    free = await asyncio.to_thread(disk_free_bytes, ctx.project_dir)
    gb = free / 1024 ** 3
    detail = t(f"Свободно {gb:.1f} ГБ на диске программы.", f"{gb:.1f} GB free on the app's drive.")
    if free < DISK_FAIL_BYTES:
        return [row("system_disk", "system", "fail", title, detail, t("Освободите место: службе и обновлениям нужен хотя бы 1 ГБ.", "Free some space: the service and updates need at least 1 GB."),
                    _disk_fix(ctx.lang), _disk_steps(ctx.lang), _disk_actions(ctx.lang))]
    if free < DISK_WARN_BYTES:
        return [row("system_disk", "system", "warn", title, detail, t("Места мало: освободите хотя бы 5 ГБ.", "Space is low: free at least 5 GB."),
                    _disk_fix(ctx.lang), _disk_steps(ctx.lang), _disk_actions(ctx.lang))]
    return [row("system_disk", "system", "ok", title, detail)]


def _logs_total_bytes(log_dir: Path, project_dir: Path) -> int:
    host_logs = [project_dir / f"sentinel_{kind}.log{suffix}" for kind in ("stdout", "stderr") for suffix in ("", ".old")]
    files = list(log_dir.glob("sentinel_service.log*")) + host_logs
    return sum(f.stat().st_size for f in files if f.is_file())


def _log_sizes(log_dir: Path, project_dir: Path) -> tuple[int, int, int]:
    """(all logs, what the safe trim removes: rotated service logs and *.log.old, what only a confirmed trim removes: huge host logs)."""
    safe = _rotated_bytes(log_dir) + sum(st.st_size for st in (_plain_file(f) for f in _old_logs(project_dir, log_dir)) if st)
    big = sum(st.st_size for st in (_plain_file(f) for f in _big_host_logs(project_dir)) if st)
    return _logs_total_bytes(log_dir, project_dir), safe, big


async def check_logs_size(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Размер журналов", "Log size")
    total, safe, big = await asyncio.to_thread(_log_sizes, ctx.log_dir, ctx.project_dir)
    detail = t(f"Всего {total / 1024 ** 2:.1f} МБ.", f"{total / 1024 ** 2:.1f} MB in total.")
    if total > LOGS_WARN_BYTES:
        advice = t("Журналы разрослись: удалите старые файлы sentinel_*.log в папке программы.", "The logs have grown: delete the old sentinel_*.log files in the app folder.")
        steps = steps_text(ctx.lang, ("Откройте папку с журналами.", "Open the logs folder."),
                           ("Удалите sentinel_stdout.log, sentinel_stderr.log и файлы .old (программа должна быть закрыта).", "Delete sentinel_stdout.log, sentinel_stderr.log and the .old files (the app must be closed)."),
                           ("Ротированные журналы службы (sentinel_service.log.1 и далее) можно удалить сразу.", "The service's rotated logs (sentinel_service.log.1 and on) can go at once."))
        actions = [step_action(ctx.lang, "open_logs_folder", ("Открыть папку журналов", "Open the logs folder"))]
        explain = t("Основной объём в sentinel_stdout.log и sentinel_stderr.log (и их .old): приложение само ротирует их на 5 МБ, так что столько набрала старая версия.",
                    "Most of it is in sentinel_stdout.log and sentinel_stderr.log (and their .old copies): the desktop app rotates them at 5 MB, so this much was left by an older version.")
        if safe + big > 0 and total - safe - big <= LOGS_WARN_BYTES:  # the fix is offered only when it really ends the warning
            fix = fix_spec(ctx.lang, "logs_trim", ("Удалить старые журналы", "Delete old logs"), CONFIRM_LOGS_BIG if big else CONFIRM_LOGS, auto=not big)
            return [row("system_logs", "system", "warn", title, detail + (" " + explain if big else ""), advice, fix, steps, actions)]
        return [row("system_logs", "system", "warn", title, detail + " " + explain,
                    t("Удалите эти файлы и их .old вручную; ротированные журналы службы можно удалить сразу.",
                      "Delete those files and their .old copies by hand; the service's rotated logs can go at once."), steps=steps, step_actions=actions)]
    return [row("system_logs", "system", "ok", title, detail)]


def _autostart_exe(command: str) -> str:
    match = re.match(r'\s*"([^"]+)"', command) or re.match(r"\s*(\S+)", command)
    return match.group(1) if match else ""


def _same_dir(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _points_here(command: str, project_dir: Path) -> bool:
    folder = Path(_autostart_exe(command)).parent
    return _same_dir(folder, project_dir) or _same_dir(folder, project_dir / "desktop" / "publish")


def _autostart_target(project_dir: Path) -> Path:
    """The program autostart would start for this copy (the same choice service_system.set_autostart_status makes)."""
    return exe_path(project_dir, publish_fallback=True)


async def check_autostart(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Автозапуск с Windows", "Autostart with Windows")
    enabled, command = await asyncio.to_thread(read_autostart)
    if not enabled:
        return [row("system_autostart", "system", "ok", title, t("Выключен.", "Turned off."))]
    exe = Path(_autostart_exe(command))
    if not _points_here(command, ctx.project_dir):
        target = _autostart_target(ctx.project_dir)
        return [row("system_autostart", "system", "warn", title, t(f"Автозапуск указывает на другую копию: {exe}", f"Autostart points to another copy: {exe}"),
                    t("В настройках выключите и снова включите автозапуск в этой копии.", "In Settings turn autostart off and on again in this copy."),
                    fix_spec(ctx.lang, "autostart_repair", (f"Включить автозапуск этой копии ({target})", f"Turn on autostart for this copy ({target})")))]
    return [row("system_autostart", "system", "ok", title, t("Указывает на эту копию.", "Points to this copy."))]


_LOG_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d{3} \[(\w+)\]")


def _read_tail(path: Path) -> str:
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - LOG_TAIL_BYTES))
        return f.read().decode("utf-8", errors="replace")


def _recent_error_lines(log: Path, since: datetime) -> Optional[list[str]]:
    """ERROR lines newer than `since` from the log's tail; None when there is no log."""
    if not log.is_file():
        return None
    errors = []
    for line in _read_tail(log).splitlines():
        match = _LOG_LINE.match(line)
        if match and match.group(2) == "ERROR" and datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S") >= since:
            errors.append(line)
    return errors


async def check_log_errors(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Ошибки в журнале за час", "Errors in the log, last hour")
    errors = await asyncio.to_thread(_recent_error_lines, ctx.log_dir / "sentinel_service.log", ctx.now() - timedelta(hours=1))
    if errors is None:
        return [row("system_errors", "system", "ok", title, t("Журнала ещё нет.", "No log yet."))]
    if not errors:
        return [row("system_errors", "system", "ok", title, t("Ошибок нет.", "No errors."))]
    shown = "\n".join(sanitize(line)[:300] for line in errors[-LOG_ERRORS_SHOWN:])
    return [row("system_errors", "system", "warn", t(f"Ошибок в журнале за час: {len(errors)}", f"Errors in the log, last hour: {len(errors)}"),
                shown, t("Скопируйте отчёт и отправьте разработчику, если что-то не работает.", "Copy the report and send it to the developer if something does not work."),
                fix_spec(ctx.lang, "errors_triage", ("Разобрать ошибки", "Triage the errors")),
                steps_text(ctx.lang, ("Нажмите «Скопировать отчёт» наверху этой страницы.", "Press Copy report at the top of this page."),
                           ("Отправьте отчёт разработчику вместе с описанием, что не работает.", "Send the report to the developer with a note on what does not work.")),
                [step_action(ctx.lang, "open_logs_folder", ("Открыть папку журналов", "Open the logs folder"))])]


# ---- clock ----

CLOCK_WARN_SECONDS = 120
CLOCK_FAIL_SECONDS = 600
CLOCK_TARGETS = tuple(url for cid, url, _host in NET_TARGETS if cid in ("net_twitch", "net_github"))


async def _server_date(url: str, timeout: float) -> Optional[datetime]:
    """The Date header of a server's answer as an aware UTC time; None when nothing answers or the header is missing."""
    async def attempt() -> Optional[datetime]:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout), trust_env=True) as session:
            async with session.head(url, allow_redirects=False) as response:
                raw = response.headers.get("Date")
        return parsedate_to_datetime(raw).astimezone(timezone.utc) if raw else None

    try:
        return await asyncio.wait_for(attempt(), timeout)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, TypeError) as exc:
        logger.debug("clock check: no Date header from %s: %s", urlsplit(url).hostname, exc)
        return None


async def check_clock(ctx: HealthContext) -> list[dict]:
    t = lambda ru, en: _t(ctx.lang, ru, en)
    title = t("Часы компьютера", "Computer clock")
    server = None
    for url in CLOCK_TARGETS:
        server = await _server_date(url, NET_PROBE_SECONDS)
        if server is not None:
            break
    if server is None:
        return [row("clock_skew", "network", "ok", title, t("Сравнить время с сервером не удалось (нет ответа с датой).", "Could not compare the time with a server (no answer with a date)."))]
    skew = abs((datetime.now(timezone.utc) - server).total_seconds())
    detail = t(f"Часы расходятся с сервером на {skew:.0f} с.", f"The clock differs from the server by {skew:.0f} s.")
    if skew <= CLOCK_WARN_SECONDS:
        return [row("clock_skew", "network", "ok", title, detail)]
    return [row("clock_skew", "network", "fail" if skew > CLOCK_FAIL_SECONDS else "warn", title, detail,
                t("Неточные часы ломают вход и защищённые соединения: синхронизируйте время.", "A wrong clock breaks sign-in and secure connections: synchronize the time."),
                fix_spec(ctx.lang, "time_resync", ("Синхронизировать время", "Synchronize the time"), CONFIRM_TIME, elevated=True),
                steps_text(ctx.lang, ("Откройте Параметры Windows, раздел «Время и язык», «Дата и время».", "Open Windows Settings, Time & language, Date & time."),
                           ("Включите «Установка времени автоматически» и нажмите «Синхронизировать».", "Turn on Set time automatically and press Sync now."),
                           ("Проверьте часовой пояс.", "Check the time zone.")))]


# ---- the catalog and the run ----

@dataclass(frozen=True)
class Check:
    id: str
    area: str
    title: tuple[str, str]
    fn: Callable[[HealthContext], Awaitable[list[dict]]]
    timeout: float


CATALOG: list[Check] = [
    Check("twitch_login", "twitch", ("Вход в Twitch", "Twitch sign-in"), check_twitch_login, 3.0),
    Check("twitch_code", "twitch", ("Код входа Twitch", "Twitch sign-in code"), check_twitch_code, 3.0),
    Check("twitch_code_loop", "twitch", ("Код входа не меняется по кругу", "The sign-in code is stable"), check_twitch_code_loop, 3.0),
    Check("steam", "steam", ("Steam IDLE", "Steam IDLE"), check_steam, 6.0),
    Check("giveaways", "giveaways", ("Раздачи", "Giveaways"), check_giveaways, 8.0),
    *(Check(cid, "network", (f"Доступность {host}", f"{host} reachable"), _net_fn(cid, url, host), NET_PROBE_SECONDS + 1.0) for cid, url, host in NET_TARGETS),
    Check("clock_skew", "network", ("Часы компьютера", "Computer clock"), check_clock, 2 * NET_PROBE_SECONDS + 1.0),
    Check("updates_version", "updates", ("Версия приложения", "App version"), check_updates_version, 3.0),
    Check("updates_pending", "updates", ("Обновление применено до конца", "Update fully applied"), check_updates_pending, 3.0),
    Check("settings_config", "settings", ("Файл настроек config.json", "Settings file config.json"), check_settings, 3.0),
    Check("system_disk", "system", ("Свободное место на диске", "Free disk space"), check_disk, 3.0),
    Check("system_logs", "system", ("Размер журналов", "Log size"), check_logs_size, 3.0),
    Check("system_autostart", "system", ("Автозапуск с Windows", "Autostart with Windows"), check_autostart, 3.0),
    Check("system_errors", "system", ("Ошибки в журнале за час", "Errors in the log, last hour"), check_log_errors, 4.0),
]


def background_checks() -> list[Check]:
    """What the background watch runs: every check except the network ones (slow, and a flaky link is not a breakage).
    Giveaways stay: the readiness query is the quick one, its Task Scheduler answer is cached for 2 minutes and runs hidden, read only."""
    return [entry for entry in CATALOG if entry.area != "network"]


def _unfinished(entry: Check, lang: str, detail: str, status: str = "warn") -> dict:
    return row(entry.id, entry.area, status, entry.title[1 if lang == "en" else 0], detail,
               _t(lang, "Нажмите «Проверить снова». Если повторяется, скопируйте отчёт.", "Press Check again. If it repeats, copy the report."))


async def _guarded(entry: Check, ctx: HealthContext) -> list[dict]:
    try:
        rows = await asyncio.wait_for(entry.fn(ctx), timeout=entry.timeout)
    except asyncio.TimeoutError:
        return [_unfinished(entry, ctx.lang, _t(ctx.lang, "Проверка не успела.", "The check did not finish in time."))]
    except Exception as exc:  # noqa: BLE001 - one broken check must not hide the others
        logger.warning("Health check %s failed: %s", entry.id, exc, exc_info=True)
        return [_unfinished(entry, ctx.lang, f"{type(exc).__name__}: {exc}")]
    return [r if r["area"] == entry.area else {**r, "area": entry.area} for r in rows]


_flight: Optional[tuple[tuple, asyncio.Task]] = None
_last: Optional[tuple[tuple, float, dict]] = None
_generation = 0  # bumped when a fix changes things: a run that began before it must not store its result


async def run_health(ctx: HealthContext, checks: Optional[list[Check]] = None, budget: float = RUN_BUDGET_SECONDS) -> dict:
    """One run at a time: callers that arrive while it is in progress share it, and a result younger than REUSE_SECONDS is handed out again.
    Repeated "Check again" clicks therefore cannot pile up (a check's worker thread outlives its timeout)."""
    global _flight
    entries = list(CATALOG if checks is None else checks)
    key = (ctx.lang, tuple(entry.id for entry in entries))
    if _last and _last[0] == key and time.monotonic() - _last[1] < REUSE_SECONDS:
        return _last[2]
    loop = asyncio.get_running_loop()
    if _flight and _flight[0] == key and not _flight[1].done() and _flight[1].get_loop() is loop:
        task = _flight[1]
    else:
        task = loop.create_task(_shared_run(key, ctx, entries, budget, _generation))
        _flight = (key, task)
    return await asyncio.shield(task)  # a caller that goes away must not cancel the run the others wait for


async def _shared_run(key: tuple, ctx: HealthContext, entries: list[Check], budget: float, generation: int) -> dict:
    global _last
    result = await _run_checks(ctx, entries, budget)
    if generation == _generation:
        _last = (key, time.monotonic(), result)
    return result


async def _run_checks(ctx: HealthContext, entries: list[Check], budget: float) -> dict:
    """All checks at once, each with its own timeout; whatever is still running when the budget ends is reported as unfinished."""
    tasks = {entry.id: asyncio.create_task(_guarded(entry, ctx)) for entry in entries}
    await asyncio.wait(tasks.values(), timeout=budget)
    rows: list[dict] = []
    for entry in entries:
        task = tasks[entry.id]
        if task.done():
            rows.extend(task.result())
        else:
            task.cancel()
            rows.append(_unfinished(entry, ctx.lang, _t(ctx.lang, "Проверка не успела: общее время вышло.", "The check did not finish: the run budget ended.")))
    for task in tasks.values():
        if not task.done():
            await asyncio.gather(task, return_exceptions=True)
    return {"checks": rows, "version": ctx.version, "generatedAt": datetime.now().astimezone().isoformat(timespec="seconds")}


# ---- one-click fixes (POST /api/v1/health/fix) ----

class FixFailed(Exception):
    """A fix action could not do its job; the text is shown to the user, steps (optional) are what they can do by hand."""

    def __init__(self, message: str = "", steps: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.steps = tuple(steps)


class Outcome(NamedTuple):
    message: str
    restart: bool = False  # the result takes effect only after the app restarts
    done: tuple[str, ...] = ()  # what was actually done, short past-tense lines
    steps: tuple[str, ...] = ()  # what is left for the user when the fix did only part


def _no_action(name: str) -> Any:
    raise FixFailed(f"The service did not provide the action {name}.")


@dataclass
class FixActions:
    """What a fix may do. The service hands in its own functions, so nothing here knows about the service or calls it over HTTP.
    The sync ones run in a worker thread; every one raises FixFailed (or anything else, which is logged) when it fails."""
    sign_out_twitch: Callable[[], Awaitable[None]]
    steam_login: Callable[[], Awaitable[None]]
    install_engine: Callable[[], Awaitable[str]]
    enable_autostart: Callable[[], bool]
    reset_settings: Callable[[], Awaitable[None]]
    save_profile_backup: Callable[[], Path]
    list_backups: Callable[[], list[Path]]  # newest first
    stage_restore: Callable[[Path], list[str]]  # ValueError for an archive that cannot be used
    apply_update: Callable[[], Awaitable[tuple[bool, str]]] = lambda: _no_action("apply_update")  # (ok, message) of download + apply
    start_steam: Callable[[], bool] = lambda: _no_action("start_steam")  # True when Steam was asked to start
    flush_dns: Callable[[], str] = lambda: _no_action("flush_dns")  # the tool's output; FixFailed when it fails


@dataclass
class FixContext:
    health: HealthContext
    actions: FixActions
    claim_log_dirs: Callable[[], list[Path]] = lambda: []
    engine_root: Callable[[], Optional[Path]] = lambda: None  # the giveaways engine folder (its browser cache is ours to clear)
    auto: bool = False  # run by the background self-repair: only the parts that need no confirmation


@dataclass(frozen=True)
class Fix:
    id: str
    checks: tuple[str, ...]  # the catalog checks to run again afterwards
    applicable: Callable[[FixContext], Awaitable[Optional[str]]]  # None when it applies now, otherwise why it does not
    run: Callable[[FixContext], Awaitable[Outcome]]


ROTATED_LOG = re.compile(r"^sentinel_service\.log\.\d+$")  # what the rotating handler leaves; never the active sentinel_service.log
CLAIM_LOG_DAYS = 7


def _plain_file(f: Path) -> Optional[os.stat_result]:
    """The file's stat when it is a regular file that is not a link; None for anything else, or when it vanished (logged at debug)."""
    try:
        st = f.stat()
        return st if stat_mod.S_ISREG(st.st_mode) and not f.is_symlink() else None
    except OSError as exc:
        logger.debug("health fix logs_trim: skipped %s: %s", f.name, exc)
        return None


def _rotated_logs(log_dir: Path) -> list[Path]:
    try:
        names = list(log_dir.iterdir())
    except OSError as exc:
        logger.debug("health fix logs_trim: cannot list %s: %s", log_dir.name, exc)
        return []
    return [f for f in names if ROTATED_LOG.match(f.name) and _plain_file(f)]


def _rotated_bytes(log_dir: Path) -> int:
    return sum(st.st_size for st in (_plain_file(f) for f in _rotated_logs(log_dir)) if st)


OLD_LOG = re.compile(r"^sentinel_.+\.log\.old$")  # what the desktop host leaves when it rotates its own logs
BIG_HOST_LOGS = ("sentinel_stdout.log", "sentinel_stderr.log")
BIG_LOG_BYTES = 50 * 1024 ** 2  # the host rotates at 5 MB: a bigger one is left by an older version


def _old_logs(project_dir: Path, log_dir: Path) -> list[Path]:
    found: list[Path] = []
    for folder in dict.fromkeys((project_dir, log_dir)):
        try:
            names = list(folder.iterdir())
        except OSError as exc:
            logger.debug("health fix logs_trim: cannot list %s: %s", folder.name, exc)
            continue
        found.extend(f for f in names if OLD_LOG.match(f.name) and _plain_file(f))
    return found


def _big_host_logs(project_dir: Path) -> list[Path]:
    return [f for f in (project_dir / name for name in BIG_HOST_LOGS) if (st := _plain_file(f)) and st.st_size > BIG_LOG_BYTES]


def _trim_candidates(log_dir: Path, claim_dirs: list[Path], now: datetime, project_dir: Optional[Path] = None, include_big: bool = False) -> list[Path]:
    """Files logs_trim may delete. Without project_dir: rotated service logs and old ClaimOutput logs. With it: also *.log.old,
    and with include_big (a confirmed run) the host's stdout/stderr logs over 50 MB. The active sentinel_service.log is never one of them."""
    found = _rotated_logs(log_dir)
    if project_dir is not None:
        found.extend(_old_logs(project_dir, log_dir))
        if include_big:
            found.extend(_big_host_logs(project_dir))
    cutoff = (now - timedelta(days=CLAIM_LOG_DAYS)).timestamp()
    seen: set[Path] = set()
    for folder in claim_dirs:
        try:
            key = folder.resolve()
            if key in seen or not folder.is_dir():
                continue
            seen.add(key)
            listing = list(folder.glob("ClaimOutput_*.log"))
        except OSError as exc:
            logger.debug("health fix logs_trim: cannot list %s: %s", folder.name, exc)
            continue
        found.extend(f for f in listing if (st := _plain_file(f)) and st.st_mtime < cutoff)
    return found


def _trim(files: list[Path]) -> tuple[int, int, int]:
    """(deleted, bytes freed, failed): one file that cannot be deleted does not stop the rest."""
    deleted = freed = failed = 0
    for f in files:
        try:
            size = f.stat().st_size
            f.unlink()
            deleted, freed = deleted + 1, freed + size
        except OSError as exc:
            failed += 1
            logger.warning("health fix logs_trim: could not delete %s: %s", f.name, exc, exc_info=True)
    return deleted, freed, failed


async def _can_relogin(fc: FixContext) -> Optional[str]:
    if not fc.health.bridge.user_id or OAUTH_CODES.recent() >= CODE_LOOP_COUNT:
        return None
    return _t(fc.health.lang, "Вход в Twitch уже выполнен: сбрасывать нечего.", "Twitch is already signed in: nothing to reset.")


async def _relogin(fc: FixContext) -> Outcome:
    await fc.actions.sign_out_twitch()
    OAUTH_CODES.clear()
    return Outcome(_t(fc.health.lang, "Вход сброшен. Служба запросит новый код, он появится через несколько секунд: нажмите «Проверить снова».",
                      "Sign-in reset. The service will ask for a new code in a few seconds: press Check again."),
                   done=(_t(fc.health.lang, "Вход в Twitch сброшен", "The Twitch sign-in was reset"),),
                   steps=tuple(steps_text(fc.health.lang, ("Введите новый код на twitch.tv/activate.", "Enter the new code at twitch.tv/activate."))))


async def _can_steam_login(fc: FixContext) -> Optional[str]:
    state = await asyncio.to_thread(fc.health.steam_state)
    if state.get("available") and (state.get("community") or {}).get("session") in ("signed_out", "account_mismatch"):
        return None
    return _t(fc.health.lang, "Сессия Steam в порядке или вход сейчас недоступен.", "The Steam session is fine or sign-in is not available now.")


async def _steam_login(fc: FixContext) -> Outcome:
    await fc.actions.steam_login()
    return Outcome(_t(fc.health.lang, "Окно входа в Steam открывается. Войдите и нажмите «Проверить снова».", "The Steam sign-in window is opening. Sign in and press Check again."),
                   done=(_t(fc.health.lang, "Открыто окно входа в Steam", "The Steam sign-in window was opened"),),
                   steps=tuple(steps_text(fc.health.lang, ("Войдите в Steam в открывшемся окне.", "Sign in to Steam in the window that opened."))))


async def _can_reinstall(fc: FixContext) -> Optional[str]:
    if await asyncio.to_thread(fc.health.giveaways_marker):
        return None
    engine = [e for e in (await fc.health.giveaways_readiness()).get("items") or [] if e.get("id") == "engine"]
    if any(e.get("status") != "ok" for e in engine):
        return None
    return _t(fc.health.lang, "Движок раздач установлен.", "The giveaways engine is installed.")


async def _reinstall(fc: FixContext) -> Outcome:
    started = await fc.actions.install_engine()
    if started == "already_running":
        return Outcome(_t(fc.health.lang, "Установка движка уже идёт.", "The engine install is already running."),
                       steps=tuple(steps_text(fc.health.lang, ("Дождитесь конца установки.", "Wait for the install to finish."))))
    return Outcome(_t(fc.health.lang, "Установка движка запущена, это займёт несколько минут. Проверьте позже кнопкой «Проверить снова».",
                      "The engine install is started and takes a few minutes. Check later with Check again."),
                   done=(_t(fc.health.lang, "Запущена установка движка раздач", "The giveaways engine install was started"),),
                   steps=tuple(steps_text(fc.health.lang, ("Через несколько минут нажмите «Проверить снова».", "In a few minutes press Check again."))))


async def _can_repair_autostart(fc: FixContext) -> Optional[str]:
    enabled, command = await asyncio.to_thread(read_autostart)
    if enabled and not _points_here(command, fc.health.project_dir):
        return None
    return _t(fc.health.lang, "Автозапуск выключен или уже указывает на эту копию.", "Autostart is off or already points to this copy.")


async def _repair_autostart(fc: FixContext) -> Outcome:
    if not await asyncio.to_thread(fc.actions.enable_autostart):
        raise FixFailed(_t(fc.health.lang, "Windows не дала записать автозапуск.", "Windows refused to write the autostart entry."))
    return Outcome(_t(fc.health.lang, "Автозапуск теперь указывает на эту копию.", "Autostart now points to this copy."),
                   done=(_t(fc.health.lang, "Автозапуск переписан на эту копию", "Autostart was rewritten to this copy"),))


async def _can_restore_settings(fc: FixContext) -> Optional[str]:
    if settings_error():
        return None
    return _t(fc.health.lang, "Файл настроек читается без ошибок.", "The settings file is read without errors.")


async def _restore_settings(fc: FixContext) -> Outcome:
    t = lambda ru, en: _t(fc.health.lang, ru, en)
    backups = await asyncio.to_thread(fc.actions.list_backups)  # before ours is written, or the newest one would be the damaged file itself
    try:
        saved = await asyncio.to_thread(fc.actions.save_profile_backup)
    except Exception as exc:
        logger.error("health fix settings_restore: the backup of the current settings failed: %s", exc, exc_info=True)
        raise FixFailed(t(f"Копия текущих настроек не сохранилась, ничего не менялось: {exc}", f"The backup of the current settings was not saved, nothing was changed: {exc}")) from exc
    for path in backups:
        try:
            await asyncio.to_thread(fc.actions.stage_restore, path)
        except ValueError as exc:
            logger.warning("health fix settings_restore: %s cannot be used: %s", path.name, exc)
            continue
        return Outcome(t(f"Копия {path.name} подготовлена и применится при перезапуске приложения. Прежние настройки сохранены в {saved.name}.",
                         f"Backup {path.name} is ready and will be applied when the app restarts. The previous settings are saved as {saved.name}."), restart=True,
                       done=(t(f"Подготовлена копия {path.name}", f"Prepared backup {path.name}"), t(f"Прежние настройки сохранены в {saved.name}", f"The previous settings are saved as {saved.name}")))
    await fc.actions.reset_settings()
    note_settings_error(None)  # config.json was just written again
    return Outcome(t(f"Пригодных резервных копий нет: настройки сброшены к заводским. Прежний файл сохранён в {saved.name}.",
                     f"No usable backup: the settings were reset to factory values. The previous file is saved as {saved.name}."),
                   done=(t("Настройки сброшены к заводским", "The settings were reset to factory values"), t(f"Прежний файл сохранён в {saved.name}", f"The previous file is saved as {saved.name}")))


async def _can_trim_logs(fc: FixContext) -> Optional[str]:
    if await asyncio.to_thread(_trim_candidates, fc.health.log_dir, fc.claim_log_dirs(), fc.health.now(), fc.health.project_dir, not fc.auto):
        return None
    return _t(fc.health.lang, "Старых журналов нет: нечего удалять.", "There are no old logs to delete.")


async def _trim_logs(fc: FixContext) -> Outcome:
    t = lambda ru, en: _t(fc.health.lang, ru, en)
    files = await asyncio.to_thread(_trim_candidates, fc.health.log_dir, fc.claim_log_dirs(), fc.health.now(), fc.health.project_dir, not fc.auto)
    deleted, freed, failed = await asyncio.to_thread(_trim, files)
    if failed and not deleted:
        raise FixFailed(t("Ни один файл не удалось удалить: они заняты другой программой.", "No file could be deleted: they are in use by another program."),
                        steps_text(fc.health.lang, ("Закройте Hell Harvest полностью и удалите эти файлы вручную.", "Close Hell Harvest completely and delete these files by hand.")))
    tail = t(f" Не удалось удалить: {failed}.", f" Could not delete: {failed}.") if failed else ""
    steps = steps_text(fc.health.lang, ("Удалите оставшиеся файлы вручную, когда программа закрыта.", "Delete the remaining files by hand while the app is closed.")) if failed else ()
    return Outcome(t(f"Удалено файлов: {deleted}, освобождено {freed / 1024 ** 2:.1f} МБ.", f"Files deleted: {deleted}, {freed / 1024 ** 2:.1f} MB freed.") + tail,
                   done=(t(f"Удалено журналов: {deleted}, освобождено {freed / 1024 ** 2:.1f} МБ", f"Logs deleted: {deleted}, {freed / 1024 ** 2:.1f} MB freed"),), steps=tuple(steps))


# ---- new fixes: updates, Steam, network, disk, errors ----

UPDATE_FILES = ("HellHarvest.update", "TwitchDropsSentinel.update")
ROLLBACK_DAYS = 30
TMP_LEFTOVER_SECONDS = 3600
UPDATE_LEFTOVER_DAYS = 7
CACHE_DIR_NAMES = frozenset({"Cache", "Code Cache", "GPUCache"})
CACHE_SCAN_DEPTH = 4
REPORT_TAIL_LINES = 200


def _mb(size: int) -> str:
    return f"{size / 1024 ** 2:.1f}"


async def _can_apply_pending(fc: FixContext) -> Optional[str]:
    if any([await asyncio.to_thread(_path_exists, fc.health.project_dir / name) for name in UPDATE_FILES]):
        return None
    return _t(fc.health.lang, "Неприменённого обновления нет.", "There is no unapplied update.")


async def _apply_pending(fc: FixContext) -> Outcome:
    t = lambda ru, en: _t(fc.health.lang, ru, en)
    return Outcome(t("Приложение перезапустится и применит скачанное обновление.", "The app restarts and applies the downloaded update."), restart=True,
                   done=(t("Запрошен перезапуск для применения обновления", "A restart was requested to apply the update"),),
                   steps=tuple(steps_text(fc.health.lang, ("Если приложение не запустилось само, откройте его снова.", "If the app does not come back by itself, open it again."))))


async def _can_install_update(fc: FixContext) -> Optional[str]:
    cached = fc.health.cached_update()
    if cached and cached.get("update_available"):
        return None
    return _t(fc.health.lang, "Новой версии нет.", "There is no newer version.")


async def _install_update(fc: FixContext) -> Outcome:
    t = lambda ru, en: _t(fc.health.lang, ru, en)
    ok, message = await fc.actions.apply_update()
    if not ok:
        raise FixFailed(t(f"Обновление не установилось: {message}", f"The update was not installed: {message}"),
                        steps_text(fc.health.lang, ("Скачайте установщик последней версии со страницы релизов и запустите его поверх текущей.", "Download the latest installer from the releases page and run it over the current one.")))
    return Outcome(t("Обновление скачано и применится при перезапуске.", "The update is downloaded and is applied on restart."), restart=True,
                   done=(t("Новая версия скачана и подготовлена", "The new version was downloaded and prepared"),))


async def _can_start_steam(fc: FixContext) -> Optional[str]:
    state = await asyncio.to_thread(fc.health.steam_state)
    if state.get("available") and not (state.get("steam") or {}).get("running"):
        return None
    return _t(fc.health.lang, "Steam уже запущен или модуль Steam IDLE недоступен.", "Steam is already running or the Steam IDLE module is unavailable.")


async def _start_steam(fc: FixContext) -> Outcome:
    t = lambda ru, en: _t(fc.health.lang, ru, en)
    if not await asyncio.to_thread(fc.actions.start_steam):
        raise FixFailed(t("Не удалось запустить Steam.", "Could not start Steam."),
                        steps_text(fc.health.lang, ("Запустите Steam вручную.", "Start Steam by hand.")))
    return Outcome(t("Steam запускается: вход может занять полминуты.", "Steam is starting: the sign-in can take half a minute."),
                   done=(t("Отправлена команда запуска Steam", "Steam was asked to start"),),
                   steps=tuple(steps_text(fc.health.lang, ("Если Steam просит войти, войдите в аккаунт.", "If Steam asks for a sign-in, sign in."))))


async def _can_repair_net(fc: FixContext) -> Optional[str]:
    probes = await asyncio.gather(*(_http_probe(url, NET_PROBE_SECONDS) for _cid, url, _host in NET_TARGETS), return_exceptions=True)
    if any(isinstance(p, BaseException) or p > NET_SLOW_MS for p in probes):
        return None
    return _t(fc.health.lang, "Сеть отвечает нормально: сбрасывать нечего.", "The network answers fine: nothing to reset.")


async def _repair_net(fc: FixContext) -> Outcome:
    t = lambda ru, en: _t(fc.health.lang, ru, en)
    await asyncio.to_thread(fc.actions.flush_dns)
    return Outcome(t("Кэш DNS сброшен, сайты проверены заново.", "The DNS cache was flushed and the sites checked again."),
                   done=(t("Сброшен кэш DNS", "The DNS cache was flushed"),),
                   steps=tuple(steps_text(fc.health.lang, ("Если сайты всё ещё не отвечают, проверьте VPN, прокси и фаервол.", "If the sites still do not answer, check the VPN, proxy and firewall."))))


def _browser_caches(engine_root: Optional[Path]) -> list[Path]:
    """Cache, Code Cache and GPUCache folders inside the engine's data/browser* profiles; never a profile, cookie or login file."""
    found: list[Path] = []
    try:
        profiles = [d for d in (engine_root / "data").glob("browser*") if d.is_dir() and not d.is_symlink()] if engine_root else []
    except OSError as exc:
        logger.debug("health fix disk_cleanup: cannot list the engine data: %s", exc)
        return found
    for top in profiles:
        base_depth = len(top.parts)
        for folder, names, _files in os.walk(top, followlinks=False):
            if len(Path(folder).parts) - base_depth >= CACHE_SCAN_DEPTH:
                names[:] = []
                continue
            for name in [n for n in names if n in CACHE_DIR_NAMES]:
                names.remove(name)
                path = Path(folder) / name
                if not path.is_symlink():
                    found.append(path)
    return found


def _rollback_leftover(project_dir: Path, now: datetime) -> list[Path]:
    folder = project_dir / "data" / "rollback"
    cutoff = (now - timedelta(days=ROLLBACK_DAYS)).timestamp()
    try:
        if not folder.is_dir() or folder.is_symlink():
            return []
        newest = max([folder.stat().st_mtime] + [p.stat().st_mtime for p in folder.iterdir()])
    except OSError as exc:
        logger.debug("health fix disk_cleanup: cannot read the rollback folder: %s", exc)
        return []
    return [folder] if newest < cutoff else []


def _updater_leftovers(project_dir: Path, now: datetime) -> list[Path]:
    tmp_cutoff = now.timestamp() - TMP_LEFTOVER_SECONDS
    update_cutoff = (now - timedelta(days=UPDATE_LEFTOVER_DAYS)).timestamp()
    try:
        names = list(project_dir.iterdir())
    except OSError as exc:
        logger.debug("health fix disk_cleanup: cannot list the app folder: %s", exc)
        return []
    found = []
    for f in names:
        if f.suffix not in (".tmp", ".update") or f.name in UPDATE_FILES or not (st := _plain_file(f)):
            continue  # a pending update (UPDATE_FILES) is never cleaned, whatever its age
        if st.st_mtime < (tmp_cutoff if f.suffix == ".tmp" else update_cutoff):
            found.append(f)
    return found


def _size_of(path: Path) -> int:
    if path.is_dir():
        return sum(st.st_size for f in path.rglob("*") if (st := _plain_file(f)))
    return path.stat().st_size


def _purge(paths: list[Path]) -> tuple[int, int, int]:
    """(deleted, bytes freed, failed) for files and folders; a path that cannot be removed does not stop the rest, a link is never followed."""
    deleted = freed = failed = 0
    for path in paths:
        try:
            size = _size_of(path)
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            deleted, freed = deleted + 1, freed + size
        except OSError as exc:
            failed += 1
            logger.warning("health fix disk_cleanup: could not delete %s: %s", path.name, exc, exc_info=True)
    return deleted, freed, failed


def _disk_groups(fc: FixContext) -> dict[str, list[Path]]:
    now, project = fc.health.now(), fc.health.project_dir
    return {
        "logs": _trim_candidates(fc.health.log_dir, fc.claim_log_dirs(), now, project),
        "rollback": _rollback_leftover(project, now),
        "updater": _updater_leftovers(project, now),
        "browser": _browser_caches(fc.engine_root()),
    }


async def _can_clean_disk(fc: FixContext) -> Optional[str]:
    if any((await asyncio.to_thread(_disk_groups, fc)).values()):
        return None
    return _t(fc.health.lang, "Своих кэшей, которые можно удалить, нет.", "There are no caches of ours to delete.")


async def _clean_disk(fc: FixContext) -> Outcome:
    t = lambda ru, en: _t(fc.health.lang, ru, en)
    groups = await asyncio.to_thread(_disk_groups, fc)
    labels = {"logs": ("Старые журналы", "Old logs"), "rollback": ("Копия отката", "Rollback copy"),
              "updater": ("Остатки обновления", "Update leftovers"), "browser": ("Кэш браузера раздач", "Giveaways browser cache")}
    done: list[str] = []
    total_deleted = total_freed = total_failed = 0
    for key, paths in groups.items():
        if not paths:
            continue
        deleted, freed, failed = await asyncio.to_thread(_purge, paths)
        total_deleted, total_freed, total_failed = total_deleted + deleted, total_freed + freed, total_failed + failed
        if deleted:
            label = t(*labels[key])
            done.append(t(f"{label}: удалено {deleted}, освобождено {_mb(freed)} МБ", f"{label}: {deleted} deleted, {_mb(freed)} MB freed"))
    if total_failed and not total_deleted:
        raise FixFailed(t("Ничего не удалось удалить: файлы заняты другой программой.", "Nothing could be deleted: the files are in use by another program."),
                        steps_text(fc.health.lang, ("Закройте Hell Harvest и повторите.", "Close Hell Harvest and try again.")))
    steps: list[str] = []
    free = await asyncio.to_thread(disk_free_bytes, fc.health.project_dir)
    if free < DISK_WARN_BYTES:
        steps = steps_text(fc.health.lang, ("Своих кэшей больше нет, а места всё ещё мало: откройте «Очистку диска» и удалите лишнее.", "The app has no more caches and space is still low: open Disk Cleanup and remove what you do not need."),
                           ("Удалите игры и программы, которыми не пользуетесь, или перенесите файлы на другой диск.", "Uninstall games and programs you do not use, or move files to another drive."))
    return Outcome(t(f"Удалено: {total_deleted}, освобождено {_mb(total_freed)} МБ.", f"Deleted: {total_deleted}, {_mb(total_freed)} MB freed."),
                   done=tuple(done), steps=tuple(steps))


# error signature (checked on the sanitized log line) -> the fix that answers it; the first match per line, every fix once
_ERROR_SIGNATURES: tuple[tuple[re.Pattern, str], ...] = tuple((re.compile(rx, re.IGNORECASE), fix_id) for rx, fix_id in (
    (r"(twitch|gql|oauth).*(401|unauthori[sz]ed|invalid[ _]oauth|invalid[ _]token)|(401|unauthori[sz]ed).*(twitch|gql)", "twitch_relogin"),
    (r"engine-install-incomplete|(giveaways|engine|движок|раздач).*(not found|missing|enoent|не найден|не установлен)", "giveaways_reinstall"),
    (r"config\.json.*(jsondecode|parse|corrupt|invalid|повреж)|jsondecodeerror.*config", "settings_restore"),
    (r"no space left|enospc|disk full|недостаточно места|winerror 112", "disk_cleanup"),
    (r"getaddrinfo failed|clientconnectorerror|cannot connect to host|name or service not known|winerror 1100[1-4]", "net_repair"),
    (r"steam.*(not running|не запущен)", "steam_start"),
))


def _triage_targets(lines: list[str]) -> list[str]:
    found: list[str] = []
    for line in lines:
        for pattern, fix_id in _ERROR_SIGNATURES:
            if pattern.search(line):
                if fix_id not in found:
                    found.append(fix_id)
                break
    return found


def _error_lines(fc: FixContext) -> list[str]:
    return _recent_error_lines(fc.health.log_dir / "sentinel_service.log", fc.health.now() - timedelta(hours=1)) or []


def _write_report(fc: FixContext) -> Path:
    """A zip with the sanitized tail of the service log, saved next to the app's data. Nothing is uploaded."""
    folder = fc.health.project_dir / "data" / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"hell_harvest_report_{fc.health.now().strftime('%Y%m%d_%H%M%S')}.zip"
    log = fc.health.log_dir / "sentinel_service.log"
    tail = _read_tail(log).splitlines()[-REPORT_TAIL_LINES:] if log.is_file() else []
    text = f"Hell Harvest {fc.health.version}\ngenerated {fc.health.now().isoformat(timespec='seconds')}\n\n" + "\n".join(sanitize(line)[:600] for line in tail)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("report.txt", text)
    return path


async def _can_triage(fc: FixContext) -> Optional[str]:
    if await asyncio.to_thread(_error_lines, fc):
        return None
    return _t(fc.health.lang, "За последний час ошибок в журнале нет.", "There are no errors in the log for the last hour.")


TRIAGE_SAFE_FIXES = frozenset({"net_repair", "disk_cleanup", "steam_start", "giveaways_reinstall", "logs_trim"})  # nothing here signs out or erases settings
_TRIAGE_MANUAL: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {  # a destructive fix is never run without its own confirmation: (button, row)
    "twitch_relogin": (("Войти в Twitch заново", "Sign in to Twitch again"), ("Вход в Twitch", "Twitch sign-in")),
    "settings_restore": (("Восстановить настройки", "Restore the settings"), ("Файл настроек config.json", "Settings file config.json")),
}


async def _triage_errors(fc: FixContext) -> Outcome:
    """Known signatures run the non-destructive fix that answers them (each only when it applies now), any other becomes a manual step;
    with nothing done, a sanitized report is written for the developer."""
    t = lambda ru, en: _t(fc.health.lang, ru, en)
    safe_fc = replace(fc, auto=True)
    targets = _triage_targets(await asyncio.to_thread(_error_lines, fc))
    messages: list[str] = []
    done: list[str] = []
    steps: list[str] = []
    restart = False
    for fix_id in targets:
        if fix_id not in TRIAGE_SAFE_FIXES:
            button, row = _TRIAGE_MANUAL.get(fix_id, (None, None))
            if button:
                steps.append(t(f"Нажмите «{_t('ru', *button)}» в строке «{_t('ru', *row)}».", f"Press “{_t('en', *button)}” in the row “{_t('en', *row)}”."))
            logger.info("health fix errors_triage: %s needs a manual click", fix_id)
            continue
        fix = FIXES[fix_id]
        refusal = await fix.applicable(safe_fc)
        if refusal:
            logger.info("health fix errors_triage: %s skipped (%s)", fix_id, refusal)
            continue
        try:
            outcome = await fix.run(safe_fc)
        except FixFailed as exc:
            logger.warning("health fix errors_triage: %s failed: %s", fix_id, exc)
            messages.append(f"{fix_id}: {exc}")
            steps.extend(exc.steps)
            continue
        messages.append(outcome.message)
        restart = restart or outcome.restart
        done.extend(outcome.done)
        steps.extend(outcome.steps)
    if not done:
        path = await asyncio.to_thread(_write_report, fc)
        rel = path.relative_to(fc.health.project_dir) if path.is_relative_to(fc.health.project_dir) else path.name
        messages.append(t(f"Отчёт сохранён: {rel}. Он никуда не отправлялся.", f"The report is saved: {rel}. It was not uploaded anywhere."))
        done.append(t(f"Сохранён отчёт {rel}", f"Saved the report {rel}"))
        steps.append(t("Отправьте этот файл разработчику, если что-то не работает.", "Send this file to the developer if something does not work."))
    return Outcome(" ".join(messages), restart=restart, done=tuple(done), steps=tuple(dict.fromkeys(steps)))


FIXES: dict[str, Fix] = {fix.id: fix for fix in (
    Fix("twitch_relogin", ("twitch_login", "twitch_code", "twitch_code_loop"), _can_relogin, _relogin),
    Fix("steam_login", ("steam",), _can_steam_login, _steam_login),
    Fix("giveaways_reinstall", ("giveaways",), _can_reinstall, _reinstall),
    Fix("autostart_repair", ("system_autostart",), _can_repair_autostart, _repair_autostart),
    Fix("settings_restore", ("settings_config",), _can_restore_settings, _restore_settings),
    Fix("logs_trim", ("system_logs",), _can_trim_logs, _trim_logs),
    Fix("update_apply_pending", ("updates_pending",), _can_apply_pending, _apply_pending),
    Fix("update_install", ("updates_version",), _can_install_update, _install_update),
    Fix("steam_start", ("steam",), _can_start_steam, _start_steam),
    Fix("net_repair", tuple(cid for cid, _url, _host in NET_TARGETS), _can_repair_net, _repair_net),
    Fix("disk_cleanup", ("system_disk", "system_logs"), _can_clean_disk, _clean_disk),
    Fix("errors_triage", ("system_errors",), _can_triage, _triage_errors),
)}
AUTO_FIXES = frozenset({"net_repair", "logs_trim", "giveaways_reinstall"})  # what the background self-repair may run, whatever a row claims

def system_start_steam() -> bool:
    """Starts the Steam client: the steam:// link first, then SteamExe from the registry. Only a fix runs this (tests hand in a fake)."""
    if sys.platform != "win32":
        raise FixFailed("Steam can be started only on Windows.")
    try:
        os.startfile("steam://open/main")  # type: ignore[attr-defined]
        return True
    except OSError as exc:
        logger.warning("health fix steam_start: the steam:// link did not open: %s", exc)
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", 0, winreg.KEY_READ) as key:
            exe = Path(str(winreg.QueryValueEx(key, "SteamExe")[0]))
    except OSError as exc:
        logger.warning("health fix steam_start: no SteamExe in the registry: %s", exc)
        return False
    if not exe.is_file():
        logger.warning("health fix steam_start: SteamExe %s does not exist", exe.name)
        return False
    subprocess.Popen([str(exe)], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    return True


def system_flush_dns() -> str:
    """ipconfig /flushdns (needs no administrator rights); FixFailed with its output when it fails."""
    if sys.platform != "win32":
        raise FixFailed("Flushing the DNS cache is supported only on Windows.")
    result = subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    output = result.stdout.decode("cp866", errors="replace").strip()
    if result.returncode != 0:
        raise FixFailed(f"ipconfig /flushdns exited with {result.returncode}: {output[:200]}")
    return output


_fix_running = False


def _lines(values: Any) -> list[str]:
    return [sanitize(str(v)) for v in values if str(v).strip()][:MAX_STEPS * 2]


def _log_text(value: Any) -> str:
    """An id from the page, flattened to one short quoted line so it cannot forge a log entry."""
    return repr(str(value)[:40])


async def _recheck(fix: Fix, ctx: HealthContext) -> list[dict]:
    """The related checks again, straight away (not from the 3 s reuse cache), and the cache dropped so the next GET is fresh too."""
    global _last, _flight, _generation
    _generation += 1  # a read already in flight began before the fix: it must not store, and later callers must not join it
    _flight = None
    _last = None
    entries = [entry for entry in CATALOG if entry.id in fix.checks]
    result = await _run_checks(ctx, entries, RUN_BUDGET_SECONDS)
    _last = None
    return result["checks"]


async def run_fix(fix_id: Any, fc: FixContext) -> tuple[int, dict]:
    """(HTTP status, body {ok, message, checks, restart?, done, steps}): 400 unknown id, 409 not applicable now or another fix running, 500 failed, else 200."""
    global _fix_running
    lang = fc.health.lang
    t = lambda ru, en: _t(lang, ru, en)
    fix = FIXES.get(fix_id) if isinstance(fix_id, str) else None
    if fix is None:
        logger.warning("health fix %s: unknown id", _log_text(fix_id))
        return 400, {"ok": False, "message": t("Такого исправления нет.", "No such fix."), "checks": [], "done": [], "steps": []}
    if _fix_running:  # no await between this test and the assignment: two clicks cannot both pass
        logger.info("health fix %s: refused (another fix is running)", fix.id)
        return 409, {"ok": False, "message": t("Другое исправление ещё выполняется.", "Another fix is still running."), "checks": [], "done": [], "steps": []}
    _fix_running = True
    try:
        refusal = await fix.applicable(fc)
        if refusal:
            logger.info("health fix %s: refused (%s)", fix.id, refusal)
            return 409, {"ok": False, "message": refusal, "checks": [], "done": [], "steps": []}
        ok, restart, done, steps = True, False, [], []
        try:
            outcome = await fix.run(fc)
            message, restart, done, steps = sanitize(outcome.message), outcome.restart, _lines(outcome.done), _lines(outcome.steps)
            logger.info("health fix %s: ok (%s)", fix.id, message)
        except FixFailed as exc:
            ok, message, steps = False, sanitize(str(exc)), _lines(exc.steps)
            logger.warning("health fix %s: failed (%s)", fix.id, message, exc_info=True)
        except Exception as exc:  # noqa: BLE001 - the panel must get an answer, the log gets the traceback
            ok, message = False, sanitize(t(f"Не удалось: {type(exc).__name__}: {exc}", f"Failed: {type(exc).__name__}: {exc}"))
            logger.error("health fix %s: failed (%s)", fix.id, message, exc_info=True)
        checks = await _recheck(fix, fc.health)
        return (200 if ok else 500), {"ok": ok, "message": message, "checks": checks, "restart": restart, "done": done, "steps": steps}
    except Exception as exc:  # noqa: BLE001 - a crash in the applicability test or the recheck
        logger.error("health fix %s: crashed: %s", fix.id, exc, exc_info=True)
        return 500, {"ok": False, "message": sanitize(t(f"Исправление не выполнено: {type(exc).__name__}: {exc}", f"The fix did not run: {type(exc).__name__}: {exc}")), "checks": [], "done": [], "steps": []}
    finally:
        _fix_running = False


# ---- background self-repair ----

AUTO_FIRST_DELAY_SECONDS = 60
AUTO_INTERVAL_SECONDS = 600
AUTO_FIX_COOLDOWN_SECONDS = 3600
AUTO_RESULTS_KEPT = 20


class AutoRepair:
    """Every 10 minutes (the first pass 60 s after the start) runs the catalog and, for each non-ok row whose fix is marked auto and is on the
    AUTO_FIXES whitelist, runs that fix: at most once per fix per hour, nothing asked. The last 20 results are kept for GET /api/v1/health."""

    def __init__(self, run_checks: Callable[[], Awaitable[dict]], run_one: Callable[[str], Awaitable[tuple[int, dict]]], enabled: Callable[[], bool],
                 notify: Callable[[str, str], Any], lang: Callable[[], str], clock: Callable[[], float] = time.time) -> None:
        self._run_checks, self._run_one, self._enabled, self._notify, self._lang, self._clock = run_checks, run_one, enabled, notify, lang, clock
        self._next = clock() + AUTO_FIRST_DELAY_SECONDS
        self._last_run: dict[str, float] = {}
        self._results: deque[dict] = deque(maxlen=AUTO_RESULTS_KEPT)

    def results(self) -> list[dict]:
        return list(self._results)

    async def tick(self) -> list[dict]:
        """Called about once a second: does a pass when it is due; returns the results added by it."""
        now = self._clock()
        if now < self._next:
            return []
        self._next = now + AUTO_INTERVAL_SECONDS
        if not self._enabled():
            return []
        try:
            checks = (await self._run_checks()).get("checks") or []
        except Exception as exc:  # noqa: BLE001 - the loop must survive a failed catalog run
            logger.error("Auto repair: the catalog run failed: %s", exc, exc_info=True)
            return []
        added: list[dict] = []
        for fix_id in self._due_fixes(checks, now):
            record = await self._run(fix_id, now)
            if record:  # a refusal (409) did nothing, so it must not block the fix for an hour
                self._last_run[fix_id] = now
                added.append(record)
        return added

    def _due_fixes(self, checks: list[dict], now: float) -> list[str]:
        due: list[str] = []
        for entry in checks:
            spec = entry.get("fix") or {}
            fix_id = spec.get("id")
            if entry.get("status") == "ok" or spec.get("auto") is not True or fix_id not in AUTO_FIXES or fix_id in due:
                continue
            if now - self._last_run.get(fix_id, float("-inf")) >= AUTO_FIX_COOLDOWN_SECONDS:
                due.append(fix_id)
        return due

    async def _run(self, fix_id: str, now: float) -> Optional[dict]:
        """The recorded result, or None when the fix refused (it no longer applies, or another fix was running): nothing happened."""
        lang = self._lang()
        try:
            status, body = await self._run_one(fix_id)
        except Exception as exc:  # noqa: BLE001 - one broken fix must not stop the others
            logger.error("Auto repair %s crashed: %s", fix_id, exc, exc_info=True)
            status, body = 500, {"ok": False, "message": f"{type(exc).__name__}: {exc}", "done": []}
        if status == 409:
            logger.info("Auto repair %s: skipped (%s)", fix_id, body.get("message"))
            return None
        ok = status == 200 and body.get("ok") is True
        record = {"at": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"), "id": fix_id, "ok": ok,
                  "message": sanitize(str(body.get("message") or "")), "done": [sanitize(str(d)) for d in body.get("done") or []]}
        self._results.append(record)
        logger.info("Auto repair %s: %s (%s)", fix_id, "ok" if ok else f"not done, HTTP {status}", record["message"])
        if ok and record["done"]:
            try:
                self._notify(f"{fix_id}:{int(now)}", _t(lang, "Исправлено автоматически: ", "Fixed automatically: ") + "; ".join(record["done"]))
            except Exception as exc:  # noqa: BLE001 - a toast failure is no reason to lose the result
                logger.warning("Auto repair: the notification failed: %s", exc, exc_info=True)
        return record
