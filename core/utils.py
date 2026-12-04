from __future__ import annotations

import io
import os
import re
import sys
import json
import random
import string
import asyncio
import logging
import traceback
import webbrowser
from enum import Enum
from pathlib import Path
from functools import wraps
from contextlib import suppress
from functools import cached_property
from datetime import datetime, timedelta, timezone
from collections import abc, OrderedDict
from typing import Any, Literal, Callable, Generic, Mapping, TypeVar, ParamSpec, cast

from yarl import URL

from exceptions import ExitRequest, ReloadRequest
from constants import IS_PACKAGED, JsonType, PriorityMode
from constants import _resource_path as resource_path  # noqa


_T = TypeVar("_T")  # type
_D = TypeVar("_D")  # default
_P = ParamSpec("_P")  # params
_JSON_T = TypeVar("_JSON_T", bound=Mapping[Any, Any])
logger = logging.getLogger("TwitchDrops")


async def first_to_complete(coros: abc.Iterable[abc.Coroutine[Any, Any, _T]]) -> _T:
    # In Python 3.11, we need to explicitly wrap awaitables
    tasks = [asyncio.ensure_future(coro) for coro in coros]
    done: set[asyncio.Task[Any]]
    pending: set[asyncio.Task[Any]]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    return await next(iter(done))


def chunk(to_chunk: abc.Iterable[_T], chunk_length: int) -> abc.Generator[list[_T], None, None]:
    list_to_chunk = list(to_chunk)
    for i in range(0, len(list_to_chunk), chunk_length):
        yield list_to_chunk[i:i + chunk_length]


def format_traceback(exc: BaseException, **kwargs: Any) -> str:
    """
    Like `traceback.print_exc` but returns a string. Uses the passed-in exception.
    Any additional `**kwargs` are passed to the underlaying `traceback.format_exception`.
    """
    return ''.join(traceback.format_exception(type(exc), exc, **kwargs))


