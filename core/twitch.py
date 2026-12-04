from __future__ import annotations

import json
import random
import asyncio
import logging
from time import monotonic, time
from copy import deepcopy
from itertools import chain
from functools import partial
from collections import abc, deque, OrderedDict
from datetime import datetime, timedelta, timezone
from contextlib import suppress, asynccontextmanager
from typing import Any, Literal, Final, NoReturn, Optional, overload, cast, TYPE_CHECKING

import aiohttp
import http.cookies
from yarl import URL

if "partitioned" not in http.cookies.Morsel._reserved:
    http.cookies.Morsel._reserved["partitioned"] = "Partitioned"

from translate import _
import reward_campaigns
import reward_watch
from gui_headless import HeadlessGUIManager as GUIManager, STATE_BRIDGE
from channel import Channel
from websocket import WebsocketPool
from inventory import DropsCampaign
from exceptions import (
    ExitRequest,
    GQLException,
    ReloadRequest,
    LoginException,
    MinerException,
    RequestInvalid,
    CaptchaRequired,
    RequestException,
)
from utils import (
    Game,
    CHARS_HEX_LOWER,
    chunk,
    timestamp,
    create_nonce,
    task_wrapper,
    RateLimiter,
    AwaitableValue,
    ExponentialBackoff,
)
from constants import (
    CALL,
    CAPPED_DROP_MEMORY,
    MAX_INT,
    DUMP_PATH,
    COOKIES_PATH,
    MAX_CHANNELS,
    GQL_QUERIES,
    WATCH_INTERVAL,
    State,
    ClientType,
    PriorityMode,
    WebsocketTopic,
)

if TYPE_CHECKING:
    from utils import Game
    from gui import LoginForm
    from channel import Stream
    from settings import Settings
    from inventory import TimedDrop
    from constants import ClientInfo, JsonType, GQLOperation


import re

from utils import smart_game_match, list_entry_matches, known_game_titles, clean_title, IdleBackoff
from dpapi import load_cookie_jar, save_cookie_jar
from android_login import auth_client_name, client_for_jar
_clean_game_str = clean_title

logger = logging.getLogger("TwitchDrops")
_CATALOG_TASK: "asyncio.Task[None] | None" = None  # one catalog poller per process
# TV-client fallback (the dashboard comes back empty for it): campaigns are discovered through live drops channels
TV_DISCOVERY_INTERVAL = 30 * 60  # seconds between passes
DISCOVERY_RETRY_AFTER = 5 * 60  # an incomplete or failed pass is retried this soon, not on every 2-minute sync
TV_DISCOVERY_MAX_GAMES = 12  # games looked at per pass
TV_DISCOVERY_MAX_CHANNELS = 8  # live channels per game
REWARD_FAILED_BEATS = 3  # failed beats in a row before the channel is put on cooldown
REWARD_NO_PROGRESS_SECONDS = 600.0  # a reward watched this long without any Twitch progress is reported once
REWARD_STALL_SECONDS = 900.0  # no good beat for this long: the reward campaign is dropped and the choice re-evaluated
CATEGORY_LOOKUPS_PER_CYCLE = 3
CATEGORY_LOOKUP_TIMEOUT = 8.0  # seconds for one lookup, no retries
CATEGORY_CYCLE_BUDGET = 20.0  # seconds for a whole cycle of lookups
gql_logger = logging.getLogger("TwitchDrops.gql")


class SkipExtraJsonDecoder(json.JSONDecoder):
    def decode(self, s: str, *args):
        # skip whitespace check
        obj, end = self.raw_decode(s)
        return obj


SAFE_LOADS = lambda s: json.loads(s, cls=SkipExtraJsonDecoder)


class _AuthState:
    def __init__(self, twitch: Twitch):
        self._twitch: Twitch = twitch
        self._lock = asyncio.Lock()
        self._logged_in = asyncio.Event()
        self.user_id: int
        self.device_id: str
        self.session_id: str
        self.access_token: str
        self.client_version: str

    def _hasattrs(self, *attrs: str) -> bool:
        return all(hasattr(self, attr) for attr in attrs)

    def _delattrs(self, *attrs: str) -> None:
        for attr in attrs:
            if hasattr(self, attr):
                delattr(self, attr)

    def invalidate(self, *, delete_cookies: bool = False) -> None:
        self._delattrs("access_token", "user_id")
        self._logged_in.clear()
        self._twitch.gui.help._invalidate_button.config(state="disabled")
        if delete_cookies:
            session = self._twitch._session
            if session is not None:
                jar = cast(aiohttp.CookieJar, session.cookie_jar)
                jar.clear()
                COOKIES_PATH.unlink(missing_ok=True)

    def clear(self) -> None:
        self._delattrs(
            "user_id",
            "device_id",
            "session_id",
            "access_token",
            "client_version",
        )
        self._logged_in.clear()
        self._twitch.gui.help._invalidate_button.config(state="disabled")

    def _fall_back_to_tv(self, client_info: ClientInfo, session: aiohttp.ClientSession) -> ClientInfo:
        """A saved android login Twitch no longer accepts: the device-code sign-in (TV client) takes over, with its own user agent."""
        if client_info is not ClientType.ANDROID_APP:
            return client_info
        logger.warning("The saved android client login is not usable: signing in with the TV client instead")
        self._twitch._client_type = ClientType.SMARTBOX
        session.headers["User-Agent"] = ClientType.SMARTBOX.USER_AGENT
        return ClientType.SMARTBOX

    async def _oauth_login(self) -> str:
        login_form: LoginForm = self._twitch.gui.login
        client_info: ClientInfo = self._twitch._client_type
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "Accept-Language": "en-US",
            "Cache-Control": "no-cache",
            "Client-Id": client_info.CLIENT_ID,
            "Host": "id.twitch.tv",
            "Origin": str(client_info.CLIENT_URL),
            "Pragma": "no-cache",
            "Referer": str(client_info.CLIENT_URL),
            "User-Agent": client_info.USER_AGENT,
            "X-Device-Id": self.device_id,
        }
        payload = {
            "client_id": client_info.CLIENT_ID,
            "scopes": "",  # no scopes needed
        }
        while True:
            try:
                now = datetime.now(timezone.utc)
                async with self._twitch.request(
                    "POST", "https://id.twitch.tv/oauth2/device", headers=headers, data=payload
                ) as response:
                    # {
                    #     "device_code": "40 chars [A-Za-z0-9]",
                    #     "expires_in": 1800,
                    #     "interval": 5,
                    #     "user_code": "8 chars [A-Z]",
                    #     "verification_uri": "https://www.twitch.tv/activate?device-code=ABCDEFGH"
                    # }
                    response_json: JsonType = await response.json()
                    device_code: str = response_json["device_code"]
                    user_code: str = response_json["user_code"]
                    interval: int = response_json["interval"]
                    verification_uri: URL = URL(response_json["verification_uri"])
                    expires_at = now + timedelta(seconds=response_json["expires_in"])

                if self._twitch._state is State.RESTART:
                    raise ReloadRequest()
                if self._twitch._state is State.EXIT:
                    raise ExitRequest()
                # Print the code to the user, open them the activate page so they can type it in
                await login_form.ask_enter_code(verification_uri, user_code)

                payload = {
                    "client_id": self._twitch._client_type.CLIENT_ID,
                    "device_code": device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                }
                while True:
                    # wait for interval, waking immediately if an in-app sign-in or shutdown arrives
                    deadline = monotonic() + interval
                    while True:
                        if self._twitch._state is State.RESTART:
                            # another sign-in (the twitch.tv window) was stored while this code waited: start over with it
                            raise ReloadRequest()
                        if self._twitch._state is State.EXIT:
                            raise ExitRequest()
                        remaining = deadline - monotonic()
                        if remaining <= 0:
                            break
                        self._twitch._state_change.clear()
                        if self._twitch._state is State.RESTART:
                            raise ReloadRequest()
                        if self._twitch._state is State.EXIT:
                            raise ExitRequest()
                        try:
                            await asyncio.wait_for(self._twitch._state_change.wait(), timeout=remaining)
                        except asyncio.TimeoutError:
                            break
                    async with self._twitch.request(
                        "POST",
                        "https://id.twitch.tv/oauth2/token",
                        headers=headers,
                        data=payload,
                        invalidate_after=expires_at,
                    ) as response:
                        # 200 means success, 400 means the user haven't entered the code yet
                        if response.status != 200:
                            continue
                        response_json = await response.json()
                        # {
                        #     "access_token": "40 chars [A-Za-z0-9]",
                        #     "refresh_token": "40 chars [A-Za-z0-9]",
                        #     "scope": [...],
                        #     "token_type": "bearer"
                        # }
                        self.access_token = cast(str, response_json["access_token"])
                        return self.access_token
            except RequestInvalid:
                # the device_code has expired, request a new code
                continue

    async def _login(self) -> str:
        logger.info("Login flow started")
        gui_print = self._twitch.gui.print
        login_form: LoginForm = self._twitch.gui.login
        client_info: ClientInfo = self._twitch._client_type

        token_kind: str = ''
        use_chrome: bool = False
        payload: JsonType = {
            # username and password are added later
            # "username": str,
            # "password": str,
            # client ID to-be associated with the access token
            "client_id": client_info.CLIENT_ID,
            "undelete_user": False,  # purpose unknown
            "remember_me": True,  # persist the session via the cookie
            # "authy_token": str,  # 2FA token
            # "twitchguard_code": str,  # email code
            # "captcha": str,  # self-fed captcha
            # 'force_twitchguard': False,  # force email code confirmation
        }

        while True:
            login_data = await login_form.ask_login()
            payload["username"] = login_data.username
            payload["password"] = login_data.password
            # reinstate the 2FA token, if present
            payload.pop("authy_token", None)
            payload.pop("twitchguard_code", None)
            if login_data.token:
                # if there's no token kind set yet, and the user has entered a token,
                # we can immediately assume it's an authenticator token and not an email one
                if not token_kind:
                    token_kind = "authy"
                if token_kind == "authy":
                    payload["authy_token"] = login_data.token
                elif token_kind == "email":
                    payload["twitchguard_code"] = login_data.token

            # use fancy headers to mimic the twitch android app
            headers = {
                "Accept": "application/vnd.twitchtv.v3+json",
                "Accept-Encoding": "gzip",
                "Accept-Language": "en-US",
                "Client-Id": client_info.CLIENT_ID,
                "Content-Type": "application/json; charset=UTF-8",
                "Host": "passport.twitch.tv",
                "User-Agent": client_info.USER_AGENT,
                "X-Device-Id": self.device_id,
                # "X-Device-Id": ''.join(random.choices('0123456789abcdef', k=32)),
            }
            async with self._twitch.request(
                "POST", "https://passport.twitch.tv/login", headers=headers, json=payload
            ) as response:
                login_response: JsonType = await response.json(loads=SAFE_LOADS)

            # Feed this back in to avoid running into CAPTCHA if possible
            if "captcha_proof" in login_response:
                payload["captcha"] = {"proof": login_response["captcha_proof"]}

            # Error handling
            if "error_code" in login_response:
                error_code: int = login_response["error_code"]
                logger.info(f"Login error code: {error_code}")
                if error_code == 1000:
                    logger.info("1000: CAPTCHA is required")
                    use_chrome = True
                    break
                elif error_code in (2004, 3001):
                    logger.info("3001: Login failed due to incorrect username or password")
                    gui_print(_("login", "incorrect_login_pass"))
                    if error_code == 2004:
                        # invalid username
                        login_form.clear(login=True)
                    login_form.clear(password=True)
                    continue
                elif error_code in (
                    3012,  # Invalid authy token
                    3023,  # Invalid email code
                ):
                    logger.info("3012/23: Login failed due to incorrect 2FA code")
                    if error_code == 3023:
                        token_kind = "email"
                        gui_print(_("login", "incorrect_email_code"))
                    else:
                        token_kind = "authy"
                        gui_print(_("login", "incorrect_twofa_code"))
                    login_form.clear(token=True)
                    continue
                elif error_code in (
                    3011,  # Authy token needed
                    3022,  # Email code needed
                ):
                    # 2FA handling
                    logger.info("3011/22: 2FA token required")
                    # user didn't provide a token, so ask them for it
                    if error_code == 3022:
                        token_kind = "email"
                        gui_print(_("login", "email_code_required"))
                    else:
                        token_kind = "authy"
                        gui_print(_("login", "twofa_code_required"))
                    continue
                elif error_code >= 5000:
                    # Special errors, usually from Twitch telling the user to "go away"
                    # We print the code out to inform the user, and just use chrome flow instead
                    # {
                    #     "error_code":5023,
                    #     "error":"Please update your app to continue",
                    #     "error_description":"client is not supported for this feature"
                    # }
                    # {
                    #     "error_code":5027,
                    #     "error":"Please update your app to continue",
                    #     "error_description":"client blocked from this operation"
                    # }
                    gui_print(_("login", "error_code").format(error_code=error_code))
                    logger.info(str(login_response))
                    use_chrome = True
                    break
                else:
                    ext_msg = str(login_response)
                    logger.info(ext_msg)
                    raise LoginException(ext_msg)
            # Success handling
            if "access_token" in login_response:
                self.access_token = cast(str, login_response["access_token"])
                logger.info("Access token granted")
                login_form.clear()
                break

        if use_chrome:
            # await self._chrome_login()
            raise CaptchaRequired()

        if hasattr(self, "access_token"):
            return self.access_token
        raise LoginException("Login flow finished without setting the access token")

    def headers(self, *, user_agent: str = '', gql: bool = False) -> JsonType:
        client_info: ClientInfo = self._twitch._client_type
        headers = {
            "Accept": "*/*",
            "Accept-Encoding": "gzip",
            "Accept-Language": "en-US",
            "Pragma": "no-cache",
            "Cache-Control": "no-cache",
            "Client-Id": client_info.CLIENT_ID,
        }
        if user_agent:
            headers["User-Agent"] = user_agent
        if hasattr(self, "session_id"):
            headers["Client-Session-Id"] = self.session_id
        # if hasattr(self, "client_version"):
            # headers["Client-Version"] = self.client_version
        if hasattr(self, "device_id"):
            headers["X-Device-Id"] = self.device_id
        if gql:
            headers["Origin"] = str(client_info.CLIENT_URL)
            headers["Referer"] = str(client_info.CLIENT_URL)
            headers["Authorization"] = f"OAuth {self.access_token}"
        return headers

    async def validate(self):
        async with self._lock:
            await self._validate()

    async def _validate(self):
        if not hasattr(self, "session_id"):
            self.session_id = create_nonce(CHARS_HEX_LOWER, 16)
        if not self._hasattrs("device_id", "access_token", "user_id"):
            session = await self._twitch.get_session()
            jar = cast(aiohttp.CookieJar, session.cookie_jar)
            client_info: ClientInfo = self._twitch._client_type
        if not self._hasattrs("device_id"):
            async with self._twitch.request(
                "GET", client_info.CLIENT_URL, headers=self.headers()
            ) as response:
                page_html = await response.text("utf8")
                assert page_html is not None
            #     match = re.search(r'twilightBuildID="([-a-z0-9]+)"', page_html)
            # if match is None:
            #     raise MinerException("Unable to extract client_version")
            # self.client_version = match.group(1)
            # doing the request ends up setting the "unique_id" value in the cookie
            cookie = jar.filter_cookies(client_info.CLIENT_URL)
            self.device_id = cookie["unique_id"].value
        if not self._hasattrs("access_token", "user_id"):
            # looks like we're missing something
            login_form: LoginForm = self._twitch.gui.login
            logger.info("Checking login")
            login_form.update(_("gui", "login", "logging_in"), None)
            for client_mismatch_attempt in range(2):
                for invalid_token_attempt in range(2):
                    cookie = jar.filter_cookies(client_info.CLIENT_URL)
                    if "auth-token" not in cookie:
                        self.access_token = await self._oauth_login()
                        cookie["auth-token"] = self.access_token
                    elif not hasattr(self, "access_token"):
                        logger.info("Restoring session from cookie")
                        self.access_token = cookie["auth-token"].value
                    # validate the auth token, by obtaining user_id
                    async with self._twitch.request(
                        "GET",
                        "https://id.twitch.tv/oauth2/validate",
                        headers={"Authorization": f"OAuth {self.access_token}"}
                    ) as response:
                        if response.status == 401:
                            # the access token we have is invalid - clear the cookie and reauth
                            logger.info("Restored session is invalid")
                            assert client_info.CLIENT_URL.host is not None
                            jar.clear_domain(client_info.CLIENT_URL.host)
                            client_info = self._fall_back_to_tv(client_info, session)
                            continue
                        elif response.status == 200:
                            validate_response = await response.json()
                            break
                else:
                    raise RuntimeError("Login verification failure (step #2)")
                # ensure the cookie's client ID matches the currently selected client
                if validate_response["client_id"] == client_info.CLIENT_ID:
                    break
                known = next((c for c in (ClientType.SMARTBOX, ClientType.ANDROID_APP) if c.CLIENT_ID == validate_response["client_id"]), None)
                if known is not None:
                    # the saved login belongs to the other client we know: use that client and keep the login
                    logger.info("Saved login belongs to the %s client: switching to it", "android" if known is ClientType.ANDROID_APP else "TV")
                    self._twitch._client_type = client_info = known
                    session.headers["User-Agent"] = known.USER_AGENT
                    break
                # otherwise, we need to delete the entire cookie file and clear the jar
                logger.info("Cookie client ID mismatch")
                jar.clear()
                COOKIES_PATH.unlink(missing_ok=True)
                client_info = self._fall_back_to_tv(client_info, session)
            else:
                raise RuntimeError("Login verification failure (step #1)")
            self.user_id = int(validate_response["user_id"])
            username = str(validate_response.get("login") or validate_response.get("user_name") or "")
            cookie["persistent"] = str(self.user_id)
            logger.info(f"Login successful, user ID: {self.user_id}, login: {username}, client: {auth_client_name(self._twitch)}")
            login_form.update(_("gui", "login", "logged_in"), self.user_id, username=username)
            # update our cookie and save it
            jar.update_cookies(cookie, client_info.CLIENT_URL)
            save_cookie_jar(jar, COOKIES_PATH)
        self._twitch.gui.help._invalidate_button.config(state="normal")
        self._logged_in.set()


_SENSITIVE_HEADERS = frozenset({"authorization", "client-integrity", "cookie"})


def _redact_request_kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Copy request kwargs with sensitive headers redacted so debug logs never leak OAuth tokens."""
    redacted = dict(kwargs)
    headers = redacted.get("headers")
    if isinstance(headers, dict):
        redacted["headers"] = {
            k: ("[REDACTED]" if str(k).lower() in _SENSITIVE_HEADERS else v)
            for k, v in headers.items()
        }
    return redacted


class Twitch:
    def __init__(self, settings: Settings):
        self.settings: Settings = settings
        # State management
        self._state: State = State.IDLE
        self._state_change = asyncio.Event()
        self.wanted_games: list[Game] = []
        self.forced_game: Optional[str] = None
        # reward campaign being watched (a view dict from reward_watch.view) when no drops campaign is, and its bookkeeping
        self.reward_target: Optional[dict] = None
        self._reward_last_tick: Optional[float] = None
        self._reward_logged_minutes: Optional[int] = None
        self._reward_failed_beats: int = 0
        self._reward_backoff: dict[str, float] = {}  # campaign id -> time until which the daily slot skips it
        self._reward_slot_pick: bool = False  # the watched campaign was picked by the daily slot (drops were wanted)
        self._reward_link = reward_watch.DropLink()  # the Twitch drop whose progress counts for the watched reward campaign
        self._reward_started_at: Optional[float] = None
        self._reward_warned = False
        self._reward_poll_counter = 0
        self._reward_seen: dict[str, list[str]] = {"pubsub": [], "current_drop": []}  # what Twitch sent while a reward was watched
        self._slot_limit_logged_day: Optional[str] = None
        self._reward_last_success: Optional[float] = None
        self._category_task: Optional[asyncio.Task] = None
        self.inventory: list[DropsCampaign] = []
        self._drops: dict[str, TimedDrop] = {}
        self._campaigns: dict[str, DropsCampaign] = {}
        self._mnt_triggers: deque[datetime] = deque()
        # NOTE: GQL is pretty volatile and breaks everything if one runs into their rate limit.
        # Do not modify the default, safe values.
        self._qgl_limiter = RateLimiter(capacity=5, window=1)
        # Client type, session and auth
        self._client_type: ClientInfo = ClientType.SMARTBOX
        self._session: aiohttp.ClientSession | None = None
        self._auth_state: _AuthState = _AuthState(self)
        # GUI
        self.sentinel_paused: bool = False
        self.game_cooldowns: dict[str, float] = {}
        # drop id -> (time it hit the extra-minutes cap, real minutes then); survives the hourly inventory reload
        self.capped_drops: dict[str, tuple[float, int]] = {}
        self._queue_deadline_logged: set[str] = set()
        self._idle_backoff = IdleBackoff()
        self.game_stall_counts: dict[str, int] = {}
        self.streamer_cooldowns: dict[int, float] = {}
        self.game_accumulated_stall: dict[str, float] = {}
        self.game_last_real_min: dict[str, int] = {}
        self._active_mining_drop: TimedDrop | None = None
        self.claim_channel_points_enabled: bool = True
        self.auto_claim_drops_enabled: bool = True
        self.streamer_watchdog_enabled: bool = True
        self.gui = GUIManager(self)
        # Storing and watching channels
        self.channels: OrderedDict[int, Channel] = OrderedDict()
        self.watching_channel: AwaitableValue[Channel] = AwaitableValue()
        self._watching_task: asyncio.Task[None] | None = None
        self._watching_restart = asyncio.Event()
        # Websocket
        self.websocket = WebsocketPool(self)
        # Maintenance task
        self._mnt_task: asyncio.Task[None] | None = None
        # Catalog refresh: keeps the in-app catalog <= ~15 min old without a full inventory reload
        self._catalog_refresher: Any = None
        self._catalog_task: asyncio.Task[None] | None = None
        self._tv_discovery_at: float | None = None  # monotonic() of the last channel-discovery pass
        self._priority_discovery_at: float | None = None  # monotonic() of the last per-priority-game discovery pass
        self._priority_discovered: dict[str, JsonType] = {}
        self._priority_searched: set[str] = set()  # priority games the current discovery window already asked about

    async def get_session(self) -> aiohttp.ClientSession:
        if (session := self._session) is not None:
            if session.closed:
                raise RuntimeError("Session is closed")
            return session
        # load in cookies
        cookie_jar = aiohttp.CookieJar()
        try:
            if COOKIES_PATH.exists():
                load_cookie_jar(cookie_jar, COOKIES_PATH)
        except Exception as err:
            logger.warning(f"Error loading cookies: {err}")
        # a saved android-client login (the twitch.tv window) means every request below is made as the android client
        self._client_type = client_for_jar(cookie_jar)
        # create timeouts
        # connection quality mulitiplier determines the magnitude of timeouts
        connection_quality = self.settings.connection_quality
        if connection_quality < 1:
            connection_quality = self.settings.connection_quality = 1
        elif connection_quality > 6:
            connection_quality = self.settings.connection_quality = 6
        timeout = aiohttp.ClientTimeout(
            sock_connect=5*connection_quality,
            total=10*connection_quality,
        )
        # create session, limited to 50 connections at maximum
        connector = aiohttp.TCPConnector(limit=50)
        self._session = aiohttp.ClientSession(
            timeout=timeout,
            connector=connector,
            cookie_jar=cookie_jar,
            headers={"User-Agent": self._client_type.USER_AGENT},
        )
        return self._session

    async def shutdown(self) -> None:
        start_time = time()
        self.stop_watching()
        self._clear_reward_watching()
        if self._category_task is not None:
            self._category_task.cancel()
            self._category_task = None
        if self._watching_task is not None:
            self._watching_task.cancel()
            self._watching_task = None
        if self._mnt_task is not None:
            self._mnt_task.cancel()
            self._mnt_task = None
        if self._catalog_task is not None:
            self._catalog_task.cancel()
            self._catalog_task = None
        # stop websocket, close session and save cookies
        await self.websocket.stop(clear_topics=True)
        if self._session is not None:
            cookie_jar = cast(aiohttp.CookieJar, self._session.cookie_jar)
            # clear empty cookie entries off the cookies file before saving
            # NOTE: Unfortunately, aiohttp provides no easy way of clearing empty cookies,
            # so we need to access the private '_cookies' attribute for this.
            for cookie_key, cookie in list(cookie_jar._cookies.items()):
                if not cookie:
                    del cookie_jar._cookies[cookie_key]
            save_cookie_jar(cookie_jar, COOKIES_PATH)
            await self._session.close()
            self._session = None
        self._drops.clear()
        self.channels.clear()
        self.inventory.clear()
        self._auth_state.clear()
        self.wanted_games.clear()
        self._mnt_triggers.clear()
        # wait at least half a second + whatever it takes to complete the closing
        # this allows aiohttp to safely close the session
        await asyncio.sleep(start_time + 0.5 - time())

    def wait_until_login(self) -> abc.Coroutine[Any, Any, Literal[True]]:
        return self._auth_state._logged_in.wait()

    def change_state(self, state: State) -> None:
        if self._state is State.EXIT:
            # prevent state changing once we switch to exit state
            self._state_change.set()
            return
        if self._state is State.RESTART and state is not State.EXIT:
            # a pending client reload must not be overwritten by routine state transitions
            self._state_change.set()
            return
        self._state = state
        self._state_change.set()

    def state_change(self, state: State) -> abc.Callable[[], None]:
        # this is identical to change_state, but defers the call
        # perfect for GUI usage
        return partial(self.change_state, state)

    def close(self):
        """
        Called when the application is requested to close by the user,
        usually by the console or application window being closed.
        """
        self.change_state(State.EXIT)

    def prevent_close(self):
        """
        Called when the application window has to be prevented from closing, even after the user
        closes it with X. Usually used solely to display tracebacks from the closing sequence.
        """
        self.gui.prevent_close()

    def print(self, message: str):
        """
        Can be used to print messages within the GUI.
        """
        self.gui.print(message)

    def save(self, *, force: bool = False) -> None:
        """
        Saves the application state.
        """
        self.gui.save(force=force)
        self.settings.save(force=force)

    def get_priority(self, channel: Channel) -> int:
        """
        Return a priority number for a given channel.

        0 has the highest priority.
        Higher numbers -> lower priority.
        MAX_INT (a really big number) signifies the lowest possible priority.
        """
        if (
            (game := channel.game) is None  # None when OFFLINE or no game set
            or game not in self.wanted_games  # we don't care about the played game
        ):
            return MAX_INT
        return self.wanted_games.index(game)

    @staticmethod
    def _viewers_key(channel: Channel) -> int:
        if (viewers := channel.viewers) is not None:
            return viewers
        return -1

    async def run(self):
        if self.settings.dump:
            with open(DUMP_PATH, 'w', encoding="utf8"):
                # replace the existing file with an empty one
                pass
        while True:
            try:
                await self._run()
                break
            except ReloadRequest:
                await self.shutdown()
                self._state = State.IDLE  # the RESTART that got us here must not end the next sign-in wait too
            except ExitRequest:
                break
            except aiohttp.ContentTypeError as exc:
                raise RequestException(_("login", "unexpected_content")) from exc

    async def _run(self):
        """
        Main method that runs the whole client.

        Here, we manage several things, specifically:
        вЂў Fetching the drops inventory to make sure that everything we can claim, is claimed
        вЂў Selecting a stream to watch, and watching it
        вЂў Changing the stream that's being watched if necessary
        """
        self.gui.start()
        auth_state = await self.get_auth()
        await self.websocket.start()
        # NOTE: watch task is explicitly restarted on each new run
        if self._watching_task is not None:
            self._watching_task.cancel()
        self._watching_task = asyncio.create_task(self._watch_loop())
        # Add default topics
        self.websocket.add_topics([
            WebsocketTopic("User", "Drops", auth_state.user_id, self.process_drops),
            WebsocketTopic(
                "User", "Notifications", auth_state.user_id, self.process_notifications
            ),
            WebsocketTopic(
                "User", "CommunityPoints", auth_state.user_id, self.process_points
            ),
        ])
        full_cleanup: bool = False
        channels: Final[OrderedDict[int, Channel]] = self.channels
        self.change_state(State.INVENTORY_FETCH)
        while True:
            if self._state is State.IDLE:
                if self.settings.dump:
                    self.gui.close()
                    continue
                self.gui.tray.change_icon("idle")
                self.gui.status.update(_("gui", "status", "idle"))
                self.stop_watching()
                # clear the flag and wait until it's set again
                self._state_change.clear()
            elif self._state is State.INVENTORY_FETCH:
                self.gui.tray.change_icon("maint")
                # ensure the websocket is running
                await self.websocket.start()
                await self.fetch_inventory()
                self.gui.set_games(set(campaign.game for campaign in self.inventory))
                # Save state on every inventory fetch
                self.save()
                self.change_state(State.GAMES_UPDATE)
            elif self._state is State.GAMES_UPDATE:
                if not hasattr(self, "_failed_claims"):
                    self._failed_claims: dict[str, int] = {}
                exclude = self.settings.exclude
                priority = self.settings.priority
                priority_mode = self.settings.priority_mode
                priority_only = priority_mode is PriorityMode.PRIORITY_ONLY
                auto_claim_enabled = getattr(self, "auto_claim_drops_enabled", True)

                # an entry that names a listed game exactly means that game only ("World of Tanks" is not its Console)
                known_titles = known_game_titles(self.inventory)

                def _is_excluded(name: str) -> bool:
                    return any(list_entry_matches(name, ex, known_titles) for ex in exclude)

                def _fuzzy_priority(name: str) -> int:
                    for idx, p in enumerate(priority):
                        if list_entry_matches(name, p, known_titles):
                            return idx
                    return MAX_INT

                # claim drops from expired and active campaigns (respecting exclude & priority_only)
                if auto_claim_enabled:
                    for campaign in self.inventory:
                        if not campaign.upcoming:
                            gname = campaign.game.name if campaign.game else ""
                            # Do not claim drops for excluded games
                            if _is_excluded(gname):
                                continue
                            # In priority_only mode, do not claim drops for unselected games
                            if priority_only and _fuzzy_priority(gname) == MAX_INT:
                                continue
                            for drop in campaign.drops:
                                if drop.can_claim and self._failed_claims.get(drop.id, 0) < 3:
                                    ok = await drop.claim()
                                    if not ok:
                                        self._failed_claims[drop.id] = self._failed_claims.get(drop.id, 0) + 1

                # Check forced_game override
                forced_game_target = getattr(self, "forced_game", None)
                if not forced_game_target:
                    try:
                        from gui_headless import STATE_BRIDGE
                        forced_game_target = STATE_BRIDGE.forced_game
                        self.forced_game = forced_game_target
                    except Exception as exc:
                        logger.debug("Could not read forced_game from STATE_BRIDGE: %s", exc)

                # `reward:<id>` is a reward campaign, not a game: the drop logic below must not see it
                forced_reward_id = reward_watch.reward_id(forced_game_target)
                if forced_reward_id:
                    forced_game_target = None

                def _is_forced(name: str) -> bool:
                    return bool(forced_game_target and smart_game_match(name, forced_game_target))

                # If forced game is set, clear cooldowns for it
                if forced_game_target:
                    for k in list(self.game_cooldowns.keys()):
                        if smart_game_match(k, forced_game_target):
                            self.game_cooldowns.pop(k, None)

                    exit_reason = self._forced_exit_reason(forced_game_target)
                    if exit_reason:
                        logger.info(f"[FORCED FARM] {exit_reason}. Возврат в авто-режим.")
                        try:
                            from gui_headless import STATE_BRIDGE
                            STATE_BRIDGE.add_log("INFO", f"{exit_reason}. Возврат в авто-режим.")
                            STATE_BRIDGE.forced_game = None
                        except Exception as exc:
                            logger.debug("Could not notify STATE_BRIDGE of forced_game clear: %s", exc)
                        self.forced_game = None
                        forced_game_target = None
                    else:
                        logger.debug(f"[FORCED FARM] Активен принудительный фокус на игре: '{forced_game_target}'")

                # figure out which games we want
                self.wanted_games.clear()
                next_hour = datetime.now(timezone.utc) + timedelta(hours=1)
                sorted_campaigns: list[DropsCampaign] = list(self.inventory)

                if priority_mode is PriorityMode.LOW_AVBL_FIRST:
                    sorted_campaigns.sort(key=lambda c: (0 if _is_forced(c.game.name) else 1, _fuzzy_priority(c.game.name), c.availability))
                else:
                    sorted_campaigns.sort(key=lambda c: (0 if _is_forced(c.game.name) else 1, _fuzzy_priority(c.game.name), c.ends_at))

                now_ts = time()
                for campaign in sorted_campaigns:
                    game: Game = campaign.game
                    is_this_forced = _is_forced(game.name)
                    if (
                        game not in self.wanted_games  # isn't already there
                        # and isn't on active stall cooldown (bypass for forced game)
                        and (is_this_forced or self.game_cooldowns.get(game.name, 0.0) <= now_ts)
                        # and isn't excluded by list (bypass for forced game if user specifically requested it)
                        and (is_this_forced or not _is_excluded(game.name))
                        # and not priority_only, or priority matched, or forced
                        and (not priority_only or is_this_forced or _fuzzy_priority(game.name) != MAX_INT)
                        # and can be progressed within the next hour
                        and campaign.can_earn_within(next_hour)
                        # and has at least one mathematically reachable drop before ends_at
                        and (is_this_forced or campaign.has_reachable_drop())
                    ):
                        self.wanted_games.append(game)

                if forced_game_target:
                    # STRICT FORCED FARM ISOLATION:
                    # When manual focus is active, ONLY the forced game can be in wanted_games.
                    self.wanted_games = [g for g in self.wanted_games if _is_forced(g.name)]
                    if not self.wanted_games:
                        matching_camp = next((c for c in self.inventory if _is_forced(c.game.name)), None)
                        if matching_camp:
                            self.wanted_games = [matching_camp.game]
                        else:
                            self.wanted_games = [Game({"id": "", "displayName": forced_game_target})]
                if self.wanted_games:
                    self._idle_backoff.reset()  # something can be farmed: only the streams are missing, keep polling fast
                self._choose_reward_target(forced_reward_id, priority)
                game_priority = reward_watch.game_entries(priority)
                if game_priority and self.reward_target is None:
                    has_priority_in_wanted = any(_fuzzy_priority(g.name) != MAX_INT for g in self.wanted_games)
                    if not has_priority_in_wanted:
                        queue_size = len(game_priority)
                        if priority_only:
                            logger.info(_("sentinel", "queue_no_campaigns_strict").format(count=queue_size))
                            self.gui.status.update(_("sentinel", "queue_waiting_status").format(count=queue_size))
                        else:
                            logger.info(_("sentinel", "queue_no_campaigns").format(count=queue_size))
                self._notify_queue_events(priority, exclude)
                full_cleanup = True
                self.restart_watching()
                self.change_state(State.CHANNELS_CLEANUP)
            elif self._state is State.CHANNELS_CLEANUP:
                self.gui.status.update(_("gui", "status", "cleanup"))
                if not self.wanted_games or full_cleanup:
                    # no games selected or we're doing full cleanup: remove everything
                    to_remove_channels: list[Channel] = list(channels.values())
                else:
                    # remove all channels that:
                    to_remove_channels = [
                        channel
                        for channel in channels.values()
                        if (
                            not channel.acl_based  # aren't ACL-based
                            and (
                                channel.offline  # and are offline
                                # or online but aren't streaming the game we want anymore
                                or not self._in_wanted(channel)
                            )
                        )
                    ]
                full_cleanup = False
                if to_remove_channels:
                    to_remove_topics: list[str] = []
                    for channel in to_remove_channels:
                        to_remove_topics.append(
                            WebsocketTopic.as_str("Channel", "StreamState", channel.id)
                        )
                        to_remove_topics.append(
                            WebsocketTopic.as_str("Channel", "StreamUpdate", channel.id)
                        )
                    self.websocket.remove_topics(to_remove_topics)
                    for channel in to_remove_channels:
                        del channels[channel.id]
                        channel.remove()
                    del to_remove_channels, to_remove_topics
                if self.wanted_games:
                    self.change_state(State.CHANNELS_FETCH)
                else:
                    # with no games available, we switch to IDLE after cleanup
                    self.print(_("status", "no_campaign"))
                    self.change_state(State.IDLE)
            elif self._state is State.CHANNELS_FETCH and self.reward_target is not None:
                await self._reward_channels_fetch()
                self.change_state(State.CHANNEL_SWITCH)
            elif self._state is State.CHANNELS_FETCH:
                self.gui.status.update(_("gui", "status", "gathering"))
                # start with all current channels, keeping dictionary intact during network awaits
                new_channels: set[Channel] = set(channels.values())
                # gather and add ACL channels from campaigns
                # NOTE: we consider only campaigns that can be progressed
                # NOTE: we use another set so that we can set them online separately
                no_acl: set[Game] = set()
                acl_channels: set[Channel] = set()
                next_hour = datetime.now(timezone.utc) + timedelta(hours=1)
                for campaign in self.inventory:
                    if (
                        campaign.game in self.wanted_games
                        and campaign.can_earn_within(next_hour)
                    ):
                        if campaign.allowed_channels:
                            acl_channels.update(campaign.allowed_channels)
                        # If campaign has no ACL or has a showcase tournament list ("в том числе", <= 10 channels),
                        # discover active live streams for the game from Twitch directory
                        if not campaign.allowed_channels or len(campaign.allowed_channels) <= 10:
                            no_acl.add(campaign.game)
                # remove all ACL channels that already exist from the other set
                acl_channels.difference_update(new_channels)
                # use the other set to set them online if possible
                await self.bulk_check_online(acl_channels)
                # finally, add them as new channels
                new_channels.update(acl_channels)
                sorted_no_acl = sorted(
                    no_acl,
                    key=lambda g: self.wanted_games.index(g) if g in self.wanted_games else MAX_INT
                )
                for game in sorted_no_acl:
                    game_online = len([ch for ch in new_channels if ch.online and ch.game == game])
                    if game_online >= 10:
                        continue
                    streams = await self.get_live_streams(game, limit=10, drops_enabled=True)
                    new_channels.update(streams)
                # Validate live streams against real drop campaigns to filter out sub-only / fake streamers
                if self.settings.available_drops_check and new_channels:
                    await self.bulk_check_online(new_channels)
                    valid_drop_channels = {ch for ch in new_channels if ch.drops_enabled}
                    if valid_drop_channels:
                        new_channels = valid_drop_channels
                # sort them descending by viewers, by priority and by game priority
                # NOTE: Viewers sort also ensures ONLINE channels are sorted to the top
                # Deterministic unified sort preserving all invariants:
                # 1. Game priority, 2. ACL-based, 3. Drops enabled, 4. Valid session, 5. Viewers
                now_ts = time()
                def _channel_sort_key(ch: Channel):
                    is_valid_session = (
                        getattr(self, "_active_session_channel_id", None) == ch.id
                        and ch.online
                        and ch.drops_enabled
                        and self.get_priority(ch) < MAX_INT
                        and (ch.id not in self.streamer_cooldowns or self.streamer_cooldowns[ch.id] <= now_ts)
                    )
                    return (
                        self.get_priority(ch),
                        0 if ch.acl_based else 1,
                        0 if ch.drops_enabled else 1,
                        0 if is_valid_session else 1,
                        -(ch.viewers or 0),
                    )

                ordered_channels: list[Channel] = sorted(new_channels, key=_channel_sort_key)
                # ensure that we won't end up with more channels than we can handle
                # NOTE: we trim from the end because that's where the non-priority,
                # offline (or online but low viewers) channels end up
                ordered_channels = ordered_channels[:MAX_CHANNELS]
                # Atomic swap of channel list after all network awaits are finished
                new_channel_ids = {ch.id for ch in ordered_channels}
                to_remove_topics = []
                for ch_id, ch in channels.items():
                    if ch_id not in new_channel_ids:
                        to_remove_topics.append(WebsocketTopic.as_str("Channel", "StreamState", ch_id))
                        to_remove_topics.append(WebsocketTopic.as_str("Channel", "StreamUpdate", ch_id))
                if to_remove_topics:
                    self.websocket.remove_topics(to_remove_topics)
                    del to_remove_topics

                channels.clear()
                self.gui.channels.clear()
                # set our new channel list
                for channel in ordered_channels:
                    channels[channel.id] = channel
                    channel.display(add=True)
                # subscribe to these channel's state updates
                to_add_topics: list[WebsocketTopic] = []
                for channel_id in channels:
                    to_add_topics.append(
                        WebsocketTopic(
                            "Channel", "StreamState", channel_id, self.process_stream_state
                        )
                    )
                    to_add_topics.append(
                        WebsocketTopic(
                            "Channel", "StreamUpdate", channel_id, self.process_stream_update
                        )
                    )
                self.websocket.add_topics(to_add_topics)
                # relink watching channel after cleanup,
                # or stop watching it if it no longer qualifies
                # NOTE: this replaces 'self.watching_channel's internal value with the new object
                watching_channel = self.watching_channel.get_with_default(None)
                if watching_channel is not None:
                    new_watching: Channel | None = channels.get(watching_channel.id)
                    if new_watching is not None and self.can_watch(new_watching):
                        self.watch(new_watching, update_status=False)
                    else:
                        # we've removed a channel we were watching
                        self.stop_watching()
                    del new_watching
                # pre-display the active drop with a substracted minute
                for channel in channels.values():
                    # check if there's any channels we can watch first
                    if self.can_watch(channel):
                        if (
                            (active_campaign := self.get_active_campaign(channel)) is not None
                            and (active_drop := active_campaign.first_drop) is not None
                        ):
                            active_drop.display(countdown=False, subone=True)
                        break
                self.change_state(State.CHANNEL_SWITCH)
                del (
                    no_acl,
                    acl_channels,
                    new_channels,
                    to_add_topics,
                    ordered_channels,
                    watching_channel,
                )
            elif self._state is State.CHANNEL_SWITCH:
                if self.settings.dump:
                    self.gui.close()
                    continue
                self.gui.status.update(_("gui", "status", "switching"))
                # Change into the selected channel, stay in the watching channel,
                # or select a new channel that meets the required conditions
                new_watching = None
                selected_channel = self.gui.channels.get_selection()
                if selected_channel is not None and self.can_watch(selected_channel):
                    # selected channel is checked first, and set as long as we can watch it
                    new_watching = selected_channel
                else:
                    # other channels additionally need to have a good reason
                    # for a switch (including the watching one)
                    # NOTE: we need to sort the channels every time because one channel
                    # can end up streaming any game - channels aren't game-tied
                    now_ts = time()
                    def switch_priority(ch: Channel):
                        is_valid_session = (
                            getattr(self, "_active_session_channel_id", None) == ch.id
                            and ch.online
                            and ch.drops_enabled
                            and self.get_priority(ch) < MAX_INT
                            and (ch.id not in self.streamer_cooldowns or self.streamer_cooldowns[ch.id] <= now_ts)
                        )
                        active_camp = self.get_active_campaign(ch)
                        is_linked = getattr(active_camp, "linked", True) if active_camp else True
                        return (
                            self.get_priority(ch),
                            0 if is_linked else 1,
                            0 if ch.acl_based else 1,
                            0 if ch.drops_enabled else 1,
                            0 if is_valid_session else 1,
                            -(ch.viewers or 0),
                        )

                    for channel in sorted(channels.values(), key=switch_priority):
                        if self.should_switch(channel):
                            new_watching = channel
                            break
                watching_channel = self.watching_channel.get_with_default(None)
                if new_watching is not None:
                    # if we have a better switch target - do so
                    self.watch(new_watching)
                    # break the state change chain by clearing the flag
                    self._state_change.clear()
                elif watching_channel is not None and self.can_watch(watching_channel):
                    # otherwise, continue watching what we had before
                    self.gui.status.update(
                        _("status", "watching").format(channel=watching_channel.name)
                    )
                    # break the state change chain by clearing the flag
                    self._state_change.clear()
                else:
                    # not watching anything and there isn't anything to watch either
                    if self.reward_target is not None and self._reward_skip_for_a_while():
                        continue  # a reward campaign without streams: skipped for a while, drops go meanwhile
                    forced_target = self._forced_drop_game()
                    if forced_target:
                        self.print(f"Ожидание стримеров для принудительного фокуса: {forced_target}")
                        try:
                            from gui_headless import STATE_BRIDGE
                            STATE_BRIDGE.add_log("STATUS", f"[STATUS] Ожидание стримеров для игры '{forced_target}'...")
                        except Exception:
                            pass
                    else:
                        self.print(_("status", "no_channel"))
                    self.change_state(State.IDLE)
                del new_watching, selected_channel, watching_channel
            elif self._state is State.RESTART:
                raise ReloadRequest()
            elif self._state is State.EXIT:
                self.gui.tray.change_icon("pickaxe")
                self.gui.status.update(_("gui", "status", "exiting"))
                # we've been requested to exit the application
                break
            if self._state is State.IDLE:
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._state_change.wait(), timeout=self._idle_backoff.current())
                if not self._state_change.is_set():
                    logger.info(_("sentinel", "idle_standby"))
                    self._idle_backoff.advance()
                    self.change_state(State.INVENTORY_FETCH)
                # no reset on a set event: our own change_state(IDLE) sets it, so it says nothing about farmability;
                # GAMES_UPDATE resets the backoff once something can be farmed
            else:
                await self._state_change.wait()

    async def _watch_sleep(self, delay: float) -> None:
        # we use wait_for here to allow an asyncio.sleep-like that can be ended prematurely
        self._watching_restart.clear()
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._watching_restart.wait(), timeout=delay)

    def _notify_queue_events(self, priority: list[str], exclude: set[str]) -> None:
        """Windows toasts for games from the queue: a campaign is running / it waits for the account link.
        Deduplicated per campaign by the notification gate."""
        try:
            from notifications import NOTIFIER
            known_titles = known_game_titles(self.inventory)
            queue_campaigns = [
                c for c in self.inventory
                if c.active
                and not c.finished
                and any(list_entry_matches(c.game.name, p, known_titles) for p in priority)
                and not any(list_entry_matches(c.game.name, ex, known_titles) for ex in exclude)
            ]
            NOTIFIER.notify_new(
                "campaign_started",
                [(c.id, c.game.name) for c in queue_campaigns if c.linked],
                "Hell Harvest",
                lambda game: f"Началась кампания для игры из очереди: {game}",
                lambda games: f"Начались кампании для игр из очереди ({len(games)}): {', '.join(games[:3])} и другие",
            )
            NOTIFIER.notify_new(
                "needs_link",
                [(c.id, c.game.name) for c in queue_campaigns if not c.linked],
                "Hell Harvest",
                lambda game: f"{game}: кампания ждёт привязки аккаунта игры",
                lambda games: f"Кампании ждут привязки аккаунта ({len(games)}): {', '.join(games[:3])} и другие",
            )
            self._notify_queue_deadlines(priority, [c for c in queue_campaigns if c.linked])
        except Exception as exc:
            logger.warning("Queue notifications failed: %s", exc, exc_info=True)

    def _notify_queue_deadlines(self, priority: list[str], campaigns: list) -> None:
        """One toast per queue campaign that will close before the queue gets to finish it: the games
        above it need more watching than the campaign has left (or it is too late even on its own)."""
        from notifications import NOTIFIER
        from utils import campaign_remaining_watch_minutes, format_minutes_ru, queue_deadline_risks
        rows = []
        known_titles = known_game_titles(self.inventory)
        for entry in reward_watch.game_entries(priority):
            for c in campaigns:
                if list_entry_matches(c.game.name, entry, known_titles) and all(r["key"] != c.id for r in rows):
                    rows.append({"key": c.id, "game": entry, "ends_at": c.ends_at,
                                 "watch_minutes": campaign_remaining_watch_minutes(c)})
        for risk in queue_deadline_risks(rows, datetime.now(timezone.utc)):
            left = format_minutes_ru(risk["minutes_left"])
            watch = format_minutes_ru(risk["watch_minutes"])
            if risk["alone"]:
                text = f"{risk['game']}: кампания закроется через {left}, а смотреть ещё {watch}. Все дропы не успеть."
            else:
                ahead = format_minutes_ru(risk["ahead_minutes"])
                text = (f"{risk['game']}: кампания закроется через {left}, а игры выше в очереди займут {ahead}. "
                        f"Поднимите её выше, чтобы успеть.")
            NOTIFIER.notify("queue_late", risk["key"], "Hell Harvest", text)
            if risk["key"] not in self._queue_deadline_logged:
                self._queue_deadline_logged.add(risk["key"])
                logger.info("Queue deadline: %s", text)

    async def _watch_loop(self) -> NoReturn:
        interval: float = WATCH_INTERVAL.total_seconds()
        current_streamer_id: int | None = None
        streamer_watch_start: float = time()
        last_loop_timestamp: float = time()

        while True:
            try:
                if getattr(self, "sentinel_paused", False):
                    self._clear_reward_watching()
                    await asyncio.sleep(4)
                    last_loop_timestamp = time()
                    continue
                channel: Channel = await self.watching_channel.get()
                if not channel.online:
                    # if the channel isn't online anymore, we stop watching it
                    self.stop_watching()
                    last_loop_timestamp = time()
                    continue
                if not self.can_watch(channel):
                    logger.info(f"Channel {channel.name} can no longer be earned/watched. Switching channel...")
                    self.change_state(State.CHANNEL_SWITCH)
                    await asyncio.sleep(2)
                    last_loop_timestamp = time()
                    continue

                if self.reward_target is not None:
                    # a reward campaign: watch time of a category, none of the drops bookkeeping below applies
                    if await self._reward_tick(channel):
                        await asyncio.sleep(2)
                    else:
                        await self._watch_sleep(max(2.0, interval + random.uniform(-1.0, 1.5)))
                    last_loop_timestamp = time()
                    continue

                now = time()
                raw_step_elapsed = max(0.0, now - last_loop_timestamp)
                last_loop_timestamp = now
                if raw_step_elapsed > 60.0:
                    sleep_gap = raw_step_elapsed - 20.0
                    logger.info(
                        f"[SLEEP GUARD] Обнаружен выход из спящего режима/гибернации ({round(raw_step_elapsed)}с). "
                        f"Коррекция сторожевых таймеров на -{round(sleep_gap)}с."
                    )
                    streamer_watch_start += sleep_gap
                    step_elapsed = 20.0
                else:
                    step_elapsed = raw_step_elapsed

                game_name = channel.game.name if channel.game else ""
                active_camp = self.get_active_campaign(channel)
                cur_drop = None
                if getattr(self, "_active_mining_drop", None) is not None:
                    candidate = self._active_mining_drop
                    if candidate.campaign.game.name == game_name and not candidate.is_claimed:
                        cur_drop = candidate
                if cur_drop is None:
                    cur_drop = active_camp.first_drop if (active_camp and active_camp.first_drop) else None
                cur_real_min = getattr(cur_drop, "real_current_minutes", 0) if cur_drop else 0
                cur_ws_min = getattr(cur_drop, "current_minutes", 0) if cur_drop else 0
                cur_effective_min = max(cur_real_min, cur_ws_min)
                drop_key = f"{game_name}::{cur_drop.id}" if cur_drop else game_name

                # Track real progress from Twitch
                if current_streamer_id != channel.id:
                    current_streamer_id = channel.id
                    streamer_watch_start = now
                    # Reset game accumulated stall so newly chosen streamer starts with fresh evaluation window
                    self.game_accumulated_stall[game_name] = 0.0
                    if drop_key:
                        self.game_last_real_min[drop_key] = cur_effective_min

                streamer_elapsed = now - streamer_watch_start
                last_known_min = self.game_last_real_min.get(drop_key, -1)
                if last_known_min == -1 or cur_effective_min < last_known_min:
                    self.game_last_real_min[drop_key] = cur_effective_min
                elif cur_effective_min > last_known_min:
                    self.game_last_real_min[drop_key] = cur_effective_min
                    self.game_accumulated_stall[game_name] = 0.0
                    streamer_watch_start = now
                elif streamer_elapsed >= 300.0:
                    # Grace period: only accumulate game stall after 300s (5 min) streamer warm-up
                    self.game_accumulated_stall[game_name] = (
                        self.game_accumulated_stall.get(game_name, 0.0) + step_elapsed
                    )

                game_stall = self.game_accumulated_stall.get(game_name, 0.0)
                from gui_headless import STATE_BRIDGE
                STATE_BRIDGE.watchdog_status = f"Фарм {channel.name}: {round(streamer_elapsed)}с / 900с (задержка игры: {round(game_stall)}с)"

                # Watchdog 1: Game stalled across all streamers (>30 min)
                if game_stall >= 1800.0:
                    logger.warning(
                        f"[WATCHDOG] Игра '{game_name}' не дает прогресса {round(game_stall/60)} мин ни на одном канале. "
                        f"Кулдаун игры 30 мин -> переключение на следующую игру..."
                    )
                    self.game_cooldowns[game_name] = now + 1800.0
                    self.game_accumulated_stall[game_name] = 0.0
                    self.stop_watching()
                    self.change_state(State.GAMES_UPDATE)
                    await asyncio.sleep(2)
                    last_loop_timestamp = time()
                    continue

                # Watchdog 2: Current streamer stalled (>15 min)
                if streamer_elapsed >= 900.0:
                    if getattr(self, "streamer_watchdog_enabled", True):
                        logger.warning(
                            f"[WATCHDOG] Стример '{channel.name}' не дает прогресса {round(streamer_elapsed/60)} мин. "
                            f"Кулдаун стримера 15 мин -> ротация стримера..."
                        )
                        self.streamer_cooldowns[channel.id] = now + 900.0
                        streamer_watch_start = now
                        self.game_accumulated_stall[game_name] = 0.0
                        self.stop_watching()
                        self.change_state(State.CHANNEL_SWITCH)
                        await asyncio.sleep(2)
                        last_loop_timestamp = time()
                        continue
                    else:
                        logger.debug(f"[WATCHDOG] Стример '{channel.name}' {round(streamer_elapsed/60)} мин (ротация отключена).")

                # logger.log(CALL, f"Sending watch payload to: {channel.name}")
                succeeded: bool = await channel.send_watch()
                last_sent: float = time()
                if not succeeded:
                    logger.log(CALL, f"Watch requested failed for channel: {channel.name}")
                else:
                    await self._send_points_beat(channel)

                if not hasattr(self, "_watch_tick_counter"):
                    self._watch_tick_counter = 0
                self._watch_tick_counter += 1

                # Every 3 ticks (~60s), query GQL CurrentDrop and check Channel Points
                if self._watch_tick_counter % 3 == 0:
                    handled: bool = False

                    # 1. Check and claim channel points bonus (+50 points)
                    if getattr(self, "claim_channel_points_enabled", True):
                        with suppress(Exception):
                            await self.claim_channel_points_if_available(channel)

                    # Solution 1: use GQL to query for the currently mined drop status every minute
                    try:
                        context = await self.gql_request(
                            GQL_QUERIES["CurrentDrop"].with_variables(
                                {"channelID": str(channel.id), "channelLogin": ""}
                            )
                        )
                        drop_data: JsonType | None = (
                            context["data"]["currentUser"]["dropCurrentSession"]
                        )
                    except GQLException:
                        drop_data = None
                    if drop_data is not None:
                        if session_ch := drop_data.get("channel"):
                            with suppress(Exception):
                                if ch_id := session_ch.get("id"):
                                    self._active_session_channel_id = int(ch_id)
                        gql_drop: TimedDrop | None = self._drops.get(drop_data["dropID"])
                        if gql_drop is not None:
                            self._active_mining_drop = gql_drop
                            gql_drop.update_minutes(drop_data["currentMinutesWatched"])
                            gql_drop.display()
                            drop_text: str = (
                                f"{gql_drop.name} ({gql_drop.campaign.game}, "
                                f"{gql_drop.current_minutes}/{gql_drop.required_minutes})"
                            )
                            logger.log(CALL, f"Drop progress from GQL: {drop_text}")
                            handled = True
                            if gql_drop.current_minutes >= gql_drop.required_minutes and not gql_drop.is_claimed:
                                if getattr(self, "auto_claim_drops_enabled", True):
                                    logger.info(f"Drop completed via GQL: {gql_drop.name}. Auto-claiming...")
                                    # Precondition drops must also be marked completed
                                    for pid in gql_drop.precondition_drops:
                                        if pid in gql_drop.campaign.timed_drops:
                                            p_drop = gql_drop.campaign.timed_drops[pid]
                                            if not p_drop.is_claimed:
                                                p_drop.is_claimed = True
                                                p_drop.real_current_minutes = p_drop.required_minutes
                                    if gql_drop.claim_id is None:
                                        with suppress(Exception):
                                            await gql_drop.generate_claim()
                                    await gql_drop.claim(completed_live=True)
                                    gql_drop.display()
                                    if not gql_drop.campaign.can_earn(channel):
                                        self.change_state(State.GAMES_UPDATE)
                                else:
                                    logger.info(f"Drop completed: {gql_drop.name}. Auto-claim is turned off (ready for manual claim in UI).")

                    # Solution 2: If GQL fails, figure out which campaign we're most likely mining
                    # right now, and then bump up the minutes on it's drops
                    if not handled:
                        if (active_campaign := self.get_active_campaign(channel)) is not None:
                            active_campaign.bump_minutes(channel)
                            drop_text = f"Unknown drop ({active_campaign.game})"
                            if (active_drop := active_campaign.first_drop) is not None:
                                active_drop.display()
                                drop_text = (
                                    f"{active_drop.name} ({active_drop.campaign.game}, "
                                    f"{active_drop.current_minutes}/{active_drop.required_minutes})"
                                )
                            logger.log(CALL, f"Drop progress from active search: {drop_text}")
                            handled = True
                        else:
                            logger.log(CALL, "No active drop could be determined")

                base_delay = interval - min(time() - last_sent, interval)
                jitter = random.uniform(-1.0, 1.5)
                await self._watch_sleep(max(2.0, base_delay + jitter))
            except asyncio.CancelledError:
                raise
            except Exception as loop_err:
                logger.error(f"Transient error in watch loop: {loop_err}", exc_info=True)
                await asyncio.sleep(5)

    @task_wrapper(critical=True)
    async def _maintenance_task(self) -> None:
        now = datetime.now(timezone.utc)
        next_period = now + timedelta(hours=1)
        while True:
            # exit if there's no need to repeat the loop
            now = datetime.now(timezone.utc)
            if now >= next_period:
                break
            next_trigger = next_period
            while self._mnt_triggers and self._mnt_triggers[0] <= next_trigger:
                next_trigger = self._mnt_triggers.popleft()
            trigger_type: str = "Reload" if next_trigger == next_period else "Cleanup"
            logger.log(
                CALL,
                (
                    "Maintenance task waiting until: "
                    f"{next_trigger.astimezone().strftime('%X')} ({trigger_type})"
                )
            )
            await asyncio.sleep((next_trigger - now).total_seconds())
            # exit after waiting, before the actions
            now = datetime.now(timezone.utc)
            if now >= next_period:
                break
            if next_trigger != next_period:
                logger.log(CALL, "Maintenance task requests channels cleanup")
                self.change_state(State.CHANNELS_CLEANUP)
        # this triggers a restart of this task every (up to) 60 minutes
        logger.log(CALL, "Maintenance task requests a reload")
        self.change_state(State.INVENTORY_FETCH)

    def is_channel_ignored(self, channel: Channel) -> bool:
        ignored = getattr(self.settings, "ignored_channels", None)
        if not ignored:
            return False
        now_ms = time() * 1000
        ch_name = (channel.name or "").lower()
        ch_id = str(channel.id)
        for item in ignored:
            if isinstance(item, dict):
                name = (item.get("name") or "").lower()
                until = item.get("until")
                if name and (name == ch_name or name == ch_id):
                    if until is None or until > now_ms:
                        return True
            elif isinstance(item, str) and item.lower() in (ch_name, ch_id):
                return True
        return False

    def can_watch(self, channel: Channel) -> bool:
        """
        Determines if the given channel qualifies as a watching candidate.
        """
        # exit early if stream is offline
        if not channel.online:
            return False
        if self.is_channel_ignored(channel):
            return False
        forced_target = self._forced_drop_game()
        if forced_target:
            if not channel.game or not smart_game_match(channel.game.name, forced_target):
                return False
        now_ts = time()
        if channel.id in self.streamer_cooldowns and self.streamer_cooldowns[channel.id] > now_ts:
            return False
        if self.reward_target is not None:
            # a reward campaign counts watch time of its category: no drops campaign or drops tag is involved
            return bool(channel.game and smart_game_match(channel.game.name, self.reward_target["category"]["name"]))
        if channel.game and channel.game.name in self.game_cooldowns and self.game_cooldowns[channel.game.name] > now_ts:
            return False
        for campaign in self.inventory:
            if (
                campaign.can_earn(channel)  # let the campaign do the "special games" check
                and (
                    # limit watching to the games the user wants
                    channel.game is not None
                    and channel.drops_enabled
                    and channel.game in self.wanted_games
                    # let the campaign ignore all channel-related checks
                    or campaign.game.is_special()
                )
            ):
                return True
        return False

    def should_switch(self, channel: Channel) -> bool:
        """
        Determines if the given channel qualifies as a switch candidate.
        """
        if not self.can_watch(channel):
            return False
        forced_target = self._forced_drop_game()
        if forced_target:
            if not channel.game or not smart_game_match(channel.game.name, forced_target):
                return False
        watching_channel = self.watching_channel.get_with_default(None)
        if watching_channel is None or not self.can_watch(watching_channel):
            return True
        channel_order = self.get_priority(channel)
        watching_order = self.get_priority(watching_channel)
        return (
            # this channel's game is higher order than the watching one's
            channel_order < watching_order
            or channel_order == watching_order  # or the order is the same
            # and this channel is ACL-based and the watching channel isn't
            and channel.acl_based > watching_channel.acl_based
        )

    def watch(self, channel: Channel, *, update_status: bool = True):
        self.gui.tray.change_icon("active")
        self.gui.channels.set_watching(channel)
        self.watching_channel.set(channel)
        if update_status:
            status_text = _("status", "watching").format(channel=channel.name)
            self.print(status_text)
            self.gui.status.update(status_text)
        if self.reward_target is not None:
            return  # a reward campaign: the hero shows Twitch's own progress of the linked drop, not a stale inventory copy
        active_campaign = self.get_active_campaign(channel)
        if active_campaign and (active_drop := active_campaign.first_drop) is not None:
            active_drop.display()

    def _forced_exit_reason(self, forced: str) -> Optional[str]:
        """Why a forced game goes back to the queue, or None: all its drops are claimed, or the loaded inventory has no
        campaign for it (nothing to farm, and without this the engine watched a stream with no drops until cancelled)."""
        campaigns = [c for c in self.inventory if smart_game_match(c.game.name, forced)]
        if campaigns and all(c.finished for c in campaigns):
            return f"Все награды для '{forced}' уже собраны (100%)"
        if not campaigns and self.inventory:
            return f"У игры '{forced}' сейчас нет кампании, фармить нечего"
        return None

    def _forced_drop_game(self) -> Optional[str]:
        """The forced game name for the drops logic: a forced reward campaign (`reward:<id>`) is not a game."""
        forced = getattr(self, "forced_game", None)
        return None if reward_watch.is_reward_key(forced) else forced

    def _in_wanted(self, channel: Channel) -> bool:
        """The channel streams a wanted game; for a reward campaign: its category."""
        if channel.game is None:
            return False
        if self.reward_target is not None:
            return smart_game_match(channel.game.name, self.reward_target["category"]["name"])
        return channel.game in self.wanted_games

    def _clear_forced_reward(self) -> None:
        self.forced_game = None
        STATE_BRIDGE.forced_game = None

    def _set_reward_target(self, target: Optional[dict]) -> None:
        """Makes `target` the reward campaign being watched. The same id keeps the beat bookkeeping (a re-selection must not
        restart the clock or repeat log lines); a different one starts it afresh."""
        if (target or {}).get("id") != (self.reward_target or {}).get("id"):
            self._reward_last_tick = None
            self._reward_logged_minutes = None
            self._reward_failed_beats = 0
            self._reward_last_success = time() if target else None
            self._reward_link.reset()
            STATE_BRIDGE.reward_drop_id = None
            self._reward_started_at = time() if target else None
            self._reward_warned = False
            self._reward_poll_counter = 0
            self._reward_seen = {"pubsub": [], "current_drop": []}
        self.reward_target = target
        STATE_BRIDGE.reward_watching = {"id": target["id"], "name": target["name"]} if target else None

    def _clear_reward_watching(self) -> None:
        """Shutdown or pause: the page must not show a campaign as being watched, and the next beat starts a new clock."""
        STATE_BRIDGE.reward_watching = None
        self._reward_last_tick = None

    def _choose_reward_target(self, forced_reward_id: Optional[str], priority: list[str]) -> None:
        """Picks the reward campaign to watch; any error is logged and means "no reward campaign", never a stalled engine."""
        try:
            self._pick_reward_target(forced_reward_id, priority)
        except Exception as exc:
            logger.error("[НАГРАДА] Выбор кампании награды не удался (%s): награды пропущены", exc, exc_info=True)
            self._set_reward_target(None)

    def _pick_reward_target(self, forced_reward_id: Optional[str], priority: list[str]) -> None:
        """See reward_watch.choose: a forced reward, then (never over a forced game) the daily slot within its day budget, then
        the queue when nothing else is wanted. Called once the drops campaigns are chosen; a reward pick replaces
        `wanted_games` with its category."""
        previous = self.reward_target
        if not STATE_BRIDGE.reward_campaigns_enabled:
            self._set_reward_target(None)
            self._reward_slot_pick = False
            if forced_reward_id:
                logger.info("[НАГРАДА] Награды отключены в настройках: принудительный фокус на кампании сброшен.")
                self._clear_forced_reward()
            return
        viewed = reward_watch.REWARD_WATCH.view(STATE_BRIDGE.reward_campaigns, STATE_BRIDGE.reward_hidden, STATE_BRIDGE.reward_categories)
        now_ts = time()
        self._reward_backoff = {cid: until for cid, until in self._reward_backoff.items() if until > now_ts}
        STATE_BRIDGE.reward_backoff = dict(self._reward_backoff)
        drops_wanted = bool(self.wanted_games)
        forced_game = self._forced_drop_game() is not None
        slot_on = bool(STATE_BRIDGE.reward_daily_slot)
        slot_minutes, budget = self._slot_budget_and_minutes(priority)
        exhausted = slot_on and budget > 0 and slot_minutes >= budget
        if exhausted and drops_wanted and not forced_game and not forced_reward_id:
            self._log_slot_limit_once()
        picked, reason = reward_watch.choose(
            viewed, forced_id=forced_reward_id, priority=priority, drops_available=drops_wanted, forced_game=forced_game,
            daily_slot=slot_on, slot_exhausted=exhausted, skip=set(self._reward_backoff))
        if forced_reward_id and picked is None:
            logger.info("[НАГРАДА] Принудительный фокус на кампании '%s' сброшен: %s. Возврат в авто-режим.", forced_reward_id, reason)
            STATE_BRIDGE.add_log("INFO", f"[НАГРАДА] Принудительный фокус на кампании сброшен: {reason}. Возврат в авто-режим.")
            self._clear_forced_reward()
        if picked is None:
            self._set_reward_target(None)
            self._reward_slot_pick = False
            return
        self._reward_slot_pick = drops_wanted and not forced_reward_id
        category = picked["category"]
        self.wanted_games = [Game({"id": 0, "displayName": category["name"], "slug": category["slug"]})]
        self._set_reward_target(picked)
        if previous is None or previous.get("id") != picked["id"]:
            logger.info("[НАГРАДА] Выбрана кампания «%s»: смотрим категорию «%s» (%s/%s мин сегодня)",
                        picked["name"], category["name"], picked["watchedToday"], picked["dailyGoal"])

    def _slot_budget_and_minutes(self, priority: list[str]) -> tuple[int, int]:
        """(slot minutes watched today, today's slot budget) - see reward_watch.slot_budget."""
        viewed = reward_watch.REWARD_WATCH.view(STATE_BRIDGE.reward_campaigns, STATE_BRIDGE.reward_hidden, STATE_BRIDGE.reward_categories)
        return reward_watch.REWARD_WATCH.ledger.slot_minutes_today(), reward_watch.slot_budget(viewed, priority)

    def _log_slot_limit_once(self) -> None:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self._slot_limit_logged_day == day:
            return
        self._slot_limit_logged_day = day
        logger.info("[НАГРАДА] Дневной лимит слота исчерпан, остальные награды — когда нет дропов")
        STATE_BRIDGE.add_log("INFO", "[НАГРАДА] Дневной лимит слота исчерпан, остальные награды — когда нет дропов")

    def _reward_current_view(self) -> Optional[dict]:
        """The watched campaign as the state shows it right now (progress, done flags), None when it is gone."""
        target = self.reward_target
        viewed = reward_watch.REWARD_WATCH.view(STATE_BRIDGE.reward_campaigns, STATE_BRIDGE.reward_hidden, STATE_BRIDGE.reward_categories)
        return next((c for c in viewed if c.get("id") == target["id"]), None)

    def _reward_ineligible_reason(self, ignore_done: bool = False) -> Optional[str]:
        """Why the watched campaign must not be watched any more (hidden, ended, earned, all days done...), None when it may go on."""
        current = self._reward_current_view()
        if current is None:
            return "кампании больше нет в списке"
        return reward_watch.ineligible_reason(current, datetime.now(timezone.utc), ignore_done=ignore_done)

    def _reward_names(self) -> list[str]:
        target = self.reward_target
        return [target["name"]] + [r["name"] for g in target.get("groups") or [] for r in g.get("rewards") or []]

    @staticmethod
    def _is_special_game(game: Any) -> bool:
        return bool(game.is_special() or game.name == "Special Events")

    def _reward_note_seen(self, source: str, label: str) -> None:
        seen = self._reward_seen[source]
        seen.append(label)
        del seen[:-20]

    def _reward_feed(self, drop: TimedDrop, current: Any, required: Any, source: str) -> Optional[str]:
        """The adapter for a drop whose Twitch minutes we know, whichever source they came from (pubsub, current_drop,
        inventory). Only this drop's own counter moves (another drop's counter must not drag it along), a lower value never
        replaces a higher one, and when the drop is the one linked to the reward campaign its minutes become Twitch's
        authoritative progress and the hero shows exactly that drop."""
        try:
            current = int(current)
            required = int(required) if required else int(drop.required_minutes)
        except (TypeError, ValueError):
            logger.warning("Drop progress with unreadable minutes ignored (%s): %r / %r", source, current, required)
            return None
        target = self.reward_target
        game = drop.campaign.game
        status = self._reward_link.feed(self._reward_names(), drop.id, drop.name, game.name, game.id, current, required, source,
                                        datetime.now(timezone.utc).strftime("%Y-%m-%d"))
        link = self._reward_link
        # the linked drop shows the link's (never lower) minutes, whichever copy of the drop reported
        delta = (link.minutes if status is not None else current) - drop.real_current_minutes
        if delta > 0:
            drop._update_real_minutes(delta)
        if status is None:
            return None
        done = link.required > 0 and link.minutes >= link.required
        reward_watch.REWARD_WATCH.ledger.set_twitch_progress(target["id"], link.minutes, link.required, done, replace=status == "new")
        if status == "new":
            logger.info("[НАГРАДА] Кампания «%s»: прогресс берём у Twitch (источник: %s), дроп «%s» %s/%s", target["name"], source,
                        drop.name, link.minutes, link.required)
        STATE_BRIDGE.reward_drop_id = drop.id
        drop.display()
        return status

    def _reward_apply_progress(self, drop: TimedDrop, current: Any, required: Any) -> None:
        """A drop-progress (pubsub) message while a reward campaign is watched."""
        self._reward_feed(drop, current, required, "pubsub")

    def _reward_scan_inventory(self) -> None:
        """After an inventory refetch: Twitch's `currentMinutesWatched` of the drops in the fresh inventory. The linked drop
        is refreshed from its new object; without a link the unclaimed drop with the most minutes that is named like a reward
        (else a sitewide special one) becomes the link, but only with evidence of progress (more than 0 minutes)."""
        if self.reward_target is None:
            return
        link = self._reward_link
        names = self._reward_names()
        found: list[tuple[bool, int, TimedDrop]] = []
        for campaign in self.inventory:
            special = self._is_special_game(campaign.game)
            for drop in campaign.drops:
                if drop.is_claimed:
                    if link.drop_id is not None and drop.id == link.drop_id:
                        self._reward_note_claim(drop)  # Twitch finished and claimed it between our reports: the day is done
                        return
                    continue
                if link.drop_id is not None and drop.id == link.drop_id:
                    self._reward_feed(drop, drop.real_current_minutes, drop.required_minutes, "inventory")
                    return
                similar = reward_watch.names_similar(drop.name, names)
                if similar or special:
                    found.append((similar, drop.real_current_minutes, drop))
        if link.drop_id is None and found:
            similar, minutes, best = max(found, key=lambda f: (f[0], f[1]))
            if minutes > 0:
                self._reward_feed(best, minutes, best.required_minutes, "inventory")

    async def _reward_poll_current_drop(self, channel: Channel) -> None:
        """Twitch's CurrentDrop answer for the watched channel (the same request the drops use every third beat)."""
        try:
            context = await self.gql_request(GQL_QUERIES["CurrentDrop"].with_variables({"channelID": str(channel.id), "channelLogin": ""}))
        except Exception as exc:
            self._reward_note_seen("current_drop", "ошибка запроса")
            logger.warning("[НАГРАДА] Запрос CurrentDrop не удался: %s", exc, exc_info=True)
            return
        data = context.get("data") if isinstance(context, dict) else None
        user = data.get("currentUser") if isinstance(data, dict) else None
        session = user.get("dropCurrentSession") if isinstance(user, dict) else None
        if not isinstance(session, dict):
            self._reward_note_seen("current_drop", "нет сессии")
            return
        drop_id = session.get("dropID")
        self._reward_note_seen("current_drop", f"{drop_id}={session.get('currentMinutesWatched')}")
        drop = self._drops.get(drop_id)
        if drop is not None and self.reward_target is not None:
            self._reward_feed(drop, session.get("currentMinutesWatched"), session.get("requiredMinutesWatched"), "current_drop")

    def _reward_hero_status(self, channel: Channel, target: dict, minutes: int, goal: int) -> None:
        """No Twitch drop is linked yet: the hero shows the reward watch itself (the local estimate, marked as such)."""
        pct = round(minutes / goal * 100) if goal else 0
        STATE_BRIDGE.active_drop = {
            "id": f"reward:{target['id']}", "name": target["name"], "game": target["category"]["name"],
            "current_minutes": minutes, "required_minutes": goal, "progress_percent": pct,
            "remaining_seconds": max(0, (goal - minutes) * 60), "channel_name": channel.name, "channel_id": "twitch-streamless",
            "is_claimed": False, "can_claim": False, "source": "local", "reward": True,
        }

    def _reward_warn_no_progress(self) -> None:
        """Once: ten minutes of watching and Twitch never reported progress for a drop we could link - say what we did see."""
        self._reward_warned = True
        special = [
            f"{c.name}: " + ", ".join(f"{d.name} {d.real_current_minutes}/{d.required_minutes}" + (" (забран)" if d.is_claimed else "") for d in c.drops)
            for c in self.inventory if self._is_special_game(c.game)
        ]
        logger.warning(
            "[НАГРАДА] Кампания «%s»: за %s мин просмотра Twitch не прислал прогресса ни одного подходящего дропа. "
            "drop-progress событий: %s (%s); ответов CurrentDrop: %s (%s); спец-кампании инвентаря: %s",
            self.reward_target["name"], round(REWARD_NO_PROGRESS_SECONDS / 60), len(self._reward_seen["pubsub"]),
            ", ".join(self._reward_seen["pubsub"][-5:]) or "-", len(self._reward_seen["current_drop"]),
            ", ".join(self._reward_seen["current_drop"][-5:]) or "-", "; ".join(special) or "нет")

    def _reward_note_claim(self, drop: TimedDrop) -> None:
        """Twitch says the linked drop was claimed: the day's goal is reached whatever the minutes said."""
        if self.reward_target is not None and self._reward_link.drop_id == drop.id:
            link = self._reward_link
            reward_watch.REWARD_WATCH.ledger.set_twitch_progress(self.reward_target["id"], max(link.minutes, link.required), link.required, True)

    def _reward_stop_target(self, reason: str) -> bool:
        """Stops watching the reward campaign and re-evaluates (drops or the next campaign). Always False (for a tick's return)."""
        target = self.reward_target
        if target is None:
            return False
        logger.info("[НАГРАДА] Кампания «%s»: %s. Останавливаем просмотр.", target["name"], reason)
        self._set_reward_target(None)
        self._reward_slot_pick = False
        self.stop_watching()
        self.change_state(State.GAMES_UPDATE)
        return False

    def reward_settings_changed(self) -> None:
        """The reward settings changed: stop at once when the watched campaign was switched off or hidden, when it is a slot
        pick and the slot was turned off, or when it is no longer in the queue (a forced one does not need the queue)."""
        enabled = STATE_BRIDGE.reward_campaigns_enabled
        hidden = set(STATE_BRIDGE.reward_hidden)
        forced_id = reward_watch.reward_id(getattr(self, "forced_game", None))
        if forced_id and (not enabled or forced_id in hidden):
            self._clear_forced_reward()
        target = self.reward_target
        if target is None:
            return
        queue = getattr(self.settings, "priority", None)
        if not enabled or target["id"] in hidden:
            self._reward_stop_target("отключена или скрыта")
        elif target["id"] != forced_id:
            if self._reward_slot_pick and not STATE_BRIDGE.reward_daily_slot:
                self._reward_stop_target("дневной слот отключён в настройках")
            elif queue is not None and reward_watch.reward_key(target["id"]) not in list(queue):
                self._reward_stop_target("её убрали из очереди")

    async def _reward_tick(self, channel: Channel) -> bool:
        """One watch beat for the reward campaign (the same send_watch the drops use). Counts the real time since the last good
        beat locally and returns True when the day's goal is reached: by Twitch's own progress of the linked drop when it
        reports any (the local count never ends the day before it, only a 90 minute cap does), by the local count otherwise.
        Three failed beats in a row put the channel on cooldown and switch; 15 minutes without a good beat drop the campaign."""
        target = self.reward_target
        interval = WATCH_INTERVAL.total_seconds()
        succeeded = await channel.send_watch()
        if succeeded:
            await self._send_points_beat(channel)
        if self.reward_target is not target:
            return False  # switched, hidden or finished while the beat was in flight: it counts for nothing
        if self._reward_slot_pick and not STATE_BRIDGE.reward_daily_slot:
            return self._reward_stop_target("дневной слот отключён в настройках")
        reason = self._reward_ineligible_reason(ignore_done=True)
        if reason:
            return self._reward_stop_target(reason)
        now = time()
        STATE_BRIDGE.reward_watching = {"id": target["id"], "name": target["name"]}
        ledger = reward_watch.REWARD_WATCH.ledger
        if succeeded:
            self._reward_failed_beats = 0
            self._reward_last_success = now
            last, self._reward_last_tick = self._reward_last_tick, now
            if last is not None and 0 < now - last <= 2 * interval:
                ledger.add_seconds(target["id"], now - last)
                if self._reward_slot_pick:
                    ledger.add_slot_seconds(now - last)
        else:
            self._reward_failed_beats += 1
            logger.log(CALL, f"Watch requested failed for channel: {channel.name}")
            if self._reward_last_success is not None and now - self._reward_last_success >= REWARD_STALL_SECONDS:
                logger.warning("[НАГРАДА] Кампания «%s»: нет успешных отправок %s мин. Сбрасываем и пересматриваем выбор.",
                               target["name"], round((now - self._reward_last_success) / 60))
                if not self._reward_skip_for_a_while("нет успешных отправок"):
                    self._set_reward_target(None)
                    self._reward_slot_pick = False
                    self.stop_watching()
                    self.change_state(State.GAMES_UPDATE)
                return False
            if self._reward_failed_beats >= REWARD_FAILED_BEATS:
                logger.warning("[НАГРАДА] Канал %s не принимает просмотр (%s неудач подряд): кулдаун 15 мин, ищем другой.",
                               channel.name, self._reward_failed_beats)
                self.streamer_cooldowns[channel.id] = now + 900.0
                self._reward_failed_beats = 0
                self.stop_watching()
                self.change_state(State.CHANNEL_SWITCH)
                return False
        if succeeded:
            self._reward_poll_counter += 1
            if self._reward_poll_counter % 3 == 0:
                await self._reward_poll_current_drop(channel)
                if self.reward_target is not target:
                    return False
        if (self._reward_link.drop_id is None and not self._reward_warned and self._reward_started_at is not None
                and now - self._reward_started_at >= REWARD_NO_PROGRESS_SECONDS):
            self._reward_warn_no_progress()
        current = self._reward_current_view() or {}
        minutes = current.get("watchedToday", 0)
        goal = target["dailyGoal"]
        if STATE_BRIDGE.reward_drop_id is None:
            self._reward_hero_status(channel, target, minutes, goal)
        line = reward_watch.status_line(channel.name, target["category"]["name"], target["name"], minutes, goal, current.get("progressSource"))
        self.gui.status.update(line)
        if minutes != self._reward_logged_minutes:
            self._reward_logged_minutes = minutes
            STATE_BRIDGE.add_log("INFO", line)
        if current.get("doneToday"):
            self._reward_goal_reached(target, minutes, bool(current.get("cappedToday")))
            return True
        if self._reward_slot_pick:
            slot_minutes, budget = self._slot_budget_and_minutes(list(getattr(self.settings, "priority", None) or []))
            if budget and slot_minutes >= budget:
                self._log_slot_limit_once()
                self._reward_stop_target("дневной лимит слота исчерпан")
        return False

    def _reward_goal_reached(self, target: dict, minutes: int, capped: bool = False) -> None:
        reward_watch.REWARD_WATCH.ledger.save()
        if capped:
            local = reward_watch.REWARD_WATCH.ledger.minutes_today(target["id"])
            logger.warning("[НАГРАДА] Twitch засчитал кампании «%s» только %s/%s мин за %s мин просмотра: слот на сегодня закрыт.",
                           target["name"], minutes, target["dailyGoal"], local)
            STATE_BRIDGE.add_log("INFO", f"[НАГРАДА] Twitch засчитал «{target['name']}» только {minutes}/{target['dailyGoal']} мин: слот на сегодня закрыт.")
        else:
            self._notify_daily_goal(target, minutes)
        if reward_watch.reward_id(getattr(self, "forced_game", None)) == target["id"]:
            logger.info("[НАГРАДА] Принудительный фокус выполнен. Возврат в авто-режим.")
            self._clear_forced_reward()
        self._set_reward_target(None)
        self._reward_slot_pick = False
        self.stop_watching()
        self.change_state(State.GAMES_UPDATE)

    def _note_reward_earned(self, notification: JsonType) -> None:
        """A quest notification arrived: log its allowlisted fields. Only a type that means "earned" marks the campaign it
        belongs to (until the campaign ends); anything else is only logged."""
        ntype = notification.get("type")
        logger.info("Reward notification %s: keys=%s fields=%s", ntype, sorted(str(k) for k in notification),
                    reward_watch.notification_fields(notification))
        if not reward_watch.is_earned_type(ntype):
            return
        viewed = reward_watch.REWARD_WATCH.view(STATE_BRIDGE.reward_campaigns, STATE_BRIDGE.reward_hidden, STATE_BRIDGE.reward_categories)
        matched = reward_watch.match_earned(notification, viewed)
        if matched is not None:
            campaign = next((c for c in STATE_BRIDGE.reward_campaigns if c.get("id") == matched), {})
            reward_watch.REWARD_WATCH.ledger.mark_earned(matched, until=reward_watch.parse_moment(campaign.get("endsAt")))
            logger.info("[НАГРАДА] Награда кампании %s получена: больше её не смотрим.", matched)
            if self.reward_target is not None:
                reason = self._reward_ineligible_reason()
                if reason:
                    self._reward_stop_target(reason)
            return
        target = self.reward_target
        if target is None:
            return
        if reward_watch.mentions_other_campaign(notification, target["id"], viewed):
            logger.info("[НАГРАДА] Уведомление называет другую кампанию: значок за сегодня «%s» не засчитан.", target["name"])
            return
        # a daily reward (a badge a day) of the campaign being watched: today's item, the campaign goes on
        reward_watch.REWARD_WATCH.ledger.mark_daily_reward(target["id"])
        logger.info("[НАГРАДА] Значок за сегодня получен: «%s».", target["name"])

    async def _validate_category(self, name: str) -> Optional[dict]:
        """Asks Twitch for the game with this name (the directory lookup). None only for a clean answer that says there is
        no such game; an error, an empty or an odd answer raises, so it is never taken for "no category"."""
        response = await self.gql_request(GQL_QUERIES["SlugRedirect"].with_variables({"name": name}))
        data = response.get("data") if isinstance(response, dict) else None
        if not isinstance(data, dict) or response.get("errors") or "game" not in data:
            raise ValueError(f"unexpected answer to the game lookup for {name!r}")
        game = data["game"]
        if game is None:
            return None
        if not isinstance(game, dict) or not game.get("slug"):
            raise ValueError(f"the game lookup for {name!r} returned a game without a slug")
        return {"name": game.get("displayName") or game.get("name") or name, "slug": game["slug"]}

    def _schedule_category_resolution(self) -> None:
        """Starts the category lookups in the background (one cycle at a time); the drops path never waits for them."""
        if not STATE_BRIDGE.reward_campaigns_enabled:
            return
        task = getattr(self, "_category_task", None)
        if task is not None and not task.done():
            return
        self._category_task = asyncio.create_task(self._resolve_categories())

    async def _resolve_categories(self) -> None:
        """One bounded cycle of category lookups (see CATEGORY_* limits). Results reach the state as they are found; an idle
        engine re-evaluates when one turns up so a queued campaign can start."""
        try:
            found = await asyncio.wait_for(
                reward_watch.REWARD_WATCH.resolver.resolve(
                    STATE_BRIDGE.reward_campaigns, STATE_BRIDGE.reward_categories, self._validate_category,
                    max_lookups=CATEGORY_LOOKUPS_PER_CYCLE, lookup_timeout=CATEGORY_LOOKUP_TIMEOUT),
                CATEGORY_CYCLE_BUDGET)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            logger.warning("[НАГРАДА] Поиск категорий не уложился в %s с: продолжим в следующий раз", CATEGORY_CYCLE_BUDGET)
            return
        except Exception as exc:
            logger.warning("[НАГРАДА] Поиск категорий не удался: %s", exc, exc_info=True)
            return
        if found:
            self._run_auto_queue_hook()
        if found and self._state is State.IDLE:
            self.change_state(State.GAMES_UPDATE)

    def _notify_daily_goal(self, target: dict, minutes: int) -> None:
        """The daily goal is reached: the console line and the app's usual toast (once per campaign and UTC day, honouring
        the Windows notifications switch)."""
        done = max(1, reward_watch.REWARD_WATCH.ledger.days_done(target["id"], target["dailyGoal"]))
        text = reward_watch.daily_goal_text(target["name"], done, reward_watch.campaign_days(target.get("summary")))
        logger.info("[НАГРАДА] %s (%s/%s мин). До завтра (UTC) не смотрим.", text, minutes, target["dailyGoal"])
        STATE_BRIDGE.add_log("INFO", f"[НАГРАДА] {text}")
        try:
            import notifications
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            notifications.NOTIFIER.notify("reward_daily_goal", f"{target['id']}:{day}", "Hell Harvest", text)
        except Exception as exc:
            logger.warning("[НАГРАДА] Уведомление о дневной цели не отправлено: %s", exc, exc_info=True)

    def _reward_skip_for_a_while(self, reason: str = "нет стримов") -> bool:
        """The campaign cannot be watched now (no live stream in its category, stalled): the daily slot skips it for 15
        minutes, drops go meanwhile. A forced campaign is never skipped (False)."""
        target = self.reward_target
        if target is None or reward_watch.reward_id(getattr(self, "forced_game", None)) == target["id"]:
            return False
        self._reward_backoff[target["id"]] = time() + reward_watch.BACKOFF_SECONDS
        STATE_BRIDGE.reward_backoff = dict(self._reward_backoff)
        logger.info("[НАГРАДА] В категории «%s» %s, вернёмся через 15 мин", target["category"]["name"], reason)
        STATE_BRIDGE.add_log("INFO", f"[НАГРАДА] В категории «{target['category']['name']}» {reason}, вернёмся через 15 мин")
        self._set_reward_target(None)
        self._reward_slot_pick = False
        self.stop_watching()
        self.change_state(State.GAMES_UPDATE)
        return True

    def _run_auto_queue_hook(self) -> None:
        """Lets the service append new farmable reward campaigns to the queue (when that switch is on)."""
        hook = getattr(STATE_BRIDGE, "reward_auto_queue_hook", None)
        if hook is None:
            return
        try:
            hook()
        except Exception as exc:
            logger.warning("[НАГРАДА] Автодобавление в очередь не удалось: %s", exc, exc_info=True)

    async def _reward_channels_fetch(self) -> None:
        """Live channels of the reward campaign's category (any stream: the drops tag is not needed), the watched one first."""
        category = self.reward_target["category"]
        self.gui.status.update(_("gui", "status", "gathering"))
        game = self.wanted_games[0] if self.wanted_games else Game({"id": 0, "displayName": category["name"], "slug": category["slug"]})
        streams = await self.get_live_streams(game, limit=20, drops_enabled=False)
        watching = self.watching_channel.get_with_default(None)
        watching_id = watching.id if watching is not None else None
        fresh = [ch for ch in streams
                 if ch.game is not None and smart_game_match(ch.game.name, category["name"]) and not self.is_channel_ignored(ch)]
        fresh.sort(key=lambda ch: (ch.id != watching_id, -(ch.viewers or 0)))
        ordered = [self.channels.get(ch.id, ch) for ch in fresh[:MAX_CHANNELS]]
        keep = {ch.id for ch in ordered}
        stale = [WebsocketTopic.as_str(kind, name, cid) for cid in self.channels if cid not in keep
                 for kind, name in (("Channel", "StreamState"), ("Channel", "StreamUpdate"))]
        if stale:
            self.websocket.remove_topics(stale)
        self.channels.clear()
        self.gui.channels.clear()
        topics: list[WebsocketTopic] = []
        for ch in ordered:
            self.channels[ch.id] = ch
            ch.display(add=True)
            topics.append(WebsocketTopic("Channel", "StreamState", ch.id, self.process_stream_state))
            topics.append(WebsocketTopic("Channel", "StreamUpdate", ch.id, self.process_stream_update))
        self.websocket.add_topics(topics)
        if watching is not None:
            kept = self.channels.get(watching.id)
            if kept is not None and self.can_watch(kept):
                self.watch(kept, update_status=False)
            else:
                self.stop_watching()
        if not ordered:
            logger.info("[НАГРАДА] В категории «%s» сейчас нет подходящих стримов", category["name"])

    def set_forced_game(self, game_name: str) -> None:
        clean_name = game_name.strip()
        self.forced_game = clean_name if clean_name else None
        try:
            from gui_headless import STATE_BRIDGE
            STATE_BRIDGE.forced_game = self.forced_game
            if self.forced_game:
                STATE_BRIDGE.add_log("INFO", f"Принудительный фокус на игре: {self.forced_game}")
                logger.info(f"[FORCED FARM] Установлен принудительный фокус на игре: '{self.forced_game}'")
            else:
                STATE_BRIDGE.add_log("INFO", "Принудительный фокус сброшен. Возврат в авто-режим.")
                logger.info("[FORCED FARM] Принудительный фокус сброшен.")
        except Exception as exc:
            logger.debug("Could not set forced_game in STATE_BRIDGE: %s", exc)
        if hasattr(self, "stop_watching"):
            self.stop_watching()
        self.change_state(State.GAMES_UPDATE)

    def clear_forced_game(self) -> None:
        self.set_forced_game("")

    def stop_watching(self):
        self._reward_last_tick = None
        self._active_mining_drop = None
        self.gui.clear_drop()
        self.watching_channel.clear()
        self.gui.channels.clear_watching()

    def restart_watching(self):
        self.gui.progress.stop_timer()
        self._watching_restart.set()

    @task_wrapper
    async def process_stream_state(self, channel_id: int, message: JsonType):
        msg_type = message["type"]
        channel = self.channels.get(channel_id)
        if channel is None:
            logger.debug(f"Stream state change for an unsubscribed/pending channel: {channel_id}")
            return
        if msg_type == "viewcount":
            if not channel.online:
                # if it's not online for some reason, set it so
                channel.check_online()
            else:
                viewers = message["viewers"]
                channel.viewers = viewers
                channel.display()
                # logger.debug(f"{channel.name} viewers: {viewers}")
        elif msg_type == "stream-down":
            channel.set_offline()
        elif msg_type == "stream-up":
            channel.check_online()
        elif msg_type == "commercial":
            # skip these
            pass
        else:
            logger.warning(f"Unknown stream state: {msg_type}")

    @task_wrapper
    async def process_stream_update(self, channel_id: int, message: JsonType):
        # message = {
        #     "channel_id": "12345678",
        #     "type": "broadcast_settings_update",
        #     "channel": "channel._login",
        #     "old_status": "Old title",
        #     "status": "New title",
        #     "old_game": "Old game name",
        #     "game": "New game name",
        #     "old_game_id": 123456,
        #     "game_id": 123456
        # }
        channel = self.channels.get(channel_id)
        if channel is None:
            logger.debug(f"Broadcast settings update for an unsubscribed/pending channel: {channel_id}")
            return
        if message["old_game"] != message["game"]:
            game_change = f", game changed: {message['old_game']} -> {message['game']}"
        else:
            game_change = ''
        logger.log(CALL, f"Channel update from websocket: {channel.name}{game_change}")
        # There's no information about channel tags here, but this event is triggered
        # when the tags change. We can use this to just update the stream data after the change.
        # Use 'check_online' to introduce a delay, allowing for multiple title and tags
        # changes before we update. This eventually calls 'on_channel_update' below.
        channel.check_online()

    def on_channel_update(
        self, channel: Channel, stream_before: Stream | None, stream_after: Stream | None
    ):
        """
        Called by a Channel when it's status is updated (ONLINE, OFFLINE, title/tags change).

        NOTE: 'stream_before' gets dealocated once this function finishes.
        """
        if stream_before is None:
            if stream_after is not None:
                # Channel going ONLINE
                if self.should_switch(channel):
                    # we can watch the channel, and we should
                    self.print(_("status", "goes_online").format(channel=channel.name))
                    self.watch(channel)
                else:
                    logger.info(f"{channel.name} goes ONLINE")
            else:
                # Channel was OFFLINE and stays that way
                logger.log(CALL, f"{channel.name} stays OFFLINE")
        else:
            watching_channel = self.watching_channel.get_with_default(None)
            # check if the watching channel was the one updated
            if watching_channel is not None and watching_channel == channel:
                # NOTE: In these cases, channel was the watching channel
                if not self.can_watch(channel):
                    # we can't watch it anymore
                    if stream_after is None:
                        # Channel going OFFLINE
                        self.print(_("status", "goes_offline").format(channel=channel.name))
                    else:
                        # Channel stays ONLINE, but we can't watch it anymore
                        logger.info(
                            f"{channel.name} status has been updated, switching... "
                            f"(drops: {stream_before.drops_enabled and 'enabled' or 'disabled'} -> "
                            f"{stream_after.drops_enabled and 'enabled' or 'disabled'})"
                        )
                    self.change_state(State.CHANNEL_SWITCH)
                else:
                    # Channel stays ONLINE, and we can still watch it - no change
                    pass
            # NOTE: In these cases, it wasn't the watching channel
            elif stream_after is None:
                logger.info(f"{channel.name} goes OFFLINE")
            else:
                # Channel stays ONLINE, but has been updated
                logger.info(
                    f"{channel.name} status has been updated "
                    f"(drops: {stream_before.drops_enabled and 'enabled' or 'disabled'} -> "
                    f"{stream_after.drops_enabled and 'enabled' or 'disabled'})"
                )
                if self.should_switch(channel):
                    # ... and we should watch it
                    self.watch(channel)
        channel.display()

    @task_wrapper
    async def process_drops(self, user_id: int, message: JsonType):
        # Message examples:
        # {"type": "drop-progress", data: {"current_progress_min": 3, "required_progress_min": 10}}
        # {"type": "drop-claim", data: {"drop_instance_id": ...}}
        msg_type: str = message["type"]
        if msg_type not in ("drop-progress", "drop-claim"):
            return
        drop_id: str = message["data"]["drop_id"]
        drop: TimedDrop | None = self._drops.get(drop_id)
        watching_channel: Channel | None = self.watching_channel.get_with_default(None)
        if msg_type == "drop-claim":
            if drop is None:
                logger.error(
                    f"Received a drop claim ID for a non-existing drop: {drop_id}\n"
                    f"Drop claim ID: {message['data']['drop_instance_id']}"
                )
                return
            drop.update_claim(message["data"]["drop_instance_id"])
            self._reward_note_claim(drop)
            campaign = drop.campaign
            await drop.claim()
            drop.display()
            # About 4-20s after claiming the drop, next drop can be started
            # by re-sending the watch payload. We can test for it by fetching the current drop
            # via GQL, and then comparing drop IDs.
            await asyncio.sleep(4)
            if watching_channel is not None:
                for attempt in range(8):
                    context = await self.gql_request(
                        GQL_QUERIES["CurrentDrop"].with_variables(
                            {"channelID": str(watching_channel.id)}
                        )
                    )
                    drop_data: JsonType | None = (
                        context["data"]["currentUser"]["dropCurrentSession"]
                    )
                    if drop_data is None or drop_data["dropID"] != drop.id:
                        break
                    await asyncio.sleep(2)
            if campaign.can_earn(watching_channel):
                self.restart_watching()
            else:
                self.change_state(State.INVENTORY_FETCH)
            return
        assert msg_type == "drop-progress"
        if self.reward_target is not None:
            self._reward_note_seen("pubsub", f"{drop.name if drop is not None else drop_id}={message['data'].get('current_progress_min')}")
        if drop is not None:
            drop_text = (
                f"{drop.name} ({drop.campaign.game}, "
                f"{message['data']['current_progress_min']}/"
                f"{message['data']['required_progress_min']})"
            )
        else:
            drop_text = "<Unknown>"
        logger.log(CALL, f"Drop update from websocket: {drop_text}")
        watching = self.watching_channel.get_with_default(None)
        if drop is not None and (drop.can_earn(watching) or not drop.is_claimed):
            # the received payload is for the drop we expected
            if self.reward_target is not None:
                self._reward_apply_progress(drop, message["data"]["current_progress_min"], message["data"].get("required_progress_min"))
            else:
                drop.update_minutes(message["data"]["current_progress_min"])
            if drop.current_minutes >= drop.required_minutes and not drop.is_claimed:
                if getattr(self, "auto_claim_drops_enabled", True):
                    logger.info(
                        f"Drop reached 100% progress via websocket: {drop.name} "
                        f"({drop.current_minutes}/{drop.required_minutes}). Auto-claiming..."
                    )
                    if drop.claim_id is None:
                        with suppress(Exception):
                            await drop.generate_claim()
                    await drop.claim(completed_live=True)
                    drop.display()
                    if not drop.campaign.can_earn(watching):
                        self.change_state(State.GAMES_UPDATE)
                else:
                    logger.info(
                        f"Drop '{drop.name}' reached 100% via websocket. "
                        f"Auto-claim is disabled (ready for manual claim in UI)."
                    )

    @task_wrapper
    async def process_notifications(self, user_id: int, message: JsonType):
        if message["type"] == "create-notification":
            data: JsonType = message["data"]["notification"]
            if "quests_viewer" in str(data.get("type")):
                self._note_reward_earned(data)
            if data["type"] in (
                "user_drop_reward_reminder_notification",  # drop confirmation
                "quests_viewer_reward_campaign_earned_emote",  # emote confirmation
                # badge confirmation?
            ):
                self.change_state(State.INVENTORY_FETCH)
                await self.gql_request(
                    GQL_QUERIES["NotificationsDelete"].with_variables(
                        {"input": {"id": data["id"]}}
                    )
                )

    @task_wrapper
    async def process_points(self, user_id: int, message: JsonType):
        if not getattr(self, "claim_channel_points_enabled", True):
            return
        msg_type = message.get("type")
        data = message.get("data", {}) if isinstance(message, dict) else {}
        if msg_type == "claim-available":
            claim_data = data.get("claim", {}) if isinstance(data, dict) else {}
            claim_id = claim_data.get("id")
            channel_id = claim_data.get("channel_id")
            if claim_id and channel_id:
                try:
                    claim_query = GQL_QUERIES["ClaimCommunityPoints"].with_variables(
                        {
                            "input": {
                                "claimID": str(claim_id),
                                "channelID": str(channel_id),
                            }
                        }
                    )
                    await self.gql_request(claim_query)
                    from gui_headless import STATE_BRIDGE
                    STATE_BRIDGE.channel_points_earned += 50
                    logger.info(f"[БАЛЛЫ КАНАЛА] Успешно забран сундук через WebSocket! (+50 баллов, всего: {STATE_BRIDGE.channel_points_earned})")
                except Exception as e:
                    logger.debug(f"Error claiming points via PubSub: {e}")

    async def claim_channel_points_if_available(self, channel: Channel) -> int:
        if not getattr(self, "claim_channel_points_enabled", True):
            return 0
        # gql_request would start the login flow for a logged-out engine, so check the state first
        if not self._auth_state._logged_in.is_set() or not channel or not channel.id:
            return 0
        login = getattr(channel, "_login", None) or getattr(channel, "name", None)
        if not login:
            return 0

        try:
            query = GQL_QUERIES["ChannelPointsContext"].with_variables(
                {"channelLogin": str(login)}
            )
            # gql_request keeps retrying on Twitch service errors; this runs inside the watch loop, which must not wait for it
            resp = await asyncio.wait_for(self.gql_request(query), timeout=15)
            data = resp.get("data", {}) if isinstance(resp, dict) else {}
            comm_points = data.get("communityPoints")
            if comm_points is None:  # the shape of the full persisted query
                node = data
                for key in ("community", "channel", "self", "communityPoints"):
                    node = node.get(key) if isinstance(node, dict) else None
                comm_points = node
            if not isinstance(comm_points, dict):
                self._warn_points_once("unexpected reply", f"ChannelPointsContext reply has no communityPoints (data keys: {sorted(data) if isinstance(data, dict) else type(data).__name__}); chest claiming is not working")
                return 0
            available_claim = comm_points.get("availableClaim")
            if available_claim and isinstance(available_claim, dict):
                claim_id = available_claim.get("id")
                if claim_id:
                    claim_query = GQL_QUERIES["ClaimCommunityPoints"].with_variables(
                        {
                            "input": {
                                "claimID": str(claim_id),
                                "channelID": str(channel.id),
                            }
                        }
                    )
                    await asyncio.wait_for(self.gql_request(claim_query), timeout=15)
                    from gui_headless import STATE_BRIDGE
                    STATE_BRIDGE.channel_points_earned += 50
                    logger.info(f"[БАЛЛЫ КАНАЛА] Забран бонусный сундук баллов на канале {channel.name}! (+50 баллов, всего: {STATE_BRIDGE.channel_points_earned})")
                    return 50
        except Exception as e:
            self._warn_points_once("request failed", f"ChannelPointsContext check for {channel.name} failed: {e}", exc_info=True)
        return 0

    async def _send_points_beat(self, channel: Channel) -> None:
        """Playback advances drops and reward campaigns; channel points are credited only for the minute-watched event, so
        it goes with every good watch beat while point collection is on."""
        if getattr(self, "claim_channel_points_enabled", True) and not await channel._send_watch_spade():
            self._warn_points_once("watch event", f"minute-watched event for {channel.name} was not accepted: channel points will not grow")

    def _warn_points_once(self, kind: str, message: str, *, exc_info: bool = False) -> None:
        """The chest check runs every minute: the first failure of each kind is a WARNING, repeats stay at DEBUG."""
        reported = self.__dict__.setdefault("_points_failures_reported", set())
        if kind in reported:
            logger.debug(message)
            return
        reported.add(kind)
        logger.warning(message, exc_info=exc_info)

    async def get_auth(self) -> _AuthState:
        await self._auth_state.validate()
        return self._auth_state

    @asynccontextmanager
    async def request(
        self, method: str, url: URL | str, *, invalidate_after: datetime | None = None, **kwargs
    ) -> abc.AsyncIterator[aiohttp.ClientResponse]:
        session = await self.get_session()
        method = method.upper()
        if self.settings.proxy and "proxy" not in kwargs:
            kwargs["proxy"] = self.settings.proxy
        logger.debug(f"Request: ({method=}, {url=}, kwargs={_redact_request_kwargs(kwargs)})")
        session_timeout = timedelta(seconds=session.timeout.total or 0)
        backoff = ExponentialBackoff(maximum=3*60)
        for delay in backoff:
            if self.gui.close_requested:
                raise ExitRequest()
            elif (
                invalidate_after is not None
                # account for the expiration landing during the request
                and datetime.now(timezone.utc) >= (invalidate_after - session_timeout)
            ):
                raise RequestInvalid()
            response: aiohttp.ClientResponse | None = None
            try:
                response = await self.gui.coro_unless_closed(
                    session.request(method, url, **kwargs)
                )
                assert response is not None
                logger.debug(f"Response: {response.status}: {response}")
                if response.status < 500:
                    # pre-read the response to avoid getting errors outside of the context manager
                    raw_response = await response.read()  # noqa
                    yield response
                    return
                self.print(_("error", "site_down").format(seconds=round(delay)))
            except aiohttp.ClientConnectorCertificateError:
                # for a case where SSL verification fails
                raise
            except (
                aiohttp.ClientConnectionError, asyncio.TimeoutError, aiohttp.ClientPayloadError
            ):
                # connection problems, retry
                if backoff.steps > 1:
                    # just so that quick retries that sometimes happen, aren't shown
                    self.print(
                        _("error", "no_connection").format(seconds=round(delay), url=str(url))
                    )
            finally:
                if response is not None:
                    response.release()
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.gui.wait_until_closed(), timeout=delay)

    @overload
    async def gql_request(self, ops: GQLOperation) -> JsonType:
        ...

    @overload
    async def gql_request(self, ops: list[GQLOperation]) -> list[JsonType]:
        ...

    async def gql_request(
        self, ops: GQLOperation | list[GQLOperation]
    ) -> JsonType | list[JsonType]:
        gql_logger.debug(f"GQL Request: {ops}")
        backoff = ExponentialBackoff(maximum=60)
        # Use a flag to retry the request a single time, if a specific set of errors is encountered
        single_retry: bool = True
        for delay in backoff:
            async with self._qgl_limiter:
                auth_state = await self.get_auth()
                async with self.request(
                    "POST",
                    "https://gql.twitch.tv/gql",
                    json=ops,
                    headers=auth_state.headers(user_agent=self._client_type.USER_AGENT, gql=True),
                ) as response:
                    response_json: JsonType | list[JsonType] = await response.json()
            gql_logger.debug(f"GQL Response: {response_json}")
            orig_response = response_json
            if isinstance(response_json, list):
                response_list = response_json
            else:
                response_list = [response_json]
            force_retry: bool = False
            for response_json in response_list:
                # GQL error handling
                if "errors" in response_json:
                    for error_dict in response_json["errors"]:
                        if "message" in error_dict:
                            if (
                                single_retry
                                and error_dict["message"] in (
                                    "service error",
                                    "PersistedQueryNotFound",
                                )
                            ):
                                logger.error(
                                    f"Retrying a {error_dict['message']} for "
                                    f"{response_json['extensions']['operationName']}"
                                )
                                single_retry = False
                                if delay < 5:
                                    # overwrite the delay if too short
                                    delay = 5
                                force_retry = True
                                break
                            elif (
                                error_dict["message"] == "server error"
                                # a field Twitch still cannot fill after the retry (the owner of a streamer's own
                                # campaign): that field is lost, the rest of the answer is good. Campaign details only:
                                # a nulled claim reads as "already claimed", a nulled dashboard as "no campaigns"
                                or (
                                    error_dict["message"] == "service error"
                                    and error_dict.get("path")
                                    and response_json.get("data")
                                    and (response_json.get("extensions") or {}).get("operationName")
                                    == GQL_QUERIES["CampaignDetails"]["operationName"]
                                )
                            ):
                                # nullify the key the error path points to
                                data_dict: Any = response_json["data"]
                                path: list[str] = error_dict.get("path", [])
                                try:
                                    for key in path[:-1]:
                                        data_dict = data_dict[key]
                                    data_dict[path[-1]] = None
                                except (KeyError, IndexError, TypeError):
                                    pass  # a parent on the path is already null or missing: nothing left to clear
                                break
                            elif (
                                error_dict["message"] in (
                                    "service timeout",
                                    "request cancelled",
                                    "service unavailable",
                                    "context deadline exceeded",
                                )
                            ):
                                force_retry = True
                                break
                    else:
                        raise GQLException(response_json['errors'])
                # Other error handling
                elif "error" in response_json:
                    raise GQLException(
                        f"{response_json['error']}: {response_json['message']}"
                    )
                if force_retry:
                    break
            else:
                return orig_response
            await asyncio.sleep(delay)
        raise RuntimeError("Retry loop was broken")

    def _merge_data(self, primary_data: JsonType, secondary_data: JsonType) -> JsonType:
        merged = {}
        for key in set(chain(primary_data.keys(), secondary_data.keys())):
            in_primary = key in primary_data
            if in_primary and key in secondary_data:
                vp = primary_data[key]
                vs = secondary_data[key]
                if vp is None or vs is None:  # one side has no value ("allow": null): the other one, never a failed inventory
                    merged[key] = vs if vp is None else vp
                    continue
                if not isinstance(vp, type(vs)) or not isinstance(vs, type(vp)):
                    raise MinerException("Inconsistent merge data")
                if isinstance(vp, dict):  # both are dicts
                    merged[key] = self._merge_data(vp, vs)
                else:
                    # use primary value
                    merged[key] = vp
            elif in_primary:
                merged[key] = primary_data[key]
            else:  # in campaigns only
                merged[key] = secondary_data[key]
        return merged

    async def fetch_campaigns(
        self, campaigns_chunk: list[tuple[str, JsonType]]
    ) -> dict[str, JsonType]:
        campaign_ids: dict[str, JsonType] = dict(campaigns_chunk)
        auth_state = await self.get_auth()
        response_list: list[JsonType] = await self.gql_request(
            [
                GQL_QUERIES["CampaignDetails"].with_variables(
                    {"channelLogin": str(auth_state.user_id), "dropID": cid}
                )
                for cid in campaign_ids
            ]
        )
        fetched_data: dict[str, JsonType] = {}
        for response_json in response_list:
            campaign_data = ((response_json.get("data") or {}).get("user") or {}).get("dropCampaign")
            if isinstance(campaign_data, dict) and campaign_data.get("id"):
                fetched_data[campaign_data["id"]] = campaign_data
        # The details come first: the dashboard (hash 69750554) lists timeBasedDrops as bare skeletons (id and minutes only),
        # and a list is taken whole from the first side, so the dashboard first left every drop without name, benefits or dates.
        return self._merge_data(fetched_data, campaign_ids)

    def _tv_discovery_games(self) -> list[str]:
        """Games of interest: the user's priority games first, then the installed games the app knows."""
        from campaigns_fetcher import CAMPAIGNS_FETCHER
        names = [g for g in self.settings.priority if not reward_watch.is_reward_key(g)]
        names += CAMPAIGNS_FETCHER.get_installed_game_names()
        seen: set[str] = set()
        return [n for n in names if n.strip() and not (n.casefold() in seen or seen.add(n.casefold()))]

    async def _maybe_discover_via_channels(self, inventory_data: dict[str, JsonType], dashboard_campaigns: list[JsonType]) -> dict[str, JsonType]:
        """TV client + empty dashboard: find campaigns through live channels and merge them; returns what was found.
        Throttled, and a failure never breaks the inventory load."""
        if self._client_type is not ClientType.SMARTBOX or dashboard_campaigns:
            return {}
        now = monotonic()
        if self._tv_discovery_at is not None and now - self._tv_discovery_at < TV_DISCOVERY_INTERVAL:
            return {}
        try:
            found, complete = await self._discover_via_channels(inventory_data)
        except Exception as exc:
            logger.warning("Channel campaign discovery failed: %s", exc, exc_info=True)
            return {}
        # complete: next pass in TV_DISCOVERY_INTERVAL; incomplete: in DISCOVERY_RETRY_AFTER
        self._tv_discovery_at = now if complete else now - TV_DISCOVERY_INTERVAL + DISCOVERY_RETRY_AFTER
        inventory_data.update(found)
        if found:
            logger.info("Channel campaign discovery found %d campaign(s) the TV dashboard did not list", len(found))
        return found

    async def _discover_via_channels(
        self, inventory_data: dict[str, JsonType], games: list[str] | None = None
    ) -> tuple[dict[str, JsonType], bool]:
        """Game directory -> live drops channels -> AvailableDrops campaign ids -> CampaignDetails, all batched; every
        campaign is Twitch's own (CampaignDetails), only ACTIVE or UPCOMING ones. `games`: the games to search (at most
        TV_DISCOVERY_MAX_GAMES), else the TV fallback's games of interest. Returns the found campaigns and whether every
        batch answered."""
        games = (games if games is not None else self._tv_discovery_games())[:TV_DISCOVERY_MAX_GAMES]
        if not games:
            return {}, True
        guessed_slugs = [Game({"id": 1, "name": g}).slug for g in games]
        dir_options = {"includeRestricted": ["SUB_ONLY_LIVE"], "systemFilters": ["DROPS_ENABLED"]}
        directories = await self.gql_request([
            GQL_QUERIES["GameDirectory"].with_variables({
                "limit": TV_DISCOVERY_MAX_CHANNELS,
                "slug": slug,
                "options": dir_options,
            })
            for slug in guessed_slugs
        ])
        missed = [
            (g, slug)
            for g, slug, directory in zip(games, guessed_slugs, directories)
            if not (directory.get("data") or {}).get("game")
        ]
        if missed:
            try:
                redirects = await self.gql_request([
                    GQL_QUERIES["SlugRedirect"].with_variables({"name": g})
                    for g, _ in missed
                ])
                resolved_slugs = [
                    real_slug
                    for (_, old_slug), redir in zip(missed, redirects)
                    if (real_slug := ((redir.get("data") or {}).get("game") or {}).get("slug")) and real_slug != old_slug
                ]
                if resolved_slugs:
                    directories.extend(await self.gql_request([
                        GQL_QUERIES["GameDirectory"].with_variables({
                            "limit": TV_DISCOVERY_MAX_CHANNELS,
                            "slug": real_slug,
                            "options": dir_options,
                        })
                        for real_slug in resolved_slugs
                    ]))
            except Exception as exc:
                logger.debug("TV channel discovery SlugRedirect fallback failed: %s", exc)
        channel_ids: dict[str, None] = {}  # ordered set
        for directory in directories:
            edges = (((directory.get("data") or {}).get("game") or {}).get("streams") or {}).get("edges") or []
            for edge in edges[:TV_DISCOVERY_MAX_CHANNELS]:
                broadcaster = (edge.get("node") or {}).get("broadcaster")
                if broadcaster:
                    channel_ids[str(broadcaster["id"])] = None
        # a failed batch is skipped, not fatal: the rest still counts, and the pass is reported incomplete (retried soon)
        complete = True
        campaign_ids: dict[str, None] = {}
        for ids in chunk(list(channel_ids), 20):
            try:
                responses = await self.gql_request([GQL_QUERIES["AvailableDrops"].with_variables({"channelID": i}) for i in ids])
            except Exception as exc:
                logger.warning("Channel campaign discovery: a batch of %d channels failed: %s", len(ids), exc)
                complete = False
                continue
            for resp in responses:
                for camp in ((resp.get("data") or {}).get("channel") or {}).get("viewerDropCampaigns") or []:
                    if camp["id"] not in inventory_data:
                        campaign_ids[camp["id"]] = None
        found: dict[str, JsonType] = {}
        for ids in chunk(list(campaign_ids), 20):
            try:
                details = await self.fetch_campaigns([(cid, {}) for cid in ids])
            except Exception as exc:
                logger.warning("Channel campaign discovery: details of %d campaigns failed: %s", len(ids), exc)
                complete = False
                continue
            for cid, camp in details.items():
                # a streamer's own campaign (channel badges, sub rewards) has no game: not a drop of a queued game
                if camp.get("id") and camp.get("game") and camp.get("status") in (None, "ACTIVE", "UPCOMING"):
                    found[cid] = camp
        return found, complete

    def _catalog_extra(
        self, inventory_data: dict[str, JsonType], started_ids: abc.Iterable[str], discovered: dict[str, JsonType]
    ) -> dict[str, JsonType]:
        """Campaigns the catalog shows beyond the dashboard. None for the android login (its dashboard lists them all);
        the TV login's dashboard is empty, so its catalog is the started campaigns, the channel and the priority finds."""
        if self._client_type is ClientType.ANDROID_APP:
            return {}
        ids = set(started_ids) | discovered.keys() | self._priority_discovered.keys()
        return {cid: inventory_data[cid] for cid in ids if cid in inventory_data}

    def _start_catalog_refresh(
        self, fetcher: Any, inventory_data: dict[str, JsonType], dashboard: dict[str, JsonType],
        extra: dict[str, JsonType] | None = None,
    ) -> None:
        """Remember this fetch's campaign details, publish the catalog and make sure the light refresh task runs."""
        from twitch_catalog import CatalogRefresher
        if self._catalog_refresher is None:
            self._catalog_refresher = CatalogRefresher(fetcher)
        loop = asyncio.get_running_loop()
        # this object outlives a login change (_client_type is reassigned on login): the finds are keyed by the login
        owner = (getattr(getattr(self, "_auth_state", None), "user_id", None), getattr(self, "_client_type", None))
        self._catalog_refresher.note_inventory(
            {cid: c for cid, c in inventory_data.items() if cid in dashboard}, loop.time(), extra, owner
        )
        self._catalog_refresher.publish()
        if self._catalog_task is None or self._catalog_task.done():
            global _CATALOG_TASK
            if _CATALOG_TASK is not None and not _CATALOG_TASK.done():
                _CATALOG_TASK.cancel()  # a crashed engine's client is replaced without shutdown(): its poller must not live on
            self._catalog_task = _CATALOG_TASK = asyncio.create_task(self._catalog_refresh_loop())

    async def _catalog_refresh_loop(self) -> None:
        """Every minute checks whether the catalog is 15 min old; then 1 dashboard request + details of new ids only."""
        loop = asyncio.get_running_loop()
        refresher = self._catalog_refresher

        def request() -> Any:
            return self.gql_request(GQL_QUERIES["Campaigns"])

        while True:
            await asyncio.sleep(60)
            await refresher.refresh(request, self.fetch_campaigns, loop.time())

    async def _discover_missing_priority(self, inventory_data: dict[str, JsonType]) -> None:
        """Campaigns of priority games Twitch did not list, found through their live channels. The pass asks the directory and
        up to 20 channels per game, so it runs at most once per TV_DISCOVERY_INTERVAL; its finds are merged in between.
        Same search as the TV fallback (_discover_via_channels), so a find is Twitch's own CampaignDetails, never a campaign
        built by hand. A campaign Twitch listed itself is never replaced by a found one. A game newly added to the queue is
        searched at the next sync. Finds are kept until their campaign ends: no live channel right now does not end it.
        The TV login only: the android login gets the full dashboard (live 2026-11-28: 74 games searched, 49 s of requests,
        0 game campaigns it lacked; the 26 channel finds were streamers' own badge campaigns without a game)."""
        if self._client_type is ClientType.ANDROID_APP:
            return
        now = monotonic()

        camp_game_names = [
            (c.get("game") or {}).get("name") or (c.get("game") or {}).get("displayName") or ""
            for c in inventory_data.values()
        ]
        known_titles = {clean_title(n) for n in camp_game_names if n}

        def _matches_any_camp(p_name: str) -> bool:
            return any(list_entry_matches(n, p_name, known_titles) for n in camp_game_names)

        missing_priority_games = [
            g for g in self.settings.priority
            if not reward_watch.is_reward_key(g) and not _matches_any_camp(g)
        ]
        due = self._priority_discovery_at is None or now - self._priority_discovery_at >= TV_DISCOVERY_INTERVAL
        to_search = missing_priority_games if due else [g for g in missing_priority_games if g not in self._priority_searched]
        if to_search:
            found: dict[str, JsonType] = {}
            failed = 0
            self.gui.status.update(_("gui", "status", "fetching_campaigns"))
            for start in range(0, len(to_search), TV_DISCOVERY_MAX_GAMES):
                batch = to_search[start:start + TV_DISCOVERY_MAX_GAMES]
                try:
                    part, complete = await self._discover_via_channels(inventory_data, batch)
                except Exception as exc:
                    logger.warning("Priority game discovery failed for %s: %s", ", ".join(batch), exc, exc_info=True)
                    failed += 1
                    continue
                found.update(part)
                failed += 0 if complete else 1
            if found:
                logger.info("Priority game discovery found %d campaign(s) Twitch's dashboard did not list", len(found))
            self._priority_discovered.update(found)
            self._priority_searched = (set() if due else self._priority_searched) | set(to_search)
            if due:  # after a failure, try again soon
                self._priority_discovery_at = now if not failed else now - TV_DISCOVERY_INTERVAL + DISCOVERY_RETRY_AFTER
        elif due:
            self._priority_discovery_at = now
        current = datetime.now(timezone.utc)
        for cid, camp_data in list(self._priority_discovered.items()):
            if timestamp(camp_data.get("endAt") or "2099-01-01T00:00:00Z") <= current:  # ended: dropped from the cache
                del self._priority_discovered[cid]
            else:
                inventory_data.setdefault(cid, camp_data)

    async def fetch_inventory(self) -> None:
        status_update = self.gui.status.update
        status_update(_("gui", "status", "fetching_inventory"))
        # fetch in-progress campaigns (inventory)
        response = await self.gql_request(GQL_QUERIES["Inventory"])
        inventory: JsonType = response["data"]["currentUser"]["inventory"]
        ongoing_campaigns: list[JsonType] = inventory["dropCampaignsInProgress"] or []
        # this contains claimed benefit edge IDs, not drop IDs
        claimed_benefits: dict[str, datetime] = {
            b["id"]: timestamp(b["lastAwardedAt"]) for b in inventory["gameEventDrops"]
        }
        inventory_data: dict[str, JsonType] = {c["id"]: c for c in ongoing_campaigns}
        # fetch general available campaigns data (campaigns)
        response = await self.gql_request(GQL_QUERIES["Campaigns"])
        # The 69750554... dashboard query returns both dropCampaigns and rewardCampaignsAvailableToUser in one request
        if STATE_BRIDGE.reward_campaigns_enabled:
            try:
                if GQL_QUERIES["Campaigns"]["variables"].get("fetchRewardCampaigns"):
                    rewards_response = response
                else:
                    rewards_response = await self.gql_request(reward_campaigns.dashboard_query(GQL_QUERIES["Campaigns"], True))
                reward_campaigns.publish(STATE_BRIDGE, rewards_response)
                self._schedule_category_resolution()  # in the background: drops never wait for it
                self._run_auto_queue_hook()
            except Exception as exc:  # reward campaigns are display-only: they must never cost the drop campaigns
                logger.warning("Reward campaigns request failed: %s", exc, exc_info=True)
        available_list: list[JsonType] = response["data"]["currentUser"]["dropCampaigns"] or []
        applicable_statuses = ("ACTIVE", "UPCOMING")
        available_campaigns: dict[str, JsonType] = {
            c["id"]: c
            for c in available_list
            if c["status"] in applicable_statuses  # that are currently not expired
        }
        # fetch detailed data for each campaign, in chunks
        status_update(_("gui", "status", "fetching_campaigns"))
        fetch_campaigns_tasks: list[asyncio.Task[Any]] = [
            asyncio.create_task(self.fetch_campaigns(campaigns_chunk))
            for campaigns_chunk in chunk(available_campaigns.items(), 20)
        ]
        try:
            for coro in asyncio.as_completed(fetch_campaigns_tasks):
                chunk_campaigns_data = await coro
                # merge the inventory and campaigns datas together
                inventory_data = self._merge_data(inventory_data, chunk_campaigns_data)
        except Exception:
            # asyncio.as_completed doesn't cancel tasks on errors
            for task in fetch_campaigns_tasks:
                task.cancel()
            raise

        discovered = await self._maybe_discover_via_channels(inventory_data, available_list)
        await self._discover_missing_priority(inventory_data)

        # the in-app catalog comes from these campaigns (Twitch's own data); a failure here is logged, never raised
        from campaigns_fetcher import CAMPAIGNS_FETCHER as _catalog_fetcher
        extra = self._catalog_extra(inventory_data, (c["id"] for c in ongoing_campaigns), discovered)
        self._start_catalog_refresh(_catalog_fetcher, inventory_data, available_campaigns, extra)

        # filter out invalid campaigns
        for campaign_id in list(inventory_data.keys()):
            if inventory_data[campaign_id]["game"] is None:
                del inventory_data[campaign_id]

        if getattr(self.settings, "dump", False):
            # dump the campaigns data to the dump file
            with open(DUMP_PATH, 'a', encoding="utf8") as file:
                # we need to pre-process the inventory dump a little
                dump_data: JsonType = deepcopy(inventory_data)
                for campaign_data in dump_data.values():
                    # replace ACL lists with a simple text description
                    if (
                        campaign_data["allow"]
                        and campaign_data["allow"].get("isEnabled", True)
                        and campaign_data["allow"]["channels"]
                    ):
                        # simply count the channels included in the ACL
                        campaign_data["allow"]["channels"] = (
                            f"{len(campaign_data['allow']['channels'])} channels"
                        )
                    # replace drop instance IDs, so they don't include user IDs
                    for drop_data in campaign_data["timeBasedDrops"]:
                        if "self" in drop_data and drop_data["self"]["dropInstanceID"]:
                            drop_data["self"]["dropInstanceID"] = "..."
                json.dump(dump_data, file, indent=4, sort_keys=True)
                file.write("\n\n")  # add 2x new line spacer
                json.dump(inventory["gameEventDrops"], file, indent=4, sort_keys=True, default=str)

        # use the merged data to create campaign objects
        campaigns: list[DropsCampaign] = [
            DropsCampaign(self, campaign_data, claimed_benefits)
            for campaign_data in inventory_data.values()
        ]
        campaigns.sort(key=lambda c: c.active, reverse=True)
        campaigns.sort(key=lambda c: c.upcoming and c.starts_at or c.ends_at)
        campaigns.sort(key=lambda c: c.eligible, reverse=True)

        self._drops.clear()
        self.gui.inv.clear()
        self.inventory.clear()
        self._campaigns.clear()
        self._mnt_triggers.clear()
        switch_triggers: set[datetime] = set()
        next_hour = datetime.now(timezone.utc) + timedelta(hours=1)
        # add the campaigns to the internal inventory
        for campaign in campaigns:
            self._drops.update({drop.id: drop for drop in campaign.drops})
            if campaign.can_earn_within(next_hour):
                switch_triggers.update(campaign.time_triggers)
            self.inventory.append(campaign)
            self._campaigns[campaign.id] = campaign
        # concurrently add the campaigns into the GUI
        # NOTE: this fetches pictures from the CDN, so might be slow without a cache
        status_update(
            _("gui", "status", "adding_campaigns").format(counter=f"(0/{len(campaigns)})")
        )
        add_campaign_tasks: list[asyncio.Task[None]] = [
            asyncio.create_task(self.gui.inv.add_campaign(campaign))
            for campaign in campaigns
        ]
        try:
            for i, coro in enumerate(asyncio.as_completed(add_campaign_tasks), start=1):
                await coro
                status_update(
                    _("gui", "status", "adding_campaigns").format(
                        counter=f"({i}/{len(campaigns)})"
                    )
                )
                # this is needed here explicitly, because cache reads from disk don't raise this
                if self.gui.close_requested:
                    raise ExitRequest()
        except Exception:
            # asyncio.as_completed doesn't cancel tasks on errors
            for task in add_campaign_tasks:
                task.cancel()
            raise
        self._mnt_triggers.extend(sorted(switch_triggers))
        # trim out all triggers that we're already past
        now = datetime.now(timezone.utc)
        while self._mnt_triggers and self._mnt_triggers[0] <= now:
            self._mnt_triggers.popleft()
        # NOTE: maintenance task is restarted at the end of each inventory fetch
        if self._mnt_task is not None and not self._mnt_task.done():
            self._mnt_task.cancel()
        self._mnt_task = asyncio.create_task(self._maintenance_task())
        try:
            self._reward_scan_inventory()  # Twitch's own minutes of the fresh inventory feed the reward link
        except Exception as exc:
            logger.warning("[НАГРАДА] Прогресс из инвентаря не прочитан: %s", exc, exc_info=True)

    def mark_drop_capped(self, drop: TimedDrop) -> None:
        now = time()
        # drops of ended campaigns are never asked again: drop their stale entries here
        self.capped_drops = {k: v for k, v in self.capped_drops.items() if now - v[0] < CAPPED_DROP_MEMORY}
        self.capped_drops[drop.id] = (now, drop.real_current_minutes)

    def is_drop_capped(self, drop: TimedDrop) -> bool:
        """True while a drop that hit the extra-minutes cap is still stuck: no new real minutes and under CAPPED_DROP_MEMORY."""
        entry = self.capped_drops.get(drop.id)
        if entry is None:
            return False
        capped_at, real_minutes = entry
        if drop.real_current_minutes != real_minutes or time() - capped_at >= CAPPED_DROP_MEMORY:
            del self.capped_drops[drop.id]
            return False
        return True

    def get_active_campaign(self, channel: Channel | None = None) -> DropsCampaign | None:
        if not self.wanted_games:
            return None
        watching_channel = self.watching_channel.get_with_default(channel)
        if watching_channel is None:
            # if we aren't watching anything, we can't earn any drops
            return None
        campaigns: list[DropsCampaign] = []
        for campaign in self.inventory:
            if campaign.can_earn(watching_channel):
                campaigns.append(campaign)
        # a campaign none of whose drops can finish before it ends is skipped, except the forced game
        forced = getattr(self, "forced_game", None)
        campaigns = [
            c for c in campaigns
            if c.has_reachable_drop() or (forced and smart_game_match(c.game.name, forced))
        ]
        if campaigns:
            campaigns.sort(key=lambda c: c.remaining_minutes)
            return campaigns[0]
        return None

    async def get_live_streams(
        self, game: Game, *, limit: int = 20, drops_enabled: bool = True
    ) -> list[Channel]:
        filters: list[str] = []
        if drops_enabled:
            filters.append("DROPS_ENABLED")
        slug = game.slug
        response = None
        try:
            response = await self.gql_request(
                GQL_QUERIES["GameDirectory"].with_variables({
                    "limit": limit,
                    "slug": slug,
                    "options": {
                        "includeRestricted": ["SUB_ONLY_LIVE"],
                        "systemFilters": filters,
                    },
                })
            )
        except GQLException as exc:
            logger.debug(f"GameDirectory failed for {slug}: {exc}")

        # If Twitch returned no game (e.g. slug mismatch like 'hunt-showdown-1896' vs 'hunt-showdown'),
        # resolve the canonical slug via DirectoryGameRedirect (SlugRedirect)
        if not response or not (response.get("data") or {}).get("game"):
            try:
                redirect_resp = await self.gql_request(
                    GQL_QUERIES["SlugRedirect"].with_variables({"name": game.name})
                )
                real_slug = ((redirect_resp.get("data") or {}).get("game") or {}).get("slug")
                if real_slug and real_slug != slug:
                    game.slug = real_slug
                    response = await self.gql_request(
                        GQL_QUERIES["GameDirectory"].with_variables({
                            "limit": limit,
                            "slug": real_slug,
                            "options": {
                                "includeRestricted": ["SUB_ONLY_LIVE"],
                                "systemFilters": filters,
                            },
                        })
                    )
            except Exception as exc:
                logger.debug(f"SlugRedirect fallback failed for {game.name}: {exc}")

        # If drops_enabled filter returned 0 streams, fallback without DROPS_ENABLED filter
        # so Hell Harvest can discover live streams and validate drops capability individually
        game_data = (response.get("data") or {}).get("game") if response else None
        streams_edges = (game_data.get("streams") or {}).get("edges", []) if game_data else []
        if not streams_edges and filters:
            try:
                fallback_slug = getattr(game, "slug", slug)
                fb_resp = await self.gql_request(
                    GQL_QUERIES["GameDirectory"].with_variables({
                        "limit": limit,
                        "slug": fallback_slug,
                        "options": {
                            "includeRestricted": ["SUB_ONLY_LIVE"],
                            "systemFilters": [],
                        },
                    })
                )
                fb_game = (fb_resp.get("data") or {}).get("game") if fb_resp else None
                if fb_game:
                    streams_edges = (fb_game.get("streams") or {}).get("edges", [])
            except Exception as exc:
                logger.debug(f"GameDirectory fallback without filters failed: {exc}")

        if streams_edges:
            return [
                Channel.from_directory(
                    self, stream_channel_data["node"], drops_enabled=drops_enabled
                )
                for stream_channel_data in streams_edges
                if stream_channel_data.get("node", {}).get("broadcaster") is not None
            ]
        return []

    async def bulk_check_online(self, channels: abc.Iterable[Channel]):
        """
        Utilize batch GQL requests to check ONLINE status for a lot of channels at once.
        Also handles the drops_enabled check (if enabled).
        """
        acl_streams_map: dict[int, JsonType] = {}
        stream_gql_ops: list[GQLOperation] = [channel.stream_gql for channel in channels]
        if not stream_gql_ops:
            # shortcut for nothing to process
            # NOTE: Have to do this here, becase "channels" can be any iterable
            return
        stream_gql_tasks: list[asyncio.Task[list[JsonType]]] = [
            asyncio.create_task(self.gql_request(stream_gql_chunk))
            for stream_gql_chunk in chunk(stream_gql_ops, 20)
        ]
        try:
            for coro in asyncio.as_completed(stream_gql_tasks):
                response_list: list[JsonType] = await coro
                for response_json in response_list:
                    channel_data: JsonType = response_json["data"]["user"]
                    if channel_data is not None:
                        acl_streams_map[int(channel_data["id"])] = channel_data
        except Exception:
            # asyncio.as_completed doesn't cancel tasks on errors
            for task in stream_gql_tasks:
                task.cancel()
            raise
        # for all channels with an active stream, check the available drops as well
        acl_available_drops_map: dict[int, list[JsonType]] = {}
        if self.settings.available_drops_check:
            available_gql_ops: list[GQLOperation] = [
                GQL_QUERIES["AvailableDrops"].with_variables({"channelID": str(channel_id)})
                for channel_id, channel_data in acl_streams_map.items()
                if channel_data["stream"] is not None  # only do this for ONLINE channels
            ]
            available_gql_tasks: list[asyncio.Task[list[JsonType]]] = [
                asyncio.create_task(self.gql_request(available_gql_chunk))
                for available_gql_chunk in chunk(available_gql_ops, 20)
            ]
            try:
                for coro in asyncio.as_completed(available_gql_tasks):
                    response_list = await coro
                    for response_json in response_list:
                        available_info: JsonType = response_json["data"]["channel"]
                        acl_available_drops_map[int(available_info["id"])] = (
                            available_info["viewerDropCampaigns"] or []
                        )
            except Exception:
                # asyncio.as_completed doesn't cancel tasks on errors
                for task in available_gql_tasks:
                    task.cancel()
                raise
        for channel in channels:
            channel_id = channel.id
            if channel_id not in acl_streams_map:
                channel.set_offline()
                continue
            channel_data = acl_streams_map[channel_id]
            if channel_data is None or channel_data.get("stream") is None:
                channel.set_offline()
                continue
            available_drops: list[JsonType] = acl_available_drops_map.get(channel_id, [])
            channel.external_update(channel_data, available_drops)