def lock_file(path: Path) -> tuple[bool, io.TextIOWrapper]:
    file = path.open('w', encoding="utf8")
    file.write('ツ')
    file.flush()
    if sys.platform == "win32":
        import msvcrt
        try:
            # we need to lock at least one byte for this to work
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, max(path.stat().st_size, 1))
        except Exception:
            return False, file
        return True, file
    if sys.platform in ("linux", "darwin"):
        import fcntl
        try:
            fcntl.lockf(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            return False, file
        return True, file
    # for unsupported systems, just always return True
    return True, file


def json_minify(data: JsonType | list[JsonType]) -> str:
    """
    Returns minified JSON for payload usage.
    """
    return json.dumps(data, separators=(',', ':'))


def timestamp(string: str) -> datetime:
    try:
        return datetime.strptime(string, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.strptime(string, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def isonow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", 'Z')


CHARS_ASCII = string.ascii_letters + string.digits
CHARS_HEX_LOWER = string.digits + "abcdef"
CHARS_HEX_UPPER = string.digits + "ABCDEF"


def create_nonce(chars: str, length: int) -> str:
    return ''.join(random.choices(chars, k=length))


def deduplicate(iterable: abc.Iterable[_T]) -> list[_T]:
    return list(OrderedDict.fromkeys(iterable).keys())


def task_wrapper(
    afunc: abc.Callable[_P, abc.Coroutine[Any, Any, _T]] | None = None, *, critical: bool = False
):
    def decorator(
        afunc: abc.Callable[_P, abc.Coroutine[Any, Any, _T]]
    ) -> abc.Callable[_P, abc.Coroutine[Any, Any, _T]]:
        @wraps(afunc)
        async def wrapper(*args: _P.args, **kwargs: _P.kwargs):
            try:
                await afunc(*args, **kwargs)
            except (ExitRequest, ReloadRequest):
                pass
            except Exception:
                logger.exception(f"Exception in {afunc.__name__} task")
                if critical:
                    # critical task's death should trigger a termination.
                    # there isn't an easy and sure way to obtain the Twitch instance here,
                    # but we can improvise finding it
                    from twitch import Twitch  # cyclic import
                    probe = args and args[0] or None  # extract from 'self' arg
                    if isinstance(probe, Twitch):
                        probe.close()
                    elif probe is not None:
                        probe = getattr(probe, "_twitch", None)  # extract from '_twitch' attr
                        if isinstance(probe, Twitch):
                            probe.close()
                raise  # raise up to the wrapping task
        return wrapper
    if afunc is None:
        return decorator
    return decorator(afunc)


_SPAWNED: set[asyncio.Task] = set()


def _spawn_done(task: asyncio.Task) -> None:
    _SPAWNED.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.error("Background task %s failed: %r", task.get_name(), task.exception(), exc_info=task.exception())


def spawn(coro: abc.Coroutine[Any, Any, Any]) -> asyncio.Task:
    """create_task for fire-and-forget work: the event loop keeps only a weak reference, so hold a strong one until it ends."""
    task = asyncio.create_task(coro)
    _SPAWNED.add(task)
    task.add_done_callback(_spawn_done)
    return task


def invalidate_cache(instance, *attrnames):
    """
    To be used to invalidate `functools.cached_property`.
    """
    for name in attrnames:
        with suppress(AttributeError):
            delattr(instance, name)


def _serialize(obj: Any) -> Any:
    # convert data
    d: int | str | float | list[Any] | JsonType
    if isinstance(obj, datetime):
        if obj.tzinfo is None:
            # assume naive objects are UTC
            obj = obj.replace(tzinfo=timezone.utc)
        d = obj.timestamp()
    elif isinstance(obj, set):
        d = list(obj)
    elif isinstance(obj, Enum):
        # NOTE: IntEnum cannot be used, as it will get serialized as a plain integer,
        # then loaded back as an integer as well.
        d = obj.value
    elif isinstance(obj, URL):
        d = str(obj)
    else:
        raise TypeError(obj)
    # store with type
    return {
        "__type": type(obj).__name__,
        "data": d,
    }


_MISSING = object()
SERIALIZE_ENV: dict[str, Callable[[Any], object]] = {
    "set": set,
    "URL": URL,
    "PriorityMode": PriorityMode,
    "datetime": lambda d: datetime.fromtimestamp(d, timezone.utc),
}


def _remove_missing(obj: JsonType) -> JsonType:
    # this modifies obj in place, but we return it just in case
    for key, value in obj.copy().items():
        if value is _MISSING:
            del obj[key]
        elif isinstance(value, dict):
            _remove_missing(value)
            if not value:
                # the dict is empty now, so remove it's key entirely
                del obj[key]
    return obj


def _deserialize(obj: JsonType) -> Any:
    if "__type" in obj:
        obj_type = obj["__type"]
        if obj_type in SERIALIZE_ENV:
            return SERIALIZE_ENV[obj_type](obj["data"])
        else:
            return _MISSING
    return obj


def merge_json(obj: JsonType, template: Mapping[Any, Any]) -> None:
    # NOTE: This modifies object in place
    for k, v in list(obj.items()):
        if k not in template:
            # unknown key: overwrite from template
            del obj[k]
        elif type(v) is not type(template[k]):
            # types don't match: overwrite from template
            obj[k] = template[k]
        elif isinstance(v, dict):
            assert isinstance(template[k], dict)
            merge_json(v, template[k])
    # ensure the object is not missing any keys
    for k in template.keys():
        if k not in obj:
            obj[k] = template[k]


def json_load(path: Path, defaults: _JSON_T, *, merge: bool = True) -> _JSON_T:
    new_path: Path = path.with_name(f"{path.name}.new")
    combined: JsonType | None = None
    # try new file first
    if new_path.exists():
        try:
            with new_path.open('r', encoding="utf-8-sig") as file:
                combined = _remove_missing(json.load(file, object_hook=_deserialize))
        except json.JSONDecodeError:
            # remove invalid file
            new_path.unlink()
    # try the old file
    if combined is None and path.exists():
        with path.open('r', encoding="utf-8-sig") as file:
            combined = _remove_missing(json.load(file, object_hook=_deserialize))
    # handle defaults and merging
    if combined is None:
        combined = dict(defaults)  # always make a copy of defaults
    elif merge:
        merge_json(combined, dict(defaults))
    return cast(_JSON_T, combined)


def json_save(path: Path, contents: Mapping[Any, Any], *, sort: bool = False) -> None:
    new_path: Path = path.with_name(f"{path.name}.new")
    with new_path.open('w', encoding="utf8") as file:
        json.dump(contents, file, default=_serialize, sort_keys=sort, indent=4)
    new_path.replace(path)


def webopen(url: URL | str):
    url_str = str(url)
    if os.environ.get("SENTINEL_NO_BROWSER") == "1":
        logger.warning("SENTINEL_NO_BROWSER: not opening %s", url_str)
        return
    if IS_PACKAGED and sys.platform == "linux":
        # https://pyinstaller.org/en/stable/
        # runtime-information.html#ld-library-path-libpath-considerations
        # NOTE: All 4 cases need to be handled here: either of the two values can be there or not.
        ld_env = "LD_LIBRARY_PATH"
        ld_path_curr = os.environ.get(ld_env)
        ld_path_orig = os.environ.get(f"{ld_env}_ORIG")
        if ld_path_orig is not None:
            os.environ[ld_env] = ld_path_orig
        elif ld_path_curr is not None:
            # pop current
            os.environ.pop(ld_env)

        webbrowser.open_new_tab(url_str)

        if ld_path_curr is not None:
            os.environ[ld_env] = ld_path_curr
        elif ld_path_orig is not None:
            # pop original
            os.environ.pop(ld_env)
    else:
        webbrowser.open_new_tab(url_str)


class ExponentialBackoff:
    def __init__(
        self,
        *,
        base: float = 2,
        variance: float | tuple[float, float] = 0.1,
        shift: float = 0,
        maximum: float = 300,
    ):
        if base <= 1:
            raise ValueError("Base has to be greater than 1")
        self.steps: int = 0
        self.base: float = float(base)
        self.shift: float = float(shift)
        self.maximum: float = float(maximum)
        self.variance_min: float
        self.variance_max: float
        if isinstance(variance, tuple):
            self.variance_min, self.variance_max = variance
        else:
            self.variance_min = 1 - variance
            self.variance_max = 1 + variance

    @property
    def exp(self) -> int:
        return max(0, self.steps - 1)

    def __iter__(self) -> abc.Iterator[float]:
        return self

    def __next__(self) -> float:
        value: float = (
            pow(self.base, self.steps)
            * random.uniform(self.variance_min, self.variance_max)
            + self.shift
        )
        if value > self.maximum:
            return self.maximum
        # NOTE: variance can cause the returned value to be lower than the previous one already,
        # so this should be safe to move past the first return,
        # to prevent the exponent from getting very big after reaching max and many iterations
        self.steps += 1
        return value

    def reset(self) -> None:
        self.steps = 0


class RateLimiter:
    def __init__(self, *, capacity: int, window: int):
        self.total: int = 0
        self.concurrent: int = 0
        self.window: int = window
        self.capacity: int = capacity
        self._reset_task: asyncio.Task[None] | None = None
        self._cond: asyncio.Condition = asyncio.Condition()

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.concurrent}/{self.total}/{self.capacity})"

    def __del__(self) -> None:
        if self._reset_task is not None:
            self._reset_task.cancel()

    def _can_proceed(self) -> bool:
        return max(self.total, self.concurrent) < self.capacity

    async def __aenter__(self):
        async with self._cond:
            await self._cond.wait_for(self._can_proceed)
            self.total += 1
            self.concurrent += 1
            if self._reset_task is None:
                self._reset_task = asyncio.create_task(self._rtask())

    async def __aexit__(self, exc_type, exc, tb):
        self.concurrent -= 1
        async with self._cond:
            self._cond.notify(self.capacity - self.concurrent)

    async def _reset(self) -> None:
        if self._reset_task is not None:
            self._reset_task = None
        async with self._cond:
            self.total = 0
            if self.concurrent < self.capacity:
                self._cond.notify(self.capacity - self.concurrent)

    async def _rtask(self) -> None:
        await asyncio.sleep(self.window)
        await self._reset()


class AwaitableValue(Generic[_T]):
    def __init__(self):
        self._value: _T
        self._event = asyncio.Event()

    def has_value(self) -> bool:
        return self._event.is_set()

    def wait(self) -> abc.Coroutine[Any, Any, Literal[True]]:
        return self._event.wait()

    def get_with_default(self, default: _D) -> _T | _D:
        if self._event.is_set():
            return self._value
        return default

    async def get(self) -> _T:
        await self._event.wait()
        return self._value

    def set(self, value: _T) -> None:
        self._value = value
        self._event.set()

    def clear(self) -> None:
        self._event.clear()


class Game:
    SPECIAL_GAME_IDS: set[int] = {509663, 509672}

    def __init__(self, data: JsonType):
        if not isinstance(data, dict):
            data = {}
        raw_id = data.get("id", 0)
        try:
            self.id: int = int(raw_id)
        except (ValueError, TypeError):
            self.id = 0
        name_val = data.get("displayName") or data.get("name") or "Unknown Game"
        self.name: str = str(name_val)
        if "slug" in data:
            self.slug = data["slug"]

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"Game({self.id}, {self.name})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, self.__class__):
            return self.id == other.id
        return NotImplemented

    def __hash__(self) -> int:
        return self.id

    @cached_property
    def slug(self) -> str:
        """
        Converts the game name into a slug, useable for the GQL API.
        """
        # remove specific characters
        slug_text = re.sub(r'\'', '', self.name.lower())
        # remove non alpha-numeric characters
        slug_text = re.sub(r'\W+', '-', slug_text)
        # strip and collapse dashes
        slug_text = re.sub(r'-{2,}', '-', slug_text.strip('-'))
        return slug_text

    def is_special(self) -> bool:
        return self.id in self.SPECIAL_GAME_IDS

# Canonical Game Title Normalization & Fuzzy Matcher
_ROMAN_MAP = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10"}
_SEQUEL_NUMS = {"0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "zero"}

def clean_title(title: str) -> str:
    """Normalize title for safe matching: lowercase, strip punctuation and extra spaces."""
    if not title:
        return ""
    t = re.sub(r"[\':;!?,.\-_/\\()[\]]", ' ', title.lower())
    return ' '.join(t.split())

def smart_game_match(candidate: str, target: str) -> bool:
    """
    Intelligent fuzzy matcher for game names:
    - Case-insensitive & punctuation agnostic
    - Strict version guard: 'Path of Exile' NEVER matches 'Path of Exile 2'
    - Subtitle friendly: 'Hunt: Showdown' matches 'Hunt: Showdown 1896'
    - Roman numeral normalization: 'Space Marine II' matches 'Space Marine 2'
    """
    if not candidate or not target:
        return False
    c_clean = clean_title(candidate)
    t_clean = clean_title(target)
    if c_clean == t_clean:
        return True
    c_tokens = [_ROMAN_MAP.get(tok, tok) for tok in c_clean.split()]
    t_tokens = [_ROMAN_MAP.get(tok, tok) for tok in t_clean.split()]
    c_ver = next((tok for tok in c_tokens if tok in _SEQUEL_NUMS), None)
    t_ver = next((tok for tok in t_tokens if tok in _SEQUEL_NUMS), None)
    if c_ver != t_ver:
        return False
    c_norm = " ".join(c_tokens)
    t_norm = " ".join(t_tokens)
    if c_norm.startswith(t_norm) or t_norm.startswith(c_norm):
        return True
    if re.search(r"\b" + re.escape(t_norm) + r"\b", c_norm) or re.search(r"\b" + re.escape(c_norm) + r"\b", t_norm):
        return True
    return False


def known_game_titles(inventory) -> set[str]:
    """clean_title of every game the engine inventory has a campaign for: the one source of known_titles, engine and UI."""
    return {clean_title(getattr(c.game, "name", "") or "") for c in inventory or [] if getattr(c, "game", None)}


def list_entry_matches(name: str, entry: str, known_titles) -> bool:
    """A queue or exclusion entry vs a game. An entry that is itself the exact name (clean_title) of a game Twitch lists
    means that game only: "World of Tanks" never takes "World of Tanks Console". Any other entry matches as
    smart_game_match, so an older short entry ("Hunt: Showdown") still finds the full title."""
    if clean_title(entry) in known_titles:
        return clean_title(name) == clean_title(entry)
    return smart_game_match(name, entry)


def trophies_show_completed(journal_text: str, game_name: str, campaign_name: str, drop_names: list) -> bool:
    """True when every drop of this very campaign is journaled as claimed.

    Drop names repeat from one campaign step to the next ("Dragonfire 9 - #6/7" and "#7/7" give the same
    chests), so the campaign name has to be on the same journal line, not just the game and the drop name."""
    game, campaign = game_name.lower(), campaign_name.lower()
    if not drop_names or not campaign:
        return False
    claimed_lines = [
        line for line in journal_text.lower().splitlines()
        if ("забран" in line or "✅" in line) and game in line and campaign in line
    ]
    return all(any(str(drop).lower() in line for line in claimed_lines) for drop in drop_names)


_WATCH_ESTIMATE_WARNED: set = set()


def campaign_remaining_watch_minutes(camp) -> int | None:
    """Minutes of watching still needed to get what can still be earned in a campaign, or None when unknown.
    Only drops that can still be earned before the campaign ends count (the engine's _can_earn_within, plus drops
    awaiting their claim and later links of a precondition chain); expired or impossible ones are ignored. Independent drops accrue together, so the answer
    is the longest chain: own minutes (never below 0) plus the longest chain of the drops it needs (claimed ones are 0).
    An estimate: a drop that starts later is treated as parallel. Logs a failure once per campaign (runs every poll)."""
    try:
        now = datetime.now(timezone.utc)
        drops = list(camp.drops)
        counted = {d.id for d in drops if d._can_earn_within(camp.ends_at)}
        grew = True
        while grew:  # also: a drop watched in full that awaits its claim (0 left), and a later link whose predecessor is unclaimed
            grew = False
            for d in drops:
                if d.id in counted or d.is_claimed or d.ends_at <= now or d.starts_at >= camp.ends_at:
                    continue
                waits_for_claim = d.required_minutes > 0 and d.remaining_minutes <= 0
                chained = bool(d.precondition_drops) and all(
                    camp.timed_drops[pid].is_claimed or pid in counted for pid in d.precondition_drops)
                if waits_for_claim or chained:
                    counted.add(d.id)
                    grew = True

        def chain(drop) -> int:
            own = 0 if drop.is_claimed else max(0, drop.remaining_minutes)
            return own + max((chain(camp.timed_drops[pid]) for pid in drop.precondition_drops), default=0)

        return max((chain(d) for d in drops if d.id in counted), default=None)
    except Exception as exc:
        key = getattr(camp, "id", None) or getattr(camp, "name", "?")
        if key not in _WATCH_ESTIMATE_WARNED:
            _WATCH_ESTIMATE_WARNED.add(key)
            logger.warning("Campaign %s: remaining watch time unknown: %s", getattr(camp, "name", "?"), exc, exc_info=True)
        return None


def queue_deadline_risks(rows: list, now: datetime) -> list:
    """Queue campaigns that will close before the queue reaches and finishes them.

    rows: dicts in queue order, {"key", "game", "ends_at" (aware datetime), "watch_minutes" (int or None)}.
    Games are farmed one at a time, so a game waits for the watching still needed by every game above it
    (per game the longest of its campaigns: one game's campaigns accrue together). A row with unknown
    watching adds nothing and is never flagged. An estimate, never a promise.
    Returns dicts {"key", "game", "watch_minutes", "ahead_minutes", "minutes_left", "alone"} for the late
    rows; alone=True when the campaign cannot be finished even if it starts right now."""
    risks: list = []
    ahead = 0
    order: list = []
    by_game: dict = {}
    for row in rows:
        game = row["game"]
        if game not in by_game:
            by_game[game] = []
            order.append(game)
        by_game[game].append(row)
    for game in order:
        longest = 0
        for row in by_game[game]:
            watch = row.get("watch_minutes")
            if watch is None or watch <= 0:
                continue
            minutes_left = (row["ends_at"] - now).total_seconds() / 60
            if minutes_left <= 0:
                continue  # closed: the engine will not watch it, so it holds nobody up
            longest = max(longest, watch)
            if ahead + watch > minutes_left:
                risks.append({
                    "key": row["key"], "game": game, "watch_minutes": watch, "ahead_minutes": ahead,
                    "minutes_left": int(minutes_left), "alone": watch > minutes_left,
                })
        ahead += longest
    return risks


IDLE_WAITS = (120, 300, 600, 900)  # seconds between inventory reloads while nothing can be farmed


class IdleBackoff:
    """IDLE standby wait: grows 120 -> 300 -> 600 -> 900 s on consecutive idle cycles, reset() when farming is possible again."""

    def __init__(self) -> None:
        self._step = 0

    def current(self) -> int:
        return IDLE_WAITS[self._step]

    def advance(self) -> None:
        self._step = min(self._step + 1, len(IDLE_WAITS) - 1)

    def reset(self) -> None:
        self._step = 0


def format_minutes_ru(minutes: float) -> str:
    """'2 ч 05 мин', '45 мин', '3 дн 4 ч' for toasts and logs."""
    total = max(0, int(round(minutes)))
    days, rest = divmod(total, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days} дн {hours} ч"
    if hours:
        return f"{hours} ч {mins:02d} мин"
    return f"{mins} мин"


def campaign_farmability(camp, horizon: timedelta = timedelta(hours=1)) -> tuple:
    """(farmable, reason) for a campaign the engine knows. The same test that decides wanted_games
    (can_earn_within the next hour), plus a human reason when it fails, so the UI never has to guess."""
    now = datetime.now(timezone.utc)
    if camp.can_earn_within(now + horizon):
        return True, ""
    if camp.finished:
        return False, "все награды уже получены"
    if not camp._valid or camp.ends_at <= now:
        return False, "кампания закончилась"
    if camp.starts_at >= now + horizon:
        return False, "кампания ещё не началась"
    if camp.has_badge_or_emote and not camp.badges_wanted:
        return False, ("награды — значки или смайлы Twitch: фармятся для игр в очереди "
                       "или при включённом «Фармить кампании со значками» в настройках")
    if not camp.eligible:
        return False, "кампания требует привязки аккаунта игры или отключена в настройках"
    return False, "ни один дроп нельзя заработать сейчас: все получены или не выполнены условия"
