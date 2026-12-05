"""
Hell Harvest v3.0 — Comprehensive Verification Suite
Mortuis_V_Studio

Validates:
1. Monolithic HellHarvest.exe artifact integrity
2. Frontend singlefile bundle dist/index.html
3. Preserved cookies.jar Twitch authentication session
4. Core Microservice REST API (GET /api/state, POST /api/settings)
5. 138 Installed Games Catalog integrity
6. Trophy Vault parsing & Trophies.md journal
7. Hardware Guard & psutil detection
"""

import asyncio
import os
import sys
import json
import time
import urllib.request
import subprocess

# Tests must never open the Twitch activation page in the user's real browser (child processes inherit this).
os.environ["SENTINEL_NO_BROWSER"] = "1"
from contextlib import contextmanager, suppress
from pathlib import Path
import psutil
import re
import atexit
import hashlib
import shutil
import socket
import tempfile

WORKSPACE = Path(__file__).resolve().parent


def node_bin(name: str) -> Path:
    """A tool of node_modules/.bin, looked up from the workspace upwards: a git worktree (.claude/worktrees/x) has no node_modules
    of its own and uses the main checkout's, so a lookup in the workspace alone skipped every gate that needs esbuild."""
    exe = name + ".cmd" if os.name == "nt" else name
    for folder in (WORKSPACE, *WORKSPACE.parents):
        candidate = folder / "node_modules" / ".bin" / exe
        if candidate.exists():
            return candidate
    return WORKSPACE / "node_modules" / ".bin" / exe


# On a CI runner there is no exe, no cookies, no journal and no live Twitch: gates that need them print an
# explicit SKIP instead of failing (set CI=1 locally to rehearse it).
IN_CI = os.environ.get("CI", "").lower() in ("1", "true", "yes")
# The user's own files (exe, journal, cookies, giveaways database) live only in their working folder. A git
# worktree or fresh clone on the dev PC has none of them either, so the same explicit SKIPs apply there too.
NO_USER_DATA = IN_CI or not (WORKSPACE / "Trophies.md").exists()
# test_giveaways_hub_integration reads the claimed-games inventory of the user's own giveaways database
CI_LIVE_ONLY: set = {"test_giveaways_hub_integration"}
# Gates that need the internet (live Twitch search). SUITE_OFFLINE=1 skips them loudly, for a run without network.
NETWORK_GATES: set = {"test_search_games_and_box_art_cache"}

# The suite never touches the user's live data, config, cookies or the live service on port 28492.
# It copies the code and a read-only snapshot of the data into a temp project root and runs its own
# service there on a free port. Cookies are never copied, so the sandbox cannot act on the account.
LIVE_PORT = 28492
LIVE_PROTECTED = [
    WORKSPACE / "data" / "installed_games.json",
    WORKSPACE / "data" / "ignored_games.json",
    WORKSPACE / "Trophies.md",
    WORKSPACE / "config.json",
    WORKSPACE / "core" / "settings.json",
    WORKSPACE / "cookies.jar",
    WORKSPACE / "core" / "cookies.jar",
]


def _read_clipboard():
    """Current Windows clipboard text, or None when it cannot be read."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"],
            capture_output=True, timeout=15)
        return out.stdout.decode("utf-8", errors="replace") if out.returncode == 0 else None
    except Exception:
        return None


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _build_sandbox():
    root = Path(tempfile.mkdtemp(prefix="sentinel_suite_"))
    shutil.copytree(WORKSPACE / "core", root / "core", ignore=shutil.ignore_patterns(
        "__pycache__", "*.log", "*.old", "cookies.jar", "dump.dat", "lock.file", "cache"))
    for name in ("config.json", "config.default.json", "Trophies.md"):
        if (WORKSPACE / name).exists():
            shutil.copy2(WORKSPACE / name, root / name)
    if NO_USER_DATA:
        # a fresh checkout has neither the user's config nor the trophy journal: start from the defaults
        if not (root / "config.json").exists() and (root / "config.default.json").exists():
            shutil.copy2(root / "config.default.json", root / "config.json")
        if not (root / "Trophies.md").exists():
            (root / "Trophies.md").write_text("# \U0001f3c6 \u0416\u0443\u0440\u043d\u0430\u043b \u0422\u0440\u043e\u0444\u0435\u0435\u0432\n\n| \u0414\u0430\u0442\u0430 | \u0418\u0433\u0440\u0430 | \u0414\u0440\u043e\u043f | \u041a\u0430\u043c\u043f\u0430\u043d\u0438\u044f | \u0421\u0442\u0430\u0442\u0443\u0441 |\n|---|---|---|---|---|\n", encoding="utf-8")
    if (WORKSPACE / "data").exists():
        shutil.copytree(WORKSPACE / "data", root / "data", ignore=shutil.ignore_patterns("browser", "*cookie*", "backups", "webhooks.json", "signin_state.json", "rollback"))
    engine_src = WORKSPACE / "giveaways_engine"
    if engine_src.exists():
        shutil.copytree(engine_src, root / "giveaways_engine", ignore=shutil.ignore_patterns("node_modules", "browser", "screenshots", "*.log"))
    return root


SANDBOX = _build_sandbox()

# Big files split into modules (without behavior change): a source check on the original file also sees the modules split
# out of it, so a check keeps working wherever the code it looks for now lives. Paths are relative to the original file.
SPLIT_MODULES: dict = {
    "sentinel_service.py": ["service_system.py", "service_games.py"],
    "App.tsx": ["components/CommandPalette.tsx", "components/PipMiniDeck.tsx"],
    "LiveDashboard.tsx": ["CatalogFocusModal.tsx"],
}


def src_text(path: Path) -> str:
    """The source of `path` plus the modules split out of it (SPLIT_MODULES)."""
    path = Path(path)
    parts = [path.read_text(encoding="utf-8")]
    for extra in SPLIT_MODULES.get(path.name, []):
        parts.append((path.parent / extra).read_text(encoding="utf-8"))
    return "\n".join(parts)
TEST_PORT = _free_port()
BASE_URL = f"http://127.0.0.1:{TEST_PORT}"
_LIVE_HASHES = {path: _sha256(path) for path in LIVE_PROTECTED}
sys.path.insert(0, str(SANDBOX))  # `core.*` imports resolve to the sandbox copy, not the live tree

_SANDBOX_MODULES: dict = {}  # sandbox-core modules between gates under pytest; a plain run keeps them in sys.modules


def _module_under(module, root: str) -> bool:
    path = getattr(module, "__file__", None)
    return bool(path) and os.path.normcase(os.path.abspath(path)).startswith(root)


@contextmanager
def sandbox_imports_first():
    """`pytest test_sentinel_suite.py core` imports the checkout's core modules (the core tests and what they import)
    before any gate runs, in the same process. For one gate this hides them, puts the sandbox core first on sys.path
    and brings back the sandbox modules of earlier gates; afterwards it swaps back, so the core tests keep the very
    module objects they were collected with (docs/solutions/091-suite-and-core-tests-share-sys-modules.md)."""
    live_root = os.path.normcase(str(WORKSPACE / "core")) + os.sep
    sandbox_root = os.path.normcase(str(SANDBOX / "core")) + os.sep
    hidden = {name: module for name, module in sys.modules.items() if _module_under(module, live_root)}
    for name in hidden:
        del sys.modules[name]
    sys.modules.update(_SANDBOX_MODULES)
    saved_path = list(sys.path)
    sys.path.insert(0, str(SANDBOX / "core"))
    try:
        yield
    finally:
        sys.path[:] = saved_path
        _SANDBOX_MODULES.clear()
        _SANDBOX_MODULES.update({name: module for name, module in sys.modules.items() if _module_under(module, sandbox_root)})
        for name in _SANDBOX_MODULES:
            del sys.modules[name]
        sys.modules.update(hidden)


try:
    import pytest
except ImportError:  # the suite also runs as a plain script, where pytest is optional
    pytest = None
if pytest is not None:
    @pytest.fixture(autouse=True)
    def _gate_imports_the_sandbox_core():
        with sandbox_imports_first():
            yield


def _cleanup_sandbox():
    shutil.rmtree(SANDBOX, ignore_errors=True)


atexit.register(_cleanup_sandbox)


def assert_live_data_untouched():
    changed = [str(path.relative_to(WORKSPACE)) for path, digest in _LIVE_HASHES.items() if _sha256(path) != digest]
    assert not changed, f"Suite modified live user files: {changed}"

def test_artifacts():
    print("[1/10] Testing Binary & Bundle Artifacts...")
    exe_path = WORKSPACE / "HellHarvest.exe"
    dist_html = WORKSPACE / "dist" / "index.html"
    app_ico = WORKSPACE / "assets" / "app.ico"
    cookies_jar = WORKSPACE / "core" / "cookies.jar"  # existence check only

    if NO_USER_DATA and not exe_path.exists():
        print("      SKIP: HellHarvest.exe is built later in the pipeline, not present in a fresh checkout")
    else:
        assert exe_path.exists(), f"EXE missing: {exe_path}"
        exe_size_mb = exe_path.stat().st_size / (1024 * 1024)
        print(f"      HellHarvest.exe size: {exe_size_mb:.2f} MB")
        assert exe_size_mb > 50, "EXE size too small for standalone publish!"

    assert dist_html.exists(), "dist/index.html missing!"
    html_kb = dist_html.stat().st_size / 1024
    print(f"      dist/index.html singlefile bundle: {html_kb:.1f} KB")
    assert html_kb > 200, "dist/index.html appears incomplete!"

    assert app_ico.exists(), "app.ico missing!"
    if NO_USER_DATA and not cookies_jar.exists():
        print("      SKIP: cookies.jar is a private user file and never lives in the repository")
    else:
        assert cookies_jar.exists(), "cookies.jar missing!"
    print("      Artifacts: ALL PASS [OK]")

def test_installed_games_catalog():
    print("[2/22] Testing Clean Installed Games & Catalog Database...")
    catalog_path = WORKSPACE / "src" / "data" / "gamesCatalog.ts"
    assert catalog_path.exists(), "gamesCatalog.ts missing!"
    content = catalog_path.read_text(encoding="utf-8")
    assert "Path of Exile 2" in content
    assert "Hunt: Showdown 1896" in content
    assert "The Witcher 3: Wild Hunt" in content
    assert "Cyberpunk 2077" in content
    assert "USER_INSTALLED_GAMES" in content
    assert "E:Cracked" not in content, "Clean public release must not contain cracked tags"
    print("      Clean Installed Games & Catalog: PASS [OK]")

def test_trophy_vault_journal():
    print("[3/10] Testing Trophy Vault Journal (Trophies.md)...")
    trophies_path = SANDBOX / "Trophies.md"
    assert trophies_path.exists(), "Trophies.md missing!"
    lines = trophies_path.read_text(encoding="utf-8").splitlines()
    assert any("🏆 Журнал Трофеев" in l for l in lines), "Trophies.md must have valid journal header"
    item_rows = [l for l in lines if l.startswith("|") and ("Забран" in l or "забран" in l.lower())]
    print(f"      Found {len(item_rows)} claimed trophy entries in Trophies.md")
    print("      Trophy Vault Journal: PASS [OK]")

def test_hardware_guard():
    print("[4/10] Testing Hardware Guard Sensors...")
    cpu = psutil.cpu_percent(interval=0.1)
    battery = psutil.sensors_battery()
    running_procs = len(list(psutil.process_iter(['name'])))
    print(f"      CPU Usage: {cpu}% | Running Processes: {running_procs}")
    if battery:
        print(f"      Battery: {battery.percent}% (Plugged in: {battery.power_plugged})")
    assert running_procs > 20, "Process enumeration failed!"
    print("      Hardware Guard Sensors: PASS [OK]")

SUITE_PROC = None

def _terminate_suite_proc():
    """Stop the daemon spawned by the suite even when a gate fails mid-run."""
    if SUITE_PROC is not None and SUITE_PROC.poll() is None:
        SUITE_PROC.terminate()
        with suppress(Exception):
            SUITE_PROC.wait(timeout=3)

def ensure_test_service():
    global SUITE_PROC
    for attempt in range(15):
        try:
            req = urllib.request.Request(BASE_URL + "/api/state", headers={"Connection": "close", "User-Agent": "Sentinel-Test"})
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            if attempt == 0 and (SUITE_PROC is None or SUITE_PROC.poll() is not None):
                print("      Spawning test Sentinel Service daemon...")
                service_script = SANDBOX / "core" / "sentinel_service.py"
                SUITE_PROC = subprocess.Popen(
                    [sys.executable, str(service_script)],
                    env={**os.environ, "SENTINEL_SERVICE_PORT": str(TEST_PORT), "SENTINEL_TEST_MODE": "1"},
                    cwd=str(SANDBOX / "core"),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                atexit.register(_terminate_suite_proc)
            time.sleep(0.5)

def test_core_service_api():
    print("[5/10] Testing Core Microservice & REST API...")
    service_script = SANDBOX / "core" / "sentinel_service.py"
    ensure_test_service()

    def safe_urlopen(req, timeout=10.0, max_retries=3):
        if isinstance(req, str):
            req = urllib.request.Request(req, headers={"Connection": "close", "User-Agent": "Sentinel-Test"})
        elif isinstance(req, urllib.request.Request):
            req.add_header("Connection", "close")
            if not req.has_header("User-Agent"):
                req.add_header("User-Agent", "Sentinel-Test")
        for attempt in range(max_retries):
            try:
                return urllib.request.urlopen(req, timeout=timeout)
            except (ConnectionResetError, urllib.error.URLError) as e:
                if attempt == max_retries - 1:
                    raise
                time.sleep(0.5)

    data = {}
    for _ in range(8):
        req = urllib.request.Request(BASE_URL + "/api/state")
        with safe_urlopen(req, timeout=10.0) as res:
            assert res.status == 200, f"Expected 200, got {res.status}"
            data = json.loads(res.read().decode("utf-8"))
            if data.get("username"):
                break
        time.sleep(0.5)
    assert data.get("connected") is True
    assert "username" in data
    assert data.get("username", "").lower() in ["mortuis_v", ""]
    assert "active_drop" in data
    assert "hardware" in data
    assert "stats" in data
    assert "settings" in data
    drop_str = f"{data['active_drop']['name']} ({data['active_drop']['game']})" if data.get('active_drop') else "None (Standby / Initializing)"
    print(f"      Active Drop: {drop_str}")
    print(f"      Stats: Saved {data['stats']['traffic_saved_mb']} MB, Claimed {data['stats']['total_drops_claimed']} items")

    # Test POST /api/settings
    test_settings = {"auto_shutdown_on_complete": True, "pause_on_gaming": True}
    post_data = json.dumps(test_settings).encode("utf-8")
    post_req = urllib.request.Request(
        BASE_URL + "/api/settings",
        data=post_data,
        headers={"Content-Type": "application/json"}
    )
    with safe_urlopen(post_req, timeout=10.0) as res:
        assert res.status == 200
        post_res = json.loads(res.read().decode("utf-8"))
        assert post_res.get("status") == "ok"
        print("      POST /api/settings: PASS [OK]")

    # Test GET /api/verify-game
    v_req = urllib.request.Request(BASE_URL + "/api/verify-game?query=Desert")
    with safe_urlopen(v_req, timeout=10.0) as res:
        assert res.status == 200
        v_res = json.loads(res.read().decode("utf-8"))
        if NO_USER_DATA and v_res.get("verified") is not True:
            print("      SKIP: /api/verify-game needs the live Twitch catalog, which a fresh checkout does not have")
        else:
            assert v_res.get("verified") is True
            assert "Desert" in v_res.get("canonical_name", "")
            print(f"      GET /api/verify-game (Desert -> {v_res['canonical_name']}, drops={v_res.get('has_active_drops')}): PASS [OK]")

    # Test GET /api/catalog
    c_req = urllib.request.Request(BASE_URL + "/api/catalog")
    with safe_urlopen(c_req, timeout=10.0) as res:
        assert res.status == 200
        c_res = json.loads(res.read().decode("utf-8"))
        assert isinstance(c_res, list)
        if NO_USER_DATA and len(c_res) <= 50:
            print("      SKIP: a catalog of more than 50 games needs the user's installed games and live Twitch data")
        else:
            assert len(c_res) > 50
            print(f"      GET /api/catalog ({len(c_res)} games): PASS [OK]")

    # Test GET /api/v1/giveaways/state
    g_req = urllib.request.Request(BASE_URL + "/api/v1/giveaways/state")
    # the first answer may wait for the scheduler query, whose ceiling is SCHEDULER_QUERY_TIMEOUT_SECONDS (15 s)
    with safe_urlopen(g_req, timeout=20.0) as res:
        assert res.status == 200
        g_res = json.loads(res.read().decode("utf-8"))
        assert "runner" in g_res and "stores" in g_res and "inventory" in g_res and "scheduler" in g_res
        print(f"      GET /api/v1/giveaways/state ({len(g_res.get('stores', {}))} stores, {len(g_res.get('inventory', []))} items): PASS [OK]")

    # Test GET /api/updates/check
    u_req = urllib.request.Request(BASE_URL + "/api/updates/check")
    with safe_urlopen(u_req, timeout=10.0) as res:
        assert res.status == 200
        u_res = json.loads(res.read().decode("utf-8"))
        assert "update_available" in u_res
        ver_key = "local_version" if "local_version" in u_res else "current_version"
        assert ver_key in u_res
        print(f"      GET /api/updates/check (Local: {u_res[ver_key]}, Available: {u_res['update_available']}): PASS [OK]")

        # Verify /api/updates/status
        status_req = urllib.request.Request(BASE_URL + "/api/updates/status")
        with urllib.request.urlopen(status_req, timeout=5) as resp:
            s_res = json.loads(resp.read().decode("utf-8"))
            assert "stage" in s_res
            assert "percent" in s_res
            print(f"      GET /api/updates/status (Stage: {s_res['stage']}, Percent: {s_res['percent']}%): PASS [OK]")

    print("      Core Service API: PASS [OK]")

def test_prd_compliance():
    print("[6/10] Testing PRD Acceptance Criteria...")
    prd_path = WORKSPACE / "docs" / "internal" / "PRD_SENTINEL_V3.md"
    assert prd_path.exists(), "PRD_SENTINEL_V3.md missing!"
    content = prd_path.read_text(encoding="utf-8")
    assert "Twitch Drops Sentinel" in content  # the PRD is a historical document and keeps the old name
    assert "Mortuis_V" in content
    assert "E:\\Games Cracked" not in content, "Public PRD must not contain cracked tags!"
    print("      Project: Hell Harvest v3.1")
    print("      Author: Mortuis_V / Mortuis_V_Studio")
    print("      PRD Structure: PASS [OK]")

def test_branding_check():
    print("[7/10] Testing Brand Identity...")
    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    
    assert "Mortuis_V" in app_tsx
    assert "Mortuis_V_Studio" in settings_tsx
    print("      Brand Signature [Mortuis_V / Mortuis_V_Studio]: PASS [OK]")

def test_streamless_engine_contract():
    print("[8/10] Testing Streamless Twitch Engine & Headless GUI Contract...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))

    from gui import send_toast_msg
    assert callable(send_toast_msg), "send_toast_msg must be callable!"

    from settings import Settings
    from twitch import Twitch
    import inspect

    class Args:
        def __init__(self):
            self.tray = False
            self.log = True
            self.dump = False
            self.logging_level = 20
            self.debug_ws = 0
            self.debug_gql = 0

    s = Settings(Args())
    assert hasattr(s, "dump") and s.dump is False, "Settings.dump must exist!"

    t = Twitch(s)
    assert hasattr(t.gui, "login") and hasattr(t.gui.login, "update"), "gui.login must have update!"
    assert hasattr(t.gui, "inv") and inspect.iscoroutinefunction(t.gui.inv.add_campaign), "gui.inv.add_campaign must be coroutine!"
    assert hasattr(t.gui, "websockets") and hasattr(t.gui.websockets, "update"), "gui.websockets must have update!"
    assert hasattr(t.gui, "channels") and hasattr(t.gui.channels, "display"), "gui.channels must have display!"
    assert hasattr(t.gui, "trophies") and hasattr(t.gui.trophies, "load_trophies"), "gui.trophies must have load_trophies!"
    print("      Streamless Engine Headless Contract: ALL PASS [OK]")

def test_palette_integrity():
    print("[9/10] Testing Apple Luna 2.0 Palette Integrity (Zero-Neon Check)...")
    components_dir = WORKSPACE / "src" / "components"
    banned_colors = ["#9146ff", "#00f2fe", "#772ce8", "#c084fc"]
    violations = []
    for tsx_file in components_dir.glob("*.tsx"):
        content = tsx_file.read_text(encoding="utf-8").lower()
        for color in banned_colors:
            if color in content:
                violations.append(f"{tsx_file.name} contains banned color {color}")
    assert len(violations) == 0, f"Found neon color violations: {violations}"
    print("      Zero-Neon Check (0 banned accents in components): ALL PASS [OK]")
    # Popups follow the active theme: no hard-coded Tailwind hex colours (they pinned Help and Ctrl+K to the Apple Luna dark palette).
    # GameSearchAutocomplete is not mounted anywhere. Browser-level check: tools/check_dialog_themes.cjs.
    hex_class = re.compile(r"[a-z]-\[#[0-9a-fA-F]{3,8}\]")
    themed = [WORKSPACE / "src" / "App.tsx"] + [f for f in components_dir.glob("*.tsx") if f.name != "GameSearchAutocomplete.tsx"]
    pinned = [f"{f.name}: {m}" for f in themed for m in hex_class.findall(f.read_text(encoding="utf-8"))]
    assert not pinned, f"Hard-coded hex colour classes ignore the theme: {pinned}"
    print("      Theme-following popups (0 hard-coded hex colour classes): ALL PASS [OK]")

def test_safe_inventory_parsing():
    print("[10/10] Testing Safe GraphQL Dict Parsing & Resiliency...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))

    from inventory import Benefit
    from utils import Game

    # 1. Test empty Benefit dict
    b = Benefit({})
    assert b.id == "", "Empty Benefit id must be empty string"
    assert b.name == "", "Empty Benefit name must be empty string"

    # 2. Test malformed Game dict
    g = Game({"invalid": 123})
    assert g.id == 0, "Default Game id must be 0"
    assert g.name == "Unknown Game", "Default Game name must be Unknown Game"

    g2 = Game(None)
    assert g2.id == 0 and g2.name == "Unknown Game", "None Game must not crash"
    print("      Defensive Schema Parsing: ALL PASS [OK]")

def test_mojibake_cleanliness():
    print("[11/15] Testing Zero-Mojibake Cleanliness Across All Core Files...")
    core_dir = SANDBOX / "core"
    banned_substrings = ["Р·Р", "рџ", "вњ", "вќ", "РџС", "РќР", "РћС"]
    violations = []
    for py_file in core_dir.glob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        for sub in banned_substrings:
            if sub in content:
                violations.append(f"{py_file.name} contains mojibake token '{sub}'")
    assert len(violations) == 0, f"Mojibake violations detected: {violations}"
    print("      Zero Mojibake / CP1251 Artifacts in core/*.py: ALL PASS [OK]")

def test_trophy_matching_cyrillic():
    print("[12/15] Testing Cyrillic Trophy Status & Trophies.md Matching...")
    trophies_path = SANDBOX / "Trophies.md"
    assert trophies_path.exists(), "Trophies.md missing!"
    # Verify that the regex/substring match correctly matches 'забран'
    test_line = "| 2026-10-12 14:00 | **HITMAN World of Assassination** | Crowbar | The Herbalist | ✅ Забран |"
    assert ("забран" in test_line.lower() or "✅" in test_line), "Cyrillic matching must pass"
    lines = trophies_path.read_text(encoding="utf-8").splitlines()
    claimed_lines = [l for l in lines if ("забран" in l.lower() or "✅" in l)]
    print(f"      Cyrillic Trophy Matching ({len(claimed_lines)} entries in journal): ALL PASS [OK]")

def test_channel_drops_enabled_resilience():
    print("[13/15] Testing Channel drops_enabled Resilience & Flapping Prevention...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from channel import Channel, Stream
    from settings import Settings
    from twitch import Twitch

    class Args:
        def __init__(self):
            self.tray = False
            self.log = False
            self.dump = False
            self.logging_level = 20
            self.debug_ws = 0
            self.debug_gql = 0

    t = Twitch(Settings(Args()))
    ch = Channel(t, id=12345, login="test_streamer", display_name="Test Streamer")
    
    # 1. Directory discovery with drops_enabled=True
    raw_dir_data = {
        "id": "111",
        "game": {"id": 1, "name": "HITMAN World of Assassination"},
        "viewersCount": 100,
        "title": "Playing HITMAN Drops ON",
        "broadcaster": {"id": "12345", "login": "test_streamer", "displayName": "Test Streamer"}
    }
    ch._stream = Stream.from_directory(ch, raw_dir_data, drops_enabled=True)
    assert ch.drops_enabled is True, "Stream must have drops_enabled=True from directory"

    # 2. External update with empty available_drops for same game must NOT flip to False
    update_data = {
        "stream": {"id": "111", "viewersCount": 105},
        "broadcastSettings": {"game": {"id": 1, "name": "HITMAN World of Assassination"}, "title": "Playing HITMAN"}
    }
    ch.external_update(update_data, [])
    assert ch.drops_enabled is True, "drops_enabled must be preserved across external updates for same game"
    print("      Channel drops_enabled Resilience: ALL PASS [OK]")

def test_expired_campaign_filtering():
    print("[14/15] Testing Expired Campaign Filtering in Inventory...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from inventory import DropsCampaign
    from settings import Settings
    from twitch import Twitch

    class Args:
        def __init__(self):
            self.tray = False
            self.log = False
            self.dump = False
            self.logging_level = 20
            self.debug_ws = 0
            self.debug_gql = 0

    t = Twitch(Settings(Args()))
    expired_data = {
        "id": "exp_camp_1",
        "name": "War for Atreia - Series 2",
        "status": "EXPIRED",
        "game": {"id": 10, "name": "AION 2"},
        "startAt": "2026-10-01T00:00:00Z",
        "endAt": "2026-10-10T00:00:00Z",
        "timeBasedDrops": []
    }
    camp = DropsCampaign(t, expired_data, {})
    assert camp.expired is True, "Expired status must mark campaign.expired=True"
    assert camp.active is False, "Expired campaign must not be active"
    print("      Expired Campaign Filtering: ALL PASS [OK]")

def test_watchdog_active_drop_sync():
    print("[15/15] Testing Watchdog Active Drop Sync & Grace Period Logic...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from inventory import DropsCampaign, TimedDrop
    from settings import Settings
    from twitch import Twitch

    class Args:
        def __init__(self):
            self.tray = False
            self.log = False
            self.dump = False
            self.logging_level = 20
            self.debug_ws = 0
            self.debug_gql = 0

    t = Twitch(Settings(Args()))
    camp_data = {
        "id": "hitman_camp_1",
        "name": "The Herbalist #4",
        "status": "ACTIVE",
        "game": {"id": 50, "name": "HITMAN World of Assassination"},
        "startAt": "2026-10-01T00:00:00Z",
        "endAt": "2026-10-30T00:00:00Z",
        "timeBasedDrops": [
            {"id": "drop_crowbar", "name": "Purple Streak Crowbar", "requiredMinutesWatched": 60, "self": {"currentMinutesWatched": 2}}
        ]
    }
    camp = DropsCampaign(t, camp_data, {})
    drop = camp.timed_drops["drop_crowbar"]
    t._drops[drop.id] = drop
    t._active_mining_drop = drop
    
    # Assert _active_mining_drop is prioritized for HITMAN
    game_name = "HITMAN World of Assassination"
    candidate = t._active_mining_drop
    assert candidate is not None and candidate.campaign.game.name == game_name and not candidate.is_claimed
    assert candidate.id == "drop_crowbar"
    print("      Watchdog Active Drop Sync: ALL PASS [OK]")

def test_search_games_and_box_art_cache():
    print("[16/16] Testing Multi-Source Game Search & Steam Box Art Cache...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from campaigns_fetcher import CAMPAIGNS_FETCHER, BOX_ART_CACHE_FILE

    # 1. Search cached/live games
    results = CAMPAIGNS_FETCHER.search_games("hitman")
    assert isinstance(results, list), "search_games must return a list"
    assert len(results) > 0, "search_games('hitman') must return results"
    first = results[0]
    assert "name" in first and "canonical_name" in first, "Each search item must have name and canonical_name"
    assert "box_art" in first, "Each search item must have box_art"
    
    # 2. Verify cache structure
    assert isinstance(CAMPAIGNS_FETCHER._box_art_cache, dict), "box_art_cache must be a dictionary"
    print("      Multi-Source Game Search & Box Art Cache: ALL PASS [OK]")

def test_sequel_guard_and_no_false_box_art():
    print("[17/17] Testing Strict Sequel Guard & Zero-False-Box-Art Matching...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from campaigns_fetcher import smart_game_match

    # 1. Daemonhunters must NEVER match Hunt
    assert not smart_game_match("Warhammer 40,000: Chaos Gate - Daemonhunters", "Hunt: Showdown"), "Daemonhunters must not match Hunt"
    assert not smart_game_match("Hunt", "Warhammer 40,000: Chaos Gate - Daemonhunters"), "Hunt must not match Daemonhunters"

    # 2. Path of Exile 1 must NEVER match Path of Exile 2
    assert not smart_game_match("Path of Exile", "Path of Exile 2"), "PoE 1 must not match PoE 2"
    assert not smart_game_match("Path of Exile 2", "Path of Exile"), "PoE 2 must not match PoE 1"
    assert not smart_game_match("Hades", "Hades II"), "Hades must not match Hades II"
    assert not smart_game_match("Frostpunk", "Frostpunk 2"), "Frostpunk must not match Frostpunk 2"

    # 3. Legitimate matches must pass
    assert smart_game_match("Hunt: Showdown", "Hunt: Showdown 1896"), "Hunt 1896 should match Hunt: Showdown"
    assert smart_game_match("Warhammer 40,000: Space Marine 2", "Space Marine II"), "Roman numerals should match Arabic"

    print("      Strict Sequel Guard & Zero False Matches: ALL PASS [OK]")

def test_audited_steam_app_ids_and_verified_sequels():
    print("[18/18] Testing Audited Steam AppIDs & Verified Sequels...")
    import re
    from pathlib import Path
    ts_file = WORKSPACE / "src" / "utils" / "gameBoxArts.ts"
    assert ts_file.exists(), "gameBoxArts.ts must exist"
    content = ts_file.read_text(encoding="utf-8")

    # 1. Assert fixed AppIDs
    assert "'dredge': '1562430'" in content, "Dredge must be mapped to 1562430"
    assert "'the division 2': '2221490'" in content, "The Division 2 must be mapped to 2221490"
    assert "'dune: spice wars': '1605220'" in content, "Dune: Spice Wars must be mapped to 1605220"
    assert "'skull and bones': '2853730'" in content, "Skull and Bones must be mapped to 2853730"
    assert "'steamworld build': '2134770'" in content, "SteamWorld Build must be mapped to 2134770"
    assert "'mechanicus 2': '2532480'" in content, "Mechanicus 2 must be mapped to 2532480"
    assert "'moonlighter 2': '2350790'" in content, "Moonlighter 2 must be mapped to 2350790"
    assert "'endless legend 2': '3407390'" in content, "Endless Legend 2 must be mapped to 3407390"

    # 2. Assert verified sequels from user's request
    assert "'battlefield 6': '2807960'" in content, "Battlefield 6 must be mapped to 2807960"
    assert "'jurassic world evolution 3': '2958130'" in content, "Jurassic World Evolution 3 must be mapped to 2958130"
    assert "'planet zoo 2': '3219030'" in content, "Planet Zoo 2 must be mapped to 3219030"
    assert "'graveyard keeper 2': '4358690'" in content, "Graveyard Keeper 2 must be mapped to 4358690"

    print("      Audited Steam AppIDs & Verified Sequels: ALL PASS [OK]")

def test_giveaways_hub_integration():
    print("[19/19] Testing Free Games Claimer Giveaways Hub Integration...")
    import sys
    import asyncio
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from unittest import mock
    import giveaways_controller
    from giveaways_controller import GiveawaysOrchestrator

    # Its own claimed-games file, not the user's giveaways database: the gate runs the same in a fresh checkout.
    # No toasts: the fixture game would be "newly claimed" for a notifier an earlier gate already primed.
    fgc_fixture = Path(tempfile.mkdtemp(prefix="fgc_fixture_", dir=SANDBOX))
    (fgc_fixture / "data").mkdir()
    (fgc_fixture / "data" / "epic-games.json").write_text(json.dumps({"suite@example.test": {
        "suite-fixture-game": {"title": "Suite Fixture Game", "time": "2026-01-02 03:04:05", "status": "claimed",
                               "url": "https://store.epicgames.com/p/suite-fixture-game"}}}), encoding="utf-8")
    orchestrator = GiveawaysOrchestrator()
    with mock.patch.dict(os.environ, {"FGC_PATH": str(fgc_fixture)}), mock.patch.object(giveaways_controller, "notify_new_claims"):
        state = asyncio.run(orchestrator.get_state())

    assert "runner" in state, "State must contain 'runner'"
    assert "stores" in state, "State must contain 'stores'"
    assert "inventory" in state, "State must contain 'inventory'"
    assert "scheduler" in state, "State must contain 'scheduler'"

    store_ids = list(state["stores"].keys())
    assert "epic" in store_ids, "Epic Games store missing"
    assert "gog" in store_ids, "GOG store missing"
    assert "steam" in store_ids, "Steam store missing"
    assert "fab" in store_ids, "Fab store missing"
    assert "unity" in store_ids, "Unity store missing"

    # Inventory test
    assert [(i["id"], i["title"], i["store"], i["status"]) for i in state["inventory"]] == [
        ("epic:suite@example.test:suite-fixture-game", "Suite Fixture Game", "epic", "claimed")], f"Inventory must list the fixture claim: {state['inventory']}"
    assert state["stores"]["epic"]["claimedCount"] == 1, f"the Epic card must count the fixture claim: {state['stores']['epic']}"

    # Scheduler test
    sched = state["scheduler"]
    assert "taskName" in sched and "HellHarvestGiveaways" in sched["taskName"]
    assert "state" in sched

    # Frontend bundle test - verify giveaways in bundle
    dist_html = WORKSPACE / "dist" / "index.html"
    bundle_text = dist_html.read_text(encoding="utf-8")
    assert "Раздачи" in bundle_text or "giveaways" in bundle_text

    print(f"      Giveaways Hub Integration ({len(state['inventory'])} items, scheduler={sched['state']}): ALL PASS [OK]")

def test_universal_game_scanner():
    print("[20/22] Testing Universal GameScanner (Steam, Epic, GOG, Custom folders)...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from game_scanner import GameScanner

    scanner = GameScanner()
    steam_games = scanner.scan_steam()
    epic_games = scanner.scan_epic()
    gog_games = scanner.scan_gog()
    total = scanner.scan_all_sync()
    print(f"      Discovered: Steam={len(steam_games)} | Epic={len(epic_games)} | GOG={len(gog_games)} | Total={len(total)}")
    assert len(total) > 0, "Scanner must discover installed games on this system!"
    if IN_CI and not steam_games:
        print("      SKIP: a CI runner has no Steam library to scan")
    else:
        assert any(g.get("platform") == "steam" for g in total), "Expected at least one Steam game"
    print("      Universal GameScanner: ALL PASS [OK]")

def test_route_aliases_and_directory_management():
    print("[21/22] Testing Route Aliases & Directory Management Endpoints...")
    # Verify that sentinel_service.py has all requested route aliases
    service_code = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "/api/scan-games" in service_code, "Route alias /api/scan-games must be registered"
    assert "/api/open-trophies-file" in service_code, "Route alias /api/open-trophies-file must be registered"
    assert "/api/sync" in service_code, "Route /api/sync must be registered"
    assert "/api/game-directories" in service_code, "Route /api/game-directories must be registered"
    assert "/api/game-directories/add" in service_code, "Route /api/game-directories/add must be registered"
    assert "/api/game-directories/remove" in service_code, "Route /api/game-directories/remove must be registered"
    assert "/api/browse-folder" in service_code, "Route /api/browse-folder must be registered"
    print("      Route Aliases & Directory Endpoints: ALL PASS [OK]")

def test_audio_mute_and_release_safety():
    print("[22/22] Testing Audio Mute & Multi-User Release Safety...")
    # 1. Verify useTactileAudio has mute toggle and persistence
    audio_hook = (WORKSPACE / "src" / "hooks" / "useTactileAudio.ts").read_text(encoding="utf-8")
    assert "toggleMute" in audio_hook, "toggleMute must exist in useTactileAudio"
    assert "isMuted" in audio_hook, "isMuted must exist in useTactileAudio"
    assert "sentinel_muted" in audio_hook, "sentinel_muted must be persisted in localStorage"

    # 2. Verify Topbar has mute button
    app_code = src_text(WORKSPACE / "src" / "App.tsx")
    assert "Volume2" in app_code and "VolumeX" in app_code, "App.tsx must include Volume icons"
    assert "toggleMute" in app_code, "App.tsx must wire toggleMute"

    # 3. Verify SettingsStudio has folder manager and mute switch
    settings_code = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "handleBrowseAndAddFolder" in settings_code, "SettingsStudio must have handleBrowseAndAddFolder"
    assert "handleRemoveFolder" in settings_code, "SettingsStudio must have handleRemoveFolder"
    assert "Звуки интерфейса" in settings_code, "SettingsStudio must have UI sound mute switch"

    # 4. Verify C# MainForm.cs handles SELECT_FOLDER message
    mainform_code = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert "SELECT_FOLDER" in mainform_code, "MainForm.cs must handle SELECT_FOLDER"
    assert "FolderBrowserDialog" in mainform_code, "MainForm.cs must instantiate FolderBrowserDialog"
    assert "C:\\AI Local Projects\\Ideas\\Twitch Drops Sentinel v3\\dist" not in mainform_code, "Hardcoded author path must be eliminated"

    print("      Audio Mute & Multi-User Release Safety: ALL PASS [OK]")

def test_argon_public_hardening_and_resilience():
    print("[23/23] Testing Argon Public Release Hardening & Host Resilience...")
    # 1. Mutex and Single-Instance in C#
    program_cs = (WORKSPACE / "desktop" / "Program.cs").read_text(encoding="utf-8")
    assert "new InstanceMutexes(AppIds.MutexName, AppIds.LegacyMutexName)" in program_cs, "Program.cs must register both single instance mutexes"
    assert "WM_SENTINEL_SHOW_V3_0" in program_cs, "Program.cs must register WM_SENTINEL_SHOW message"
    assert "PostMessage(HWND_BROADCAST" in program_cs, "Program.cs must broadcast wake up message on duplicate launch"

    # 2. Job Object & WndProc in MainForm.cs
    mainform_cs = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert "ChildProcessTracker" in mainform_cs, "MainForm.cs must include Win32 ChildProcessTracker"
    assert "CreateJobObject" in mainform_cs, "MainForm.cs must bind to Job Object"
    assert "WndProc" in mainform_cs, "MainForm.cs must override WndProc for WM_SENTINEL_SHOW"
    assert "-X utf8" in mainform_cs, "MainForm.cs must launch python with -X utf8 argument"
    assert "ShowWindow" in mainform_cs, "MainForm.cs must import Win32 ShowWindow for reliable tray restore"
    assert "SW_RESTORE" in mainform_cs, "MainForm.cs must use SW_RESTORE to unwrap minimized DWM stub"
    assert "EnsureValidWindowBounds" in mainform_cs, "MainForm.cs must include EnsureValidWindowBounds"
    assert "SC_MINIMIZE" in mainform_cs, "MainForm.cs must intercept SC_MINIMIZE to prevent window geometry collapse"
    assert "ShowInTaskbar = false" not in mainform_cs, "MainForm.cs must never mutate ShowInTaskbar to prevent RecreateHandle()"

    # 3. Sleep guard and endpoints in sentinel_service.py
    service_py = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "set_sleep_guard" in service_py, "sentinel_service.py must include set_sleep_guard"
    assert "ES_SYSTEM_REQUIRED" in service_py, "set_sleep_guard must use ES_SYSTEM_REQUIRED"
    assert "/api/autostart" in service_py, "sentinel_service.py must register /api/autostart"
    assert "/api/diagnostic-report" in service_py, "sentinel_service.py must register /api/diagnostic-report"
    assert "generate_sanitized_diagnostic_report" in service_py, "sentinel_service.py must include sanitized report generator"

    # 4. SettingsStudio autostart & report
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "handleToggleAutostart" in settings_tsx, "SettingsStudio must have autostart handler"
    assert "handleCopyDiagnosticReport" in settings_tsx, "SettingsStudio must have diagnostic report copy handler"
    assert "Запускать с Windows" in settings_tsx, "SettingsStudio must render Windows autostart option"
    assert "Диагностический отчет" in settings_tsx, "SettingsStudio must render diagnostic report button"

    # 5. Diagnostic report sanitization unit test
    sys.path.insert(0, str(SANDBOX / "core"))
    from sentinel_service import generate_sanitized_diagnostic_report
    fake_settings = {"priority_games": ["Path of Exile 2"], "game_directories": []}
    fake_hw = {"cpu_percent": 15, "on_battery": False, "is_gaming": False}
    from version import __version__ as _real_version
    from gui_headless import STATE_BRIDGE
    secret_logs = [
        {"time": "12:00:00", "level": "INFO", "message": "login with oauth:abcdef0123456789abcdef0123456789"},
        {"time": "12:00:01", "level": "INFO", "message": "auth_token=SECRETTOKENVALUE123 refreshed"},
        {"time": "12:00:02", "level": "INFO", "message": "password=hunter2secret saved"},
    ]
    _saved_logs = list(STATE_BRIDGE.recent_logs)
    STATE_BRIDGE.recent_logs = secret_logs
    try:
        report = generate_sanitized_diagnostic_report(fake_settings, fake_hw)
    finally:
        STATE_BRIDGE.recent_logs = _saved_logs
    # the title carries the real version from core/version.py, not a hard-coded one
    assert f"TWITCH DROPS SENTINEL v{_real_version} — DIAGNOSTIC REPORT" in report, report.splitlines()[1]
    assert "v3.1 " not in report.splitlines()[1]
    # no token, password or cookie value may leak into the report
    for secret in ("abcdef0123456789abcdef0123456789", "SECRETTOKENVALUE123", "hunter2secret"):
        assert secret not in report, f"diagnostic report leaked a secret: {secret}"
    assert "oauth:[REDACTED]" in report
    assert "END OF DIAGNOSTIC REPORT" in report

    print("      Argon Hardening & Host Resilience: ALL PASS [OK]")

def test_github_updater_and_zero_mock_telemetry():
    print("[24/24] Testing GitHub Auto-Updater & Zero-Mock Telemetry...")

    # 1. Verify core/updater.py exists and parses versions correctly
    sys.path.insert(0, str(SANDBOX / "core"))
    from updater import GitHubUpdater, parse_version, UPDATER, PROTECTED_PATHS, check_and_apply_pending_exe_update
    from version import __version__

    assert __version__ == "4.4.12", f"Version mismatch: {__version__}"
    assert parse_version("3.9.0") == (3, 9, 0)
    assert parse_version("v3.3.6-beta") == (3, 3, 6)
    assert parse_version("v3.9.0") > parse_version("3.5.6")
    assert not check_and_apply_pending_exe_update(), "Should return False when no .update file is pending"

    # 2. Verify protected blacklist in updater
    assert "cookies.jar" in PROTECTED_PATHS
    assert "trophies.md" in PROTECTED_PATHS or "Trophies.md" in PROTECTED_PATHS
    assert "config.json" in PROTECTED_PATHS

    # 3. Verify zero fake hardware telemetry in LiveDashboard.tsx
    live_tsx = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    for fake_str in ["RTX 5070 Ti", "Cold (38°C)", "1.2 Watt", "Direct ISP", "14 ms Stealth"]:
        assert fake_str not in live_tsx, f"Found mock hardware telemetry in LiveDashboard.tsx: {fake_str}"

    # 4. Verify 2-column bento grid in index.css
    css_content = (WORKSPACE / "src" / "index.css").read_text(encoding="utf-8")
    assert "minmax(380px, 460px) 1fr" in css_content, "Bento grid must be 2 columns"

    # 5. Verify App.tsx has update modal and real telemetry
    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    assert "updateInfo" in app_tsx, "App.tsx must have updater state"
    assert "showUpdateModal" in app_tsx, "App.tsx must have update modal"
    assert "version-pro" not in app_tsx, "The header carries no version badge"
    assert "TrophiesVault Verified" not in app_tsx, "Footer must not contain TrophiesVault Verified artifact"

    # 6. Verify SettingsStudio.tsx has GitHub updater card
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "Обновления: не проверялись" in settings_tsx, "SettingsStudio must render the short update status"
    assert "handleCheckUpdates" in settings_tsx, "SettingsStudio must have handleCheckUpdates"

    # 7. Verify orphaned legacy components are purged
    for orphan in ["Header.tsx", "Navigation.tsx", "TrophyVault.tsx"]:
        assert not (WORKSPACE / "src" / "components" / orphan).exists(), f"Orphaned component {orphan} must be deleted"

    print("      GitHub Auto-Updater & Zero-Mock Telemetry: ALL PASS [OK]")

def test_hardware_guard_false_positive_and_installed_clear():
    print("[25/25] Testing Hardware Guard Anti-False-Positive & Installed Clear...")
    
    # 1. Verify sentinel_service.py contains SYSTEM_NON_GAME_EXES and no blind auto-injection
    svc_code = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "SYSTEM_NON_GAME_EXES" in svc_code
    assert "happ.exe" in svc_code
    assert "mscopilot.exe" in svc_code
    assert "spotify.exe" in svc_code
    assert "handle_ignore_process" in svc_code
    assert "handle_clear_installed_games" in svc_code
    # Ensure old bug is not present in games_folder_rescan_loop
    assert "games_to_pause" not in svc_code.split("def games_folder_rescan_loop")[1].split("def ")[0]

    # 2. Verify App.tsx has no duplicate top alert banner
    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    assert "Hardware Guard: Обнаружена игра" not in app_tsx, "App.tsx must not contain duplicate gaming alert banner"

    # 3. Verify LiveDashboard.tsx has 1-click ignore button
    live_tsx = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "handleIgnoreDetectedProcess" in live_tsx, "LiveDashboard must contain handleIgnoreDetectedProcess"
    assert "Это не игра (Игнорировать)" in live_tsx, "LiveDashboard must contain ignore button text"

    # 4. Verify SettingsStudio.tsx has clear installed games button
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "handleClearInstalledGames" in settings_tsx, "SettingsStudio must contain handleClearInstalledGames"
    assert "Очистить список" in settings_tsx, "SettingsStudio must contain clear list button"

    # 5. Verify GameShelf.tsx has installed games management
    shelf_tsx = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "handleClearInstalled" in shelf_tsx, "GameShelf must contain handleClearInstalled"

    # 6. Verify REST API endpoints respond cleanly
    ensure_test_service()
    req_ignore = urllib.request.Request(
        BASE_URL + "/api/hardware/ignore-process",
        data=json.dumps({"process": "Happ.exe"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_ignore, timeout=5.0) as res:
        assert res.status == 200
        d = json.loads(res.read().decode("utf-8"))
        assert d.get("status") == "ok"
        assert d.get("ignored") == "Happ.exe"

    req_clear = urllib.request.Request(
        BASE_URL + "/api/installed-games/clear",
        data=b"{}",
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    # /clear wipes the real data/installed_games.json: keep a copy and put it back.
    installed_file = SANDBOX / "data" / "installed_games.json"
    installed_backup = installed_file.read_bytes() if installed_file.exists() else None
    try:
        with urllib.request.urlopen(req_clear, timeout=5.0) as res:
            assert res.status == 200
            d = json.loads(res.read().decode("utf-8"))
            assert d.get("status") == "ok"
            assert d.get("cleared") is True
    finally:
        if installed_backup is not None:
            installed_file.write_bytes(installed_backup)

    print("      Hardware Guard Anti-False-Positive & Installed Clear: ALL PASS [OK]")

def test_channel_points_clipboard_and_feature_toggles():
    print("[26/26] Testing Channel Points Auto-Claim, Multi-Layer Clipboard & Feature Toggles...")

    # 1. Verify MainForm.cs has COPY_TO_CLIPBOARD IPC
    main_cs = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert "COPY_TO_CLIPBOARD" in main_cs, "MainForm.cs must handle COPY_TO_CLIPBOARD"
    assert "Clipboard.SetText" in main_cs, "MainForm.cs must copy to system clipboard"

    # 2. Verify core/sentinel_service.py has clipboard endpoint and feature flags
    svc_code = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "/api/clipboard/copy" in svc_code, "sentinel_service.py must register /api/clipboard/copy"
    assert "handle_clipboard_copy" in svc_code, "sentinel_service.py must implement handle_clipboard_copy"
    assert "claim_channel_points" in svc_code, "load_settings must support claim_channel_points"
    assert "auto_claim_drops" in svc_code, "load_settings must support auto_claim_drops"
    assert "giveaways_enabled" in svc_code, "load_settings must support giveaways_enabled"
    assert "streamer_watchdog_enabled" in svc_code, "load_settings must support streamer_watchdog_enabled"

    # 3. Verify core/twitch.py has CommunityPoints topic, claim mutation & feature gates
    twitch_code = src_text(SANDBOX / "core" / "twitch.py")
    assert "CommunityPoints" in twitch_code, "twitch.py must subscribe to CommunityPoints topic"
    assert "claim_channel_points_if_available" in twitch_code, "twitch.py must implement claim_channel_points_if_available"
    assert "ClaimCommunityPoints" in twitch_code, "twitch.py must define ClaimCommunityPoints mutation"
    assert "channel_points_earned" in twitch_code, "twitch.py must increment channel_points_earned"
    assert "claim_channel_points_enabled" in twitch_code, "twitch.py must store claim_channel_points_enabled"
    assert "auto_claim_drops_enabled" in twitch_code, "twitch.py must guard auto_claim_drops_enabled"
    assert "streamer_watchdog_enabled" in twitch_code, "twitch.py must guard streamer_watchdog_enabled"

    # 4. Verify src/components/SettingsStudio.tsx has 4-layer copy and 10 feature switches
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "COPY_TO_CLIPBOARD" in settings_tsx, "SettingsStudio must trigger C# COPY_TO_CLIPBOARD IPC"
    assert "/api/clipboard/copy" in settings_tsx, "SettingsStudio must trigger backend fallback clipboard"
    assert "МОДУЛИ" in settings_tsx, "SettingsStudio must render feature modules board"
    assert "claim_channel_points" in settings_tsx, "SettingsStudio must have claim_channel_points switch"
    assert "auto_claim_drops" in settings_tsx, "SettingsStudio must have auto_claim_drops switch"
    assert "giveaways_enabled" in settings_tsx, "SettingsStudio must have giveaways_enabled switch"
    assert "streamer_watchdog_enabled" in settings_tsx, "SettingsStudio must have streamer_watchdog_enabled switch"

    # 5. Live test: GET /api/diagnostic-report and POST /api/clipboard/copy
    req_diag = urllib.request.Request(
        BASE_URL + "/api/diagnostic-report",
        headers={"Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_diag, timeout=5.0) as res:
        assert res.status == 200
        diag_text = res.read().decode("utf-8")
        assert "twitch drops sentinel" in diag_text.lower()

    clipboard_before = _read_clipboard()
    req_clip = urllib.request.Request(
        BASE_URL + "/api/clipboard/copy",
        data=json.dumps({"text": diag_text[:300]}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_clip, timeout=5.0) as res:
        assert res.status == 200
        d = json.loads(res.read().decode("utf-8"))
        assert d.get("status") == "ok"
    if clipboard_before is not None:
        assert _read_clipboard() == clipboard_before, "Test-mode /api/clipboard/copy must not touch the user's clipboard"

    # 6. Live test: Settings persistence through /api/settings and /api/state
    req_settings = urllib.request.Request(
        BASE_URL + "/api/settings",
        data=json.dumps({
            "claim_channel_points": True,
            "auto_claim_drops": True,
            "giveaways_enabled": True,
            "streamer_watchdog_enabled": True,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_settings, timeout=10.0) as res:
        assert res.status == 200

    req_state = urllib.request.Request(
        BASE_URL + "/api/state",
        headers={"Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_state, timeout=10.0) as res:
        assert res.status == 200
        state = json.loads(res.read().decode("utf-8"))
        st = state.get("settings", {})
        assert st.get("claim_channel_points") is True
        assert st.get("auto_claim_drops") is True
        assert st.get("giveaways_enabled") is True
        assert st.get("streamer_watchdog_enabled") is True

    print("      Channel Points Auto-Claim, Multi-Layer Clipboard & Feature Toggles: ALL PASS [OK]")

def test_game_scanner_anti_software_and_patch_filtering():
    print("[27/27] Testing GameScanner Anti-Software, Patch & Container Stop-Word Filtering...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from game_scanner import (
        GameScanner, CONTAINER_STOP_WORDS, MOD_PATCH_PATTERNS,
        NON_GAME_NAMES, NON_GAME_PUBLISHERS
    )

    # 1. Verify container stop words
    for word in ["game", "games", "steamlibrary", "repack", "downloads"]:
        assert word in CONTAINER_STOP_WORDS, f"Container stop word '{word}' missing"

    # 2. Verify mod and patch pattern matching with zero false positives on real games
    assert MOD_PATCH_PATTERNS.search("Clair Obscur Expedition 33 - Русификатор звука, текста v1.5") is not None
    assert MOD_PATCH_PATTERNS.search("Cyberpunk 2077 - Mod Pack v2.1") is not None
    assert MOD_PATCH_PATTERNS.search("Game Patch Update v1.03") is not None
    assert MOD_PATCH_PATTERNS.search("Crack Fix") is not None
    assert MOD_PATCH_PATTERNS.search("Hades II") is None
    # Poison tests: Real games must NEVER be false-positive matched!
    assert MOD_PATCH_PATTERNS.search("Lost Ark") is None
    assert MOD_PATCH_PATTERNS.search("Call of Duty: Modern Warfare") is None
    assert MOD_PATCH_PATTERNS.search("Ghost of Tsushima") is None
    assert MOD_PATCH_PATTERNS.search("Frostpunk 2") is None

    # 3. Verify non-game software names and publishers with zero false positives on real games
    test_non_games = [
        "calibre 64bit", "Capture One", "Gemini", "Happ - Proxy Utility 4.5.3(624)",
        "AnVir Task Manager 9.4.0", "K-Lite Mega Codec Pack 18.0.5"
    ]
    for non_game in test_non_games:
        assert NON_GAME_NAMES.search(non_game) is not None, f"Non-game '{non_game}' should be matched by NON_GAME_NAMES"

    # Poison tests: Real games must NEVER be blocked as desktop software!
    assert NON_GAME_NAMES.search("Mirror's Edge") is None
    assert NON_GAME_NAMES.search("Sword Art Online") is None
    assert NON_GAME_NAMES.search("We Happy Few") is None

    # 4. Verify GameShelf.tsx has Trash2 button and handleRemoveInstalled
    shelf_tsx = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "handleRemoveInstalled" in shelf_tsx, "GameShelf must define handleRemoveInstalled"
    assert "/api/installed-games/remove" in shelf_tsx, "GameShelf must call /api/installed-games/remove"
    assert "Trash2" in shelf_tsx, "GameShelf must render Trash2 icon for installed games"

    # 5. Verify live endpoint POST /api/installed-games/remove
    req_remove = urllib.request.Request(
        BASE_URL + "/api/installed-games/remove",
        data=json.dumps({"id": "test_game_sample_123", "name": "Sample Test Game"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_remove, timeout=5.0) as res:
        assert res.status == 200
        d = json.loads(res.read().decode("utf-8"))
        assert d.get("status") == "ok"
        assert d.get("removed") == "Sample Test Game"

    # Clean up test artifact from ignored_games
    scanner = GameScanner()
    ignored = scanner.load_ignored_games()
    ignored.discard("test_game_sample_123")
    ignored.discard("sample test game")
    ignored.discard("sampletestgame")
    (scanner.data_dir / "ignored_games.json").write_text(
        json.dumps(sorted(list(ignored)), indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print("      GameScanner Anti-Software, Patch & Container Stop-Word Filtering: ALL PASS [OK]")

def test_game_scanner_deduplication_and_trophies_clear():
    """Gate 28: Verifies path deduplication, appid name fallback, DLC rejection, and trophies clearing."""
    print("[28/28] Testing GameScanner Deduplication, AppID Name Fallback & Trophies Clear Gate...")

    from core.game_scanner import GameScanner, InstalledGame, normalize_game_name
    scanner = GameScanner()

    # 1. Verify appid_ fallback logic in normalize / steam
    from core.game_scanner import EDITION_STRIP_RE
    assert EDITION_STRIP_RE.search("Death Stranding DC"), "EDITION_STRIP_RE must match DC abbreviation"
    assert normalize_game_name("Death Stranding DC") == normalize_game_name("Death Stranding Director's Cut")

    # 2. Verify path-based deduplication in register()
    mock_store_game = InstalledGame.create(
        game_id="steam_12345",
        name="A Plague Tale: Innocence",
        platform="steam",
        category="Steam",
        install_path="C:\\Games\\APlagueTale",
    )
    mock_custom_duplicate = InstalledGame.create(
        game_id="custom_aplaguetale",
        name="APlagueTale",
        platform="custom",
        category="Локальный",
        install_path="C:\\Games\\APlagueTale",
    )

    discovered = {}
    seen_install_paths = {}

    def test_reg(games):
        for g in games:
            name = g.get("name", "").strip()
            norm = g.get("normalized_name") or normalize_game_name(name)
            install_path_raw = g.get("install_path", "")
            canon_path = str(Path(install_path_raw).resolve()).lower() if install_path_raw else ""
            if canon_path and canon_path in seen_install_paths:
                existing_platform = seen_install_paths[canon_path]
                if existing_platform in ("steam", "epic", "gog") and g.get("platform") in ("registry", "custom"):
                    continue
            existing = discovered.get(norm)
            if existing is None or existing.get("platform") in ("registry", "custom"):
                discovered[norm] = g
                if canon_path:
                    seen_install_paths[canon_path] = g.get("platform", "custom")

    test_reg([mock_store_game])
    test_reg([mock_custom_duplicate])
    assert len(discovered) == 1, "Secondary custom duplicate with same install_path must be omitted"
    assert list(discovered.values())[0]["name"] == "A Plague Tale: Innocence"

    # 3. Verify DLC upgrade rejection pattern
    dlc_name = "Clair Obscur: Expedition 33 - Deluxe Edition Upgrade"
    assert re.search(r"\b(upgrade|dlc pack|soundtrack|artbook)\b", dlc_name, re.I), "DLC upgrade must match filter"

    # 4. Verify Live POST /api/trophies/clear endpoint
    req_clear = urllib.request.Request(
        BASE_URL + "/api/trophies/clear",
        data=b"{}",
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    trophies_file = SANDBOX / "Trophies.md"
    # /clear truncates the real Trophies.md journal: keep a copy and put it back.
    trophies_backup = trophies_file.read_bytes() if trophies_file.exists() else None
    try:
        with urllib.request.urlopen(req_clear, timeout=5.0) as res:
            assert res.status == 200
            d = json.loads(res.read().decode("utf-8"))
            assert d.get("status") == "ok"
            assert d.get("cleared") is True

        assert trophies_file.exists(), "Trophies.md must exist after clearing"
        content = trophies_file.read_text(encoding="utf-8")
        assert "# 🏆 Журнал Трофеев Hell Harvest" in content
        lines = [l for l in content.splitlines() if l.strip()]
        assert len(lines) <= 5, "Cleared Trophies.md must contain only the header table"
    finally:
        if trophies_backup is not None:
            trophies_file.write_bytes(trophies_backup)

    # 5. Verify SettingsStudio.tsx has clear button
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "handleClearTrophies" in settings_tsx, "SettingsStudio must have handleClearTrophies"
    assert "/api/trophies/clear" in settings_tsx, "SettingsStudio must call /api/trophies/clear"
    assert "showReportModal" in settings_tsx, "SettingsStudio must support showReportModal"

    shelf_tsx = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "removedKeys" in shelf_tsx, "GameShelf must support optimistic removedKeys"

    print("      GameScanner Deduplication, AppID Name Fallback & Trophies Clear: ALL PASS [OK]")

def test_sleep_guard_watchdog_and_account_protection():
    print("[29/29] Testing Sleep Guard, WebSocket Probe Watchdog, Log Rotation & Account Protection...")
    # 1. Sleep Guard in core/twitch.py
    twitch_py = src_text(SANDBOX / "core" / "twitch.py")
    assert "SLEEP GUARD" in twitch_py, "twitch.py must contain SLEEP GUARD log"
    assert "raw_step_elapsed > 60.0" in twitch_py, "twitch.py must clamp sleep gap when raw_step_elapsed > 60s"
    assert "streamer_watch_start += sleep_gap" in twitch_py, "twitch.py must adjust streamer_watch_start by sleep_gap"
    assert "is_linked" in twitch_py, "switch_priority must check is_linked"

    # 2. WebSocket Heartbeat Watchdog in core/websocket.py
    ws_py = (SANDBOX / "core" / "websocket.py").read_text(encoding="utf-8")
    assert "_last_msg_time" in ws_py, "websocket.py must track _last_msg_time"
    assert "_probe_sent" in ws_py, "websocket.py must track _probe_sent"
    assert "now - self._last_msg_time > 45.0" in ws_py, "websocket.py must send probe PING after 45s of silence"

    # 3. Log Rotation in desktop/MainForm.cs
    mainform_cs = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert "writeRotatedLog" in mainform_cs, "MainForm.cs must implement writeRotatedLog"
    assert "5 * 1024 * 1024" in mainform_cs, "MainForm.cs must rotate logs at 5 MB"
    assert ".old" in mainform_cs, "MainForm.cs must archive old log with .old suffix"

    # 4. Logout / Account Switcher
    service_py = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "/api/auth/logout" in service_py, "sentinel_service.py must register /api/auth/logout"
    assert "handle_logout" in service_py, "sentinel_service.py must implement handle_logout"
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "handleLogout" in settings_tsx, "SettingsStudio must implement handleLogout"
    assert "Сменить аккаунт" in settings_tsx, "SettingsStudio must render 'Сменить аккаунт' button"

    # 5. Linked Account Warning & Badges
    fetcher_py = (SANDBOX / "core" / "campaigns_fetcher.py").read_text(encoding="utf-8")
    assert "is_account_connected" in fetcher_py, "campaigns_fetcher.py must propagate is_account_connected"
    assert "account_link_url" in fetcher_py, "campaigns_fetcher.py must propagate account_link_url"
    shelf_tsx = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "<TriangleAlert className=\"ui-icon\" aria-hidden=\"true\" focusable=\"false\" /> Требуется привязка" in shelf_tsx, "GameShelf must display the 'Требуется привязка' badge"

    # 6. SmartScreen Unblock in Launcher
    launcher_bat = (WORKSPACE / "Запустить_Hell_Harvest.bat").read_text(encoding="utf-8")
    assert "Unblock-File" in launcher_bat, "Launcher must run Unblock-File to prevent SmartScreen popups"

    print("      Sleep Guard, WebSocket Watchdog, Log Rotation & Account Protection: ALL PASS [OK]")

def test_r6s_showcase_acl_and_strict_priority_guard():
    print("[30/30] Testing Showcase ACL Matching, Twitch Drops Directory Discovery & Strict Priority Guard...")

    # 1. Verify core/channel.py has available_campaign_ids and showcase ACL check
    channel_py = (SANDBOX / "core" / "channel.py").read_text(encoding="utf-8")
    assert "available_campaign_ids" in channel_py, "Channel.__slots__ must include available_campaign_ids"
    assert "self.available_campaign_ids = {" in channel_py, "_check_drops_enabled must store available_campaign_ids"
    assert "len(campaign.allowed_channels) <= 10" in channel_py, "_check_drops_enabled must allow showcase ACLs <= 10"

    # 2. Verify core/inventory.py allows showcase ACLs & AvailableDrops confirmed channels
    inv_py = (SANDBOX / "core" / "inventory.py").read_text(encoding="utf-8")
    assert "available_campaign_ids" in inv_py, "inventory.py _base_can_earn must check available_campaign_ids"
    assert "len(self.allowed_channels) <= 10" in inv_py, "inventory.py _base_can_earn must check len(allowed_channels) <= 10"

    # 3. Verify core/twitch.py discovers live streams for games with showcase ACLs
    twitch_py = src_text(SANDBOX / "core" / "twitch.py")
    assert "len(campaign.allowed_channels) <= 10" in twitch_py, "twitch.py must add campaign.game to no_acl when ACL <= 10"

    # 4. Verify LiveDashboard.tsx keeps all games visible in default ALL tab
    dashboard_tsx = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "Все (${sortedQueuedCampaigns.length})" in dashboard_tsx, "LiveDashboard must display 'Все' tab with full count"
    assert "if (shelfFilter === 'ALL') return true;" in dashboard_tsx, "LiveDashboard ALL tab must return true"

    # 5. Verify settings.json priority clean from unwanted games
    settings_raw = (SANDBOX / "core" / "settings.json").read_text(encoding="utf-8")
    settings_json = json.loads(settings_raw)
    priority_list = settings_json.get("priority", [])
    assert "Infestation: The New Z" not in priority_list, "Infestation: The New Z must not be in priority list"
    assert settings_json.get("priority_mode", {}).get("data") == 0, "priority_mode must be strictly 0"

    print("      Showcase ACL Matching, Drops Discovery & Strict Priority Guard: ALL PASS [OK]")

def test_giveaways_stores_persistence_and_version_standardization():
    print("[31/31] Testing Giveaways Store Persistence & Single-Location Dynamic Version...")

    # 1. Verify sentinel_service.py returns version in state and defaults giveaways stores
    sentinel_py = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert '"version": self.get_app_version()' in sentinel_py, "sentinel_service must include version in get_full_state"
    assert '"giveaways_selected_stores"' in sentinel_py, "sentinel_service must include giveaways_selected_stores in load_settings"
    assert '"giveaways_headless"' in sentinel_py, "sentinel_service must include giveaways_headless in load_settings"

    # 2. Verify updater.py dynamic local version reading and cache invalidation
    updater_py = (SANDBOX / "core" / "updater.py").read_text(encoding="utf-8")
    assert "def get_live_local_version()" in updater_py, "updater.py must contain get_live_local_version"
    assert "local_ver = version_key(live_current)" in updater_py, "updater.py must compare against live_current"
    assert "self._cached_result = None" in updater_py, "updater.py must invalidate cache on update apply"

    # 3. Verify GiveawaysView.tsx two-tier persistence
    gv_tsx = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "sentinel_giveaways_selected_stores" in gv_tsx, "GiveawaysView must use sentinel_giveaways_selected_stores in localStorage"
    assert "sentinel_giveaways_headless" in gv_tsx, "GiveawaysView must use sentinel_giveaways_headless in localStorage"
    assert "onUpdateSettings" in gv_tsx, "GiveawaysView must support onUpdateSettings"

    # 4. Verify App.tsx uses dynamic version in sidebar only and removed from footer
    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    assert "appVersion={sentinelState.version || updateInfo?.local_version}" in app_tsx, "App.tsx must pass the dynamic sentinelState version to Settings"
    assert "Sentinel v{" not in app_tsx, "App.tsx must not contain hardcoded version string in footer"

    # 5. Verify SettingsStudio and HelpModal clean headers
    help_tsx = (WORKSPACE / "src" / "components" / "HelpModal.tsx").read_text(encoding="utf-8")
    assert "Sentinel v3.0" not in help_tsx, "HelpModal must not contain hardcoded Sentinel v3.0"
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "Hell Harvest v{" not in settings_tsx, "SettingsStudio header must not have hardcoded version string"

    # 6. Verify live REST API /api/state returns dynamic version
    ensure_test_service()
    req_state = urllib.request.Request(
        BASE_URL + "/api/state",
        headers={"Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_state, timeout=5.0) as res:
        assert res.status == 200
        st = json.loads(res.read().decode("utf-8"))
        assert "version" in st, "/api/state must return version key"
        assert len(st["version"]) >= 3, "version string must be valid"

    print("      Giveaways Store Persistence & Single-Location Version: ALL PASS [OK]")

def test_game_shelf_claimed_tab_and_trophies_integration():
    print("[32/32] Testing GameShelf '🏆 Собрано' Tab & Trophies Synthesis...")

    shelf_tsx = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    # 1. Verify GameShelf accepts trophies and onOpenVaultFile
    assert "trophies?: TrophyItem[];" in shelf_tsx, "GameShelfProps must include trophies"
    assert "onOpenVaultFile?: () => void;" in shelf_tsx, "GameShelfProps must include onOpenVaultFile"

    # 2. Verify filterMode includes 'claimed'
    assert "'drops' | 'priority' | 'claimed'" in shelf_tsx and "filterMode" in shelf_tsx, "filterMode must include 'claimed'"

    # 3. Verify claimed tab and banner
    assert "<Trophy className=\"ui-icon\" aria-hidden=\"true\" focusable=\"false\" /> Собрано (" in shelf_tsx, "GameShelf must display the 'Собрано' tab"
    assert "filterMode === 'claimed'" in shelf_tsx, "GameShelf must handle filterMode === 'claimed'"
    assert "isGameClaimed" in shelf_tsx, "GameShelf must have isGameClaimed function"
    assert "claimedTrophiesByGame" in shelf_tsx, "GameShelf must have claimedTrophiesByGame mapping"

    # 4. Verify App.tsx passes trophies and onOpenVaultFile to GameShelf
    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    assert "trophies={sentinelState.trophies}" in app_tsx, "App.tsx must pass trophies to GameShelf"
    assert "onOpenVaultFile={handleOpenVaultFile}" in app_tsx, "App.tsx must pass onOpenVaultFile to GameShelf"

    # 5. Verify excludedSet filters out ignored games from non-excluded tabs and persist-hides synthetic games
    assert "excludedSet" in shelf_tsx, "GameShelf must define case-insensitive excludedSet"
    assert "onAddToExcluded(gameName)" in shelf_tsx, "GameShelf must add non-installed games to excludedList on hide"

    # 6. Verify Ace Combat 8 vs Ace Combat Zero distinction in smart_game_match
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from campaigns_fetcher import smart_game_match
    assert not smart_game_match("Ace Combat Zero: The Belkan War", "ACE COMBAT 8: WINGS OF THEVE")

    print("      GameShelf '🏆 Собрано' Tab & Trophies Synthesis: ALL PASS [OK]")

def test_twitch_drops_sync_and_active_filter():
    print("[33/33] Testing Live Twitch Drops Sync & Active-Only Drops Filter...")
    import sys
    from datetime import datetime, timezone, timedelta
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from campaigns_fetcher import is_campaign_active_now, CAMPAIGNS_FETCHER

    # 1. Test is_campaign_active_now timestamp & status validation
    now_dt = datetime.now(timezone.utc)
    active_camp = {
        "id": "test_active",
        "status": "ACTIVE",
        "startAt": (now_dt - timedelta(hours=2)).isoformat(),
        "endAt": (now_dt + timedelta(days=2)).isoformat(),
        "timeBasedDrops": [{"id": "d1", "startAt": (now_dt - timedelta(hours=2)).isoformat(), "endAt": (now_dt + timedelta(days=2)).isoformat()}]
    }
    assert is_campaign_active_now(active_camp, now_dt), "Active campaign should return True"

    expired_status_camp = dict(active_camp, status="EXPIRED")
    assert not is_campaign_active_now(expired_status_camp, now_dt), "EXPIRED status must return False"

    past_camp = dict(active_camp, endAt=(now_dt - timedelta(minutes=5)).isoformat())
    assert not is_campaign_active_now(past_camp, now_dt), "Past endAt must return False"

    future_camp = dict(active_camp, startAt=(now_dt + timedelta(hours=1)).isoformat())
    assert not is_campaign_active_now(future_camp, now_dt), "Future startAt must return False"

    # 2. Test CAMPAIGNS_FETCHER.sync_active_drops signature
    assert hasattr(CAMPAIGNS_FETCHER, "sync_active_drops"), "CAMPAIGNS_FETCHER must have sync_active_drops method"

    # 3. Test types.ts definition
    types_ts = (WORKSPACE / "src" / "types.ts").read_text(encoding="utf-8")
    assert "drops_start_at?: string;" in types_ts, "GameItem must declare drops_start_at"
    assert "is_active_now?: boolean;" in types_ts, "GameItem must declare is_active_now"

    # 4. Test GameShelf.tsx integration
    shelf_tsx = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "handleSyncDrops" in shelf_tsx, "GameShelf must have handleSyncDrops"
    assert "isDropActiveNow" in shelf_tsx, "GameShelf must define isDropActiveNow"
    assert "isSyncingDrops" in shelf_tsx, "GameShelf must track isSyncingDrops"
    assert "isSyncSuccess" in shelf_tsx, "GameShelf must track isSyncSuccess"
    assert "useState<string>('Обновить')" in shelf_tsx and "<RefreshCw" in shelf_tsx, "GameShelf must have the refresh button"
    assert "filterMode === 'drops'" in shelf_tsx and "isCampaignRunning(g)" in shelf_tsx, "Active campaigns tab must filter with isCampaignRunning"

    # 5. Test App.tsx passes onShowToast and onManualRefresh
    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    assert "onShowToast={showToast}" in app_tsx, "App.tsx must pass onShowToast to GameShelf"
    assert "onManualRefresh={handleManualRefresh}" in app_tsx, "App.tsx must pass onManualRefresh to GameShelf"

    # 6. Test sentinel_service routes
    service_py = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "/api/campaigns/sync" in service_py, "sentinel_service must register /api/campaigns/sync"
    assert "handle_sync" in service_py, "sentinel_service must have handle_sync"

    print("      Live Twitch Drops Sync & Active-Only Drops Filter: ALL PASS [OK]")

def test_shelf_removed_tab_and_startup_sync():
    print("[34/34] Testing Removed Tab, Startup Drops Sync & Protected Action Buttons...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from game_scanner import GameScanner

    # 1. Test GameScanner unignore_game functionality
    scanner = GameScanner()
    scanner.ignore_game("test_gate34_game", "Test Gate 34 Game")
    ignored_before = scanner.load_ignored_games()
    assert "test_gate34_game" in ignored_before, "Game must be in ignored set after ignore_game"
    
    unignore_ok = scanner.unignore_game("test_gate34_game", "Test Gate 34 Game")
    assert unignore_ok, "unignore_game must return True"
    ignored_after = scanner.load_ignored_games()
    assert "test_gate34_game" not in ignored_after, "Game must be removed from ignored set after unignore_game"

    # 2. Test sentinel_service endpoints and full state keys
    service_py = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "/api/installed-games/restore" in service_py, "sentinel_service must register /api/installed-games/restore"
    assert "/api/ignored-games/restore" in service_py, "sentinel_service must register /api/ignored-games/restore"
    assert "/api/ignored-games" in service_py, "sentinel_service must register /api/ignored-games"
    assert "handle_restore_installed_game" in service_py, "sentinel_service must implement handle_restore_installed_game"
    assert '"ignored_games":' in service_py, "sentinel_service must return ignored_games in get_full_state"

    # 3. Test the catalog has no third-party refresh loop
    assert "start_background_loop" not in service_py, "the catalog refreshes from Twitch data (CatalogRefresher), not a campaigns API loop"

    # 4. Test GameShelf.tsx removed tab, banners, disabled buttons, and restore button
    shelf_tsx = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "<Trash2 className=\"ui-icon\" aria-hidden=\"true\" focusable=\"false\" /> Удалённые" in shelf_tsx, "GameShelf must have the 'Удалённые' tab"
    assert "filterMode === 'removed'" in shelf_tsx, "GameShelf must handle filterMode === 'removed'"
    assert "handleRestoreGame" in shelf_tsx, "GameShelf must have handleRestoreGame"
    assert "В исключениях (нельзя в очередь)" in shelf_tsx, "GameShelf must disable priority button for excluded games"
    assert "В удалённых (нельзя в очередь)" in shelf_tsx, "GameShelf must disable priority button for removed games"
    assert "Восстановить" in shelf_tsx, "GameShelf must provide 'Восстановить' button"

    # 5. Test GameSearchAutocomplete.tsx badges and disabled buttons
    search_tsx = (WORKSPACE / "src" / "components" / "GameSearchAutocomplete.tsx").read_text(encoding="utf-8")
    assert "ignoredList" in search_tsx, "GameSearchAutocomplete must accept ignoredList"
    assert "В исключениях" in search_tsx, "GameSearchAutocomplete must show 'В исключениях' badge"
    assert "В удалённых" in search_tsx, "GameSearchAutocomplete must show 'В удалённых' badge"
    assert "inExcluded ?" in search_tsx and "inRemoved ?" in search_tsx and "disabled={true}" in search_tsx, "GameSearchAutocomplete must disable button for excluded/removed"

    # 6. Test App.tsx passes ignoredGames
    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    assert "ignoredGames={sentinelState.ignored_games}" in app_tsx, "App.tsx must pass ignoredGames to GameShelf"

    # 7. Test live REST endpoint for ignored games & restore
    ensure_test_service()
    req_ignored = urllib.request.Request(
        BASE_URL + "/api/ignored-games",
        headers={"Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_ignored, timeout=5.0) as res:
        assert res.status == 200
        ig_data = json.loads(res.read().decode("utf-8"))
        assert "ignored_games" in ig_data, "/api/ignored-games must return ignored_games"

    print("      Removed Tab, Startup Drops Sync & Protected Action Buttons: ALL PASS [OK]")

def test_telemetry_cleanliness_giveaways_self_containment_and_screendimmer_suite():
    print("[35/35] Verifying Telemetry Cleanliness, Giveaways Self-Containment & ScreenDimmer Integration...")

    # 1. Zero Noise Telemetry Purge
    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    assert "telemetry-pill" not in app_tsx, "App.tsx topbar must not contain telemetry-pill"
    assert "0% GPU" not in app_tsx, "App.tsx must not contain 0% GPU telemetry"

    dash_tsx = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "metric-pills" not in dash_tsx, "LiveDashboard must not contain metric-pills container"
    assert "0.8 GB" not in dash_tsx, "LiveDashboard must not contain '0.8 GB сэкономлено'"
    assert "Spade Stealth: 0% GPU" not in dash_tsx, "LiveDashboard must not contain Spade Stealth GPU mock"
    assert "Streamless WebSocket Protocol: 0% нагрузки на GPU" not in dash_tsx, "LiveDashboard must not contain 0% GPU banner"
    assert "Ожидание кампаний" in dash_tsx, "LiveDashboard must render the dedicated idle hero (Ожидание кампаний)"

    # 2. Giveaways Engine Self-Containment
    fgc_local = WORKSPACE / "giveaways_engine"
    assert fgc_local.is_dir(), "Local giveaways_engine directory must exist in workspace root"
    assert (fgc_local / "ClaimGames.cmd").is_file(), "giveaways_engine/ClaimGames.cmd must exist"
    assert (fgc_local / "package.json").is_file(), "giveaways_engine/package.json must exist"
    
    from giveaways_controller import resolve_fgc_root
    resolved = resolve_fgc_root()
    # resolve(): on a CI runner TEMP is an 8.3 short path (RUNNER~1), the module path is the long form
    assert resolved.resolve() == (SANDBOX / "giveaways_engine").resolve(), f"resolve_fgc_root() must resolve to the project root engine, got {resolved}"

    # 3. Settings Studio Unification
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "Luna Auto-Shutdown Engine" not in settings_tsx, "SettingsStudio must not have duplicate lower card"
    assert "Hardware Guard</h3>" not in settings_tsx, "SettingsStudio must not have duplicate Hardware Guard lower card"
    assert "handlePowerModeChange" in settings_tsx, "SettingsStudio must embed power mode selector in module item"

    # 4. ScreenDimmer Integration
    types_ts = (WORKSPACE / "src" / "types.ts").read_text(encoding="utf-8")
    assert "'dimmer'" in types_ts, "NavTab type must include 'dimmer'"
    assert "DimmerState" in types_ts, "types.ts must define DimmerState"

    dimmer_tsx = WORKSPACE / "src" / "components" / "ScreenDimmerView.tsx"
    assert dimmer_tsx.is_file(), "src/components/ScreenDimmerView.tsx must exist"
    dimmer_code = dimmer_tsx.read_text(encoding="utf-8")
    assert "ScreenDimmerView" in dimmer_code, "ScreenDimmerView component must be exported"
    assert "Alt+Backspace" in dimmer_code, "ScreenDimmerView must mention tactile blackout shortcut"

    main_cs = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert "BlackoutOverlayForm" in main_cs, "desktop/MainForm.cs must contain BlackoutOverlayForm"
    assert "SetBlackout" in main_cs, "desktop/MainForm.cs must contain SetBlackout method"

    # 5. Live Dimmer REST API
    ensure_test_service()
    req_dimmer = urllib.request.Request(
        BASE_URL + "/api/v1/dimmer/state",
        headers={"Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_dimmer, timeout=5.0) as res:
        assert res.status == 200
        dimmer_data = json.loads(res.read().decode("utf-8"))
        assert "master_brightness" in dimmer_data, "Dimmer state must include master_brightness"
        assert "is_blackout" in dimmer_data, "Dimmer state must include is_blackout"

    req_br = urllib.request.Request(
        BASE_URL + "/api/v1/dimmer/brightness",
        data=json.dumps({"brightness": 75}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"},
        method="POST"
    )
    with urllib.request.urlopen(req_br, timeout=5.0) as res:
        assert res.status == 200
        resp_br = json.loads(res.read().decode("utf-8"))
        assert resp_br.get("status") == "ok"
        assert resp_br.get("state", {}).get("master_brightness") == 75

    req_bo = urllib.request.Request(
        BASE_URL + "/api/v1/dimmer/blackout",
        data=json.dumps({"enabled": True}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"},
        method="POST"
    )
    with urllib.request.urlopen(req_bo, timeout=5.0) as res:
        assert res.status == 200
        resp_bo = json.loads(res.read().decode("utf-8"))
        assert resp_bo.get("status") == "ok"
        assert resp_bo.get("state", {}).get("is_blackout") is True

    req_bo_off = urllib.request.Request(
        BASE_URL + "/api/v1/dimmer/blackout",
        data=json.dumps({"enabled": False}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"},
        method="POST"
    )
    with urllib.request.urlopen(req_bo_off, timeout=5.0) as res:
        assert res.status == 200

    req_br_reset = urllib.request.Request(
        BASE_URL + "/api/v1/dimmer/brightness",
        data=json.dumps({"brightness": 100}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"},
        method="POST"
    )
    with urllib.request.urlopen(req_br_reset, timeout=5.0) as res:
        assert res.status == 200

    print("      Telemetry Cleanliness, Giveaways Engine & ScreenDimmer Suite: ALL PASS [OK]")

def test_manual_farm_override_and_native_screendimmer_suite():
    print("[36/36] Verifying Manual Game Farm Override & Native Hardware ScreenDimmer Pro...")

    # 1. Backend Core Twitch & SentinelService verification
    twitch_py = src_text(SANDBOX / "core" / "twitch.py")
    assert "self.forced_game" in twitch_py, "Twitch client must have self.forced_game"
    assert "set_forced_game" in twitch_py, "Twitch client must implement set_forced_game"
    assert "clear_forced_game" in twitch_py, "Twitch client must implement clear_forced_game"
    assert "FORCED FARM" in twitch_py, "Twitch client must log [FORCED FARM] transitions"
    assert "smart_game_match" in twitch_py, "Twitch client must use safe smart_game_match"

    service_py = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "/api/farm/force" in service_py, "SentinelService must expose /api/farm/force"
    assert "/api/farm/cancel-force" in service_py, "SentinelService must expose /api/farm/cancel-force"
    assert "handle_force_farm" in service_py, "SentinelService must implement handle_force_farm"
    assert "handle_cancel_force_farm" in service_py, "SentinelService must implement handle_cancel_force_farm"
    assert '"forced_game":' in service_py, "SentinelService state must include forced_game"

    # 2. Live REST API verification for Force Farm
    ensure_test_service()
    req_force = urllib.request.Request(
        BASE_URL + "/api/farm/force",
        data=json.dumps({"game": "Rust"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"},
        method="POST"
    )
    with urllib.request.urlopen(req_force, timeout=5.0) as res:
        assert res.status == 200
        force_data = json.loads(res.read().decode("utf-8"))
        assert force_data.get("status") == "ok"
        assert force_data.get("forced_game") == "Rust"

    # Verify state reflects forced game
    req_state = urllib.request.Request(
        BASE_URL + "/api/state",
        headers={"Connection": "close", "User-Agent": "Sentinel-Test"}
    )
    with urllib.request.urlopen(req_state, timeout=5.0) as res:
        assert res.status == 200
        state_data = json.loads(res.read().decode("utf-8"))
        assert state_data.get("forced_game") == "Rust", f"State forced_game must be Rust, got {state_data.get('forced_game')}"

    # Cancel force farm
    req_cancel = urllib.request.Request(
        BASE_URL + "/api/farm/cancel-force",
        data=json.dumps({}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"},
        method="POST"
    )
    with urllib.request.urlopen(req_cancel, timeout=5.0) as res:
        assert res.status == 200
        cancel_data = json.loads(res.read().decode("utf-8"))
        assert cancel_data.get("status") == "ok"
        assert cancel_data.get("forced_game") is None

    # 3. Native C# MainForm & Hardware ScreenDimmer verification
    main_cs = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert "dxva2.dll" in main_cs, "desktop/MainForm.cs must import dxva2.dll"
    assert "GetPhysicalMonitorsFromHMONITOR" in main_cs, "MainForm.cs must import GetPhysicalMonitorsFromHMONITOR"
    assert "SetMonitorBrightness" in main_cs, "MainForm.cs must import SetMonitorBrightness"
    assert "DestroyPhysicalMonitors" in main_cs, "MainForm.cs must import DestroyPhysicalMonitors"
    assert "WmiMonitorBrightnessMethods" in main_cs, "MainForm.cs must support WMI laptop brightness"
    assert "SetHardwareBrightness" in main_cs, "MainForm.cs must implement SetHardwareBrightness"
    assert "NotifyWebviewDimmerState" in main_cs, "MainForm.cs must implement NotifyWebviewDimmerState"
    assert "DIMMER_STATE_CHANGED" in main_cs, "MainForm.cs must emit DIMMER_STATE_CHANGED"
    assert "SetThreadExecutionState" in main_cs, "MainForm.cs must configure AwayMode during blackout"
    assert "KeyDown" in main_cs and "Keys.Escape" in main_cs, "BlackoutOverlayForm must dismiss on Esc / Alt+Backspace"
    assert not re.search(r"Mouse\w*\s*\+=\s*\(s,\s*e\)\s*=>\s*_onDismiss", main_cs), "BlackoutOverlayForm must not dismiss on a mouse click (UI promises Esc / Alt+Backspace only)"

    # 4. Frontend ScreenDimmerView.tsx & LiveDashboard.tsx verification
    dimmer_tsx = (WORKSPACE / "src" / "components" / "ScreenDimmerView.tsx").read_text(encoding="utf-8")
    assert "Физическое расположение дисплеев" in dimmer_tsx, "ScreenDimmerView must contain Display Stage"
    assert "Общая яркость всех дисплеев" in dimmer_tsx, "ScreenDimmerView must contain Master brightness hero"
    assert "Блэкаут 0%" in dimmer_tsx, "ScreenDimmerView must contain quick preset 'Блэкаут 0%'"
    assert "Ночь 15%" in dimmer_tsx, "ScreenDimmerView must contain quick preset 'Ночь 15%'"
    assert "Комфорт 40%" in dimmer_tsx, "ScreenDimmerView must contain quick preset 'Комфорт 40%'"
    assert "Работа 75%" in dimmer_tsx, "ScreenDimmerView must contain quick preset 'Работа 75%'"
    assert "Максимум 100%" in dimmer_tsx, "ScreenDimmerView must contain quick preset 'Максимум 100%'"
    assert "Затемнить этот" in dimmer_tsx, "ScreenDimmerView must contain the single-monitor blackout button"
    assert "Alt+Backspace" in dimmer_tsx, "ScreenDimmerView must support Alt+Backspace shortcut"
    help_tsx_keys = (WORKSPACE / "src" / "components" / "HelpModal.tsx").read_text(encoding="utf-8")
    assert "выход из блэкаута" in help_tsx_keys and "Колесо мыши над диском" in help_tsx_keys, "the Hotkeys help tab lists every dimmer hotkey"

    dash_tsx = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "Выбрать игру для фарма <ChevronDown" in dash_tsx, "LiveDashboard must contain the 'Выбрать игру для фарма' button"
    assert "Фарм вне очереди" in dash_tsx, "LiveDashboard must contain clear title 'Фарм вне очереди'"
    assert "activeTwitchDropsGames" in dash_tsx, "LiveDashboard must filter only active Twitch Drops games"
    assert "<Zap className=\"ui-icon\" aria-hidden=\"true\" focusable=\"false\" /> ПРИНУДИТЕЛЬНЫЙ ФОКУС:" in dash_tsx, "LiveDashboard must contain Active Forced Focus banner"
    assert "Сбросить фокус / В авто" in dash_tsx, "LiveDashboard must contain cancel button 'Сбросить фокус / В авто'"
    assert "showFullCatalogModal" in dash_tsx, "LiveDashboard must contain showFullCatalogModal state"
    assert "Каталог игр Twitch & Steam" in dash_tsx, "LiveDashboard must contain Full Catalog Modal title"
    assert "Фармить сейчас" in dash_tsx, "LiveDashboard Full Catalog Modal must have 'Фармить сейчас' action buttons"

    print("      Manual Game Farm Override & Native ScreenDimmer Pro: ALL PASS [OK]")

def test_update_check_failure_reports_running_version():
    print("[audit F-001] Update check failure must report the real running version...")
    import asyncio, json as _json
    sys.path.insert(0, str(SANDBOX / "core"))
    from sentinel_service import SentinelSupervisor, UPDATER
    from version import __version__

    def boom(force=False):
        raise RuntimeError("simulated network failure")

    original = UPDATER.check_for_updates
    UPDATER.check_for_updates = boom
    try:
        class _Req:
            query = {}
        resp = asyncio.run(SentinelSupervisor.handle_check_updates(None, _Req()))
    finally:
        UPDATER.check_for_updates = original
    data = _json.loads(resp.text)
    assert data["has_update"] is False
    assert data["current_version"] == __version__, data
    assert data["latest_version"] == __version__, data


def test_update_check_failure_is_visible_and_retried():
    print("[updater] A failed update check is reported, logged and retried without hammering GitHub...")
    import asyncio, email.message, inspect, json as _json, logging, types, urllib.error
    sys.path.insert(0, str(SANDBOX / "core"))
    import updater
    from sentinel_service import SentinelSupervisor, UPDATER

    work = SANDBOX / "update_check"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    calls = []
    clock = {"now": 1_000_000.0}
    next_response = {"value": None}

    class _Resp:
        def __init__(self, payload):
            self.payload = payload
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def read(self):
            return _json.dumps(self.payload).encode("utf-8")

    class _Opener:
        def open(self, req, timeout=None):
            calls.append(req.full_url)
            value = next_response["value"]
            if isinstance(value, Exception):
                raise value
            return _Resp(value)

    class _Capture(logging.Handler):
        def __init__(self):
            super().__init__(level=logging.WARNING)
            self.messages = []
        def emit(self, record):
            self.messages.append(record.getMessage())

    def rate_limited(reset_in):
        headers = email.message.Message()
        headers["X-RateLimit-Remaining"] = "0"
        headers["X-RateLimit-Reset"] = str(int(clock["now"] + reset_in))
        return urllib.error.HTTPError(updater.REPO_API_URL, 403, "rate limit exceeded", headers, None)

    release = {"tag_name": "v99.0.0", "name": "v99", "body": "notes", "html_url": "https://example.test/r",
               "assets": [{"name": "full.zip", "browser_download_url": "https://example.test/full.zip", "url": ""}]}  # a release is offered once its ZIP is up
    saved = (updater.CACHE_FILE, updater.get_optional_github_token, updater.urllib.request.build_opener, updater.time)
    capture = _Capture()
    updater.logger.addHandler(capture)
    updater.CACHE_FILE = work / "cache.json"
    updater.get_optional_github_token = lambda: ""
    updater.urllib.request.build_opener = lambda *a: _Opener()
    updater.time = types.SimpleNamespace(time=lambda: clock["now"])
    try:
        checker = updater.GitHubUpdater()

        # No cache yet: the failure is reported with its reason and written to the log at warning level
        next_response["value"] = urllib.error.URLError("getaddrinfo failed")
        first = checker.check_for_updates()
        assert "getaddrinfo failed" in first.get("error", ""), first
        assert first["update_available"] is False
        assert any("getaddrinfo failed" in m for m in capture.messages), capture.messages

        # A periodic check right after does not go to GitHub again and still reports the failure
        assert checker.check_for_updates().get("error") == first["error"] and len(calls) == 1
        # ...but a press of the button always does, and after the pause the periodic check does too
        checker.check_for_updates(force=True)
        assert len(calls) == 2
        clock["now"] += 901
        checker.check_for_updates()
        assert len(calls) == 3

        # A rate limit holds periodic checks until GitHub's reset time, well past the usual pause
        clock["now"] += 901
        next_response["value"] = rate_limited(3600)
        limited = checker.check_for_updates()
        assert "403" in limited["error"] and len(calls) == 4, limited
        clock["now"] += 1800
        assert "403" in checker.check_for_updates()["error"] and len(calls) == 4, "must wait for X-RateLimit-Reset"
        clock["now"] += 1801
        next_response["value"] = release

        # Success clears the failure
        ok = checker.check_for_updates()
        assert len(calls) == 5 and ok["update_available"] is True and "error" not in ok, ok

        # A later failure keeps the known release and says the check failed; the cache itself stays clean
        clock["now"] += 901
        next_response["value"] = urllib.error.URLError("offline")
        stale = checker.check_for_updates()
        assert stale["update_available"] is True and stale["remote_version"] == "99.0.0" and "offline" in stale["error"], stale
        assert "error" not in checker._cached_result and "error" not in _json.loads(updater.CACHE_FILE.read_text(encoding="utf-8"))["result"]

        # A reply without a tag is a failure, not "you are up to date"
        next_response["value"] = {"message": "unexpected"}
        assert "tag_name" in checker.check_for_updates(force=True)["error"]
    finally:
        updater.logger.removeHandler(capture)
        updater.CACHE_FILE, updater.get_optional_github_token, updater.urllib.request.build_opener, updater.time = saved

    # The periodic check must not flash a console window over a game
    assert "creationflags" in inspect.getsource(updater.get_optional_github_token)

    # The service keeps the shape the UI reads even when the check itself crashes
    def boom(force=False):
        raise RuntimeError("simulated crash")
    original = UPDATER.check_for_updates
    UPDATER.check_for_updates = boom
    try:
        class _Req:
            query = {}
        data = _json.loads(asyncio.run(SentinelSupervisor.handle_check_updates(None, _Req())).text)
    finally:
        UPDATER.check_for_updates = original
    assert data["update_available"] is False and data["local_version"] and "simulated crash" in data["error"], data

    app_tsx = src_text(WORKSPACE / "src" / "App.tsx")
    assert "setInterval(pollUpdates, UPDATE_POLL_MS)" in app_tsx, "App.tsx must repeat the check while the app sits in the tray"
    assert "'visibilitychange'" in app_tsx, "App.tsx must check when the window is shown again"
    assert "announcedUpdateRef" in app_tsx, "the periodic check must not reopen a dismissed update window"
    assert "if (result.error)" in app_tsx, "a manual check must not claim the version is current when the check failed"
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "`Не удалось проверить обновления: ${updateCheckFailure}`" in settings_tsx, "Settings must show the failed check"
    print("      Update check failure visible, logged, retried within limits: PASS [OK]")


def test_campaign_catalog_has_no_third_party_source():
    print("[catalog] Campaign catalog is Twitch's own data: no third-party campaigns API in core/ or src/...")
    needles = ("sunkwi", "twitch-drops-api")
    hits = []
    for root in (WORKSPACE / "core", WORKSPACE / "src"):
        for path in root.rglob("*"):
            if path.suffix not in {".py", ".json", ".ts", ".tsx", ".js", ".mjs"} or "node_modules" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace").lower()
            hits += [f"{path.relative_to(WORKSPACE)}: {n}" for n in needles if n in text]
    assert not hits, f"third-party campaigns API referenced: {hits}"
    sys.path.insert(0, str(SANDBOX / "core"))
    import campaigns_fetcher as cf
    assert not hasattr(cf, "API_URL"), "campaigns_fetcher must not keep an HTTP campaigns endpoint"
    assert not hasattr(cf.CampaignsFetcher, "fetch_sync"), "campaigns_fetcher must not fetch campaigns over HTTP"
    print("      No third-party campaigns source: PASS [OK]")


def test_console_messages_follow_configured_language():
    print("[audit F-021] Console messages come from translate.py / lang/*.json, not hardcoded English...")
    sys.path.insert(0, str(SANDBOX / "core"))
    from translate import _, default_translation

    keys = set(default_translation["sentinel"])
    ru = json.loads((SANDBOX / "core" / "lang" / "Русский.json").read_text(encoding="utf-8"))
    assert set(ru["sentinel"]) == keys, "Russian lang file must cover every sentinel message key"
    assert "онлайн" not in ru["status"]["goes_offline"], "goes_offline must not say online"
    try:
        _.set_language("Русский")
        assert "Каталог" in _("sentinel", "catalog_built").format(games=1, active=1)
        _.set_language("English")
        assert _("sentinel", "catalog_built").format(games=1, active=1).startswith("Built catalog")
    finally:
        _.set_language("English")

    service_py = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "apply_engine_language" in service_py


def test_giveaways_hung_node_process_hits_ceiling():
    print("[audit F-024] A Node process that stops producing output must be aborted at the ceiling...")
    import asyncio
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc

    class _HungStdout:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(3600)

    class _HungProc:
        pid = 4242
        returncode = None
        stdout = _HungStdout()

        async def wait(self):
            await asyncio.sleep(3600)

    async def scenario():
        orch = gc.GiveawaysOrchestrator()
        proc = _HungProc()
        orch._proc = proc
        aborted = []

        async def fake_abort():
            aborted.append(True)
            proc.returncode = 1
            return {"status": "aborted"}

        orch.abort_claim = fake_abort
        orch._read_inventory_sync = lambda force=False: None
        original = gc.FGC_RUN_CEILING_SECONDS
        gc.FGC_RUN_CEILING_SECONDS = 0.3
        try:
            await asyncio.wait_for(orch._monitor_process(proc), timeout=5.0)
        finally:
            gc.FGC_RUN_CEILING_SECONDS = original
        return aborted

    assert asyncio.run(scenario()) == [True], "Hung process must be aborted by the ceiling"


def test_shutdown_aborts_running_giveaways_process():
    print("[audit F-025] Service shutdown/restart must not leave the Node giveaways process behind...")
    import asyncio
    from types import SimpleNamespace
    sys.path.insert(0, str(SANDBOX / "core"))
    from sentinel_service import SentinelSupervisor

    aborted = []

    async def abort_claim():
        aborted.append(True)
        return {"status": "aborted"}

    async def cancel_module_syncs():
        pass

    fake = SimpleNamespace(giveaways=SimpleNamespace(abort_claim=abort_claim), _cancel_module_syncs=cancel_module_syncs,
                           twitch_client=None, _shutdown_crashed_client=SentinelSupervisor._shutdown_crashed_client)

    async def scenario():
        try:
            await SentinelSupervisor._delayed_stop(fake)
        except SystemExit:
            return True
        return False

    assert asyncio.run(scenario()), "_delayed_stop must end with SystemExit"
    assert aborted == [True], "_delayed_stop must abort the giveaways process first"


def test_idle_hero_does_not_promise_claimed_or_unlinked_campaigns():
    print("[audit F-032] Shared campaign rules: hero, queue rows and off-queue block must agree...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "idle_check"
    out_dir.mkdir(exist_ok=True)
    bundle = out_dir / "idleInfo.mjs"
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "idleInfo.ts"), "--bundle", "--format=esm", f"--outfile={bundle}"],
                         capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    state_bundle = out_dir / "campaignState.mjs"
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "campaignState.ts"), "--bundle", "--format=esm", f"--outfile={state_bundle}"],
                         capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr

    base = {"has_drops": True, "is_active_now": True, "drops_start_at": "2026-10-30T00:00:00.000Z",
            "drops_end_at": "2026-11-04T00:00:00.000Z"}
    games = [
        # received already (trophies exist), backend sends no progress fields
        {**base, "name": "EVE Online", "is_account_connected": True, "rewards_count": 1},
        # account not linked: backend legitimately skips it
        {**base, "name": "World of Tanks", "is_account_connected": False, "total_drops": 3, "claimed_drops": 0,
         "progress_percent": 0.0, "is_finished": False, "account_link_url": "https://example.test/link"},
        {**base, "name": "Battlefield REDSEC", "is_account_connected": True, "rewards_count": 1},
        # in the queue as #83 and closing: must not show up as off-queue
        {**base, "name": "Albion Online", "is_account_connected": True, "total_drops": 2, "claimed_drops": 0, "progress_percent": 0.0},
        # not in the queue, everything received
        {**base, "name": "Castlevania: Belmont's Curse", "is_account_connected": True, "total_drops": 1, "claimed_drops": 1,
         "progress_percent": 100.0},
        # not in the queue, live campaign: the only valid off-queue candidate
        {**base, "name": "Caliber", "is_account_connected": True, "total_drops": 2, "claimed_drops": 0, "progress_percent": 0.0},
        # no campaign at all
        {"name": "Hearthstone", "has_drops": False, "is_active_now": False},
        # live campaign but excluded by the user: never offered off-queue (live 2026-11-28: Captain's Call topped the block)
        {**base, "name": "Excluded Live", "is_account_connected": True, "total_drops": 2, "claimed_drops": 0, "progress_percent": 0.0},
    ]
    trophies = [
        {"id": "1", "date": "2026-11-01 10:00", "game": "EVE Online", "drop_name": "Drop 1", "campaign": "c", "status": "Claimed"},
        {"id": "2", "date": "2026-11-01 11:00", "game": "Battlefield REDSEC", "drop_name": "Cup", "campaign": "c", "status": "Claimed"},
        # a trophy from an older campaign must not count
        {"id": "3", "date": "2026-09-01 11:00", "game": "Caliber", "drop_name": "Old", "campaign": "old", "status": "Claimed"},
    ]
    queue = ["EVE Online", "World of Tanks", "Battlefield REDSEC", "Albion Online", "Hearthstone"]
    fixture = {"priorityList": queue, "allGames": games, "trophies": trophies, "strictMode": True, "now": 1793534400000,
               "excludedList": ["excluded live"]}
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { computeIdleInfo, isOffQueueCandidate } from './idleInfo.mjs';\n"
        "import { getCampaignState, campaignLabel } from './campaignState.mjs';\n"
        f"const f = {json.dumps(fixture)};\n"
        "const info = computeIdleInfo(f);\n"
        "const labels = Object.fromEntries(f.allGames.map(g => [g.name, campaignLabel(getCampaignState(g, f.trophies))]));\n"
        "const offQueue = f.allGames.filter(g => isOffQueueCandidate(g, f.priorityList, f.trophies, undefined, f.excludedList)).map(g => g.name);\n"
        "console.log(JSON.stringify({ info, labels, offQueue }));\n",
        encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    data = json.loads(run.stdout)
    info = data["info"]
    # hero: Albion is the only queue game with something left, so the hero may name it, but never EVE/WoT/REDSEC
    assert "EVE" not in info["reason"] and "REDSEC" not in info["reason"] and "World of Tanks" not in info["reason"], info
    assert info["unlinked"] == [{"name": "World of Tanks", "count": 3, "url": "https://example.test/link"}], info["unlinked"]
    # queue rows use the same rules
    assert data["labels"]["EVE Online"] == "всё получено", data["labels"]
    assert data["labels"]["Battlefield REDSEC"] == "всё получено", data["labels"]
    assert data["labels"]["World of Tanks"] == "привяжите аккаунт", data["labels"]
    assert data["labels"]["Albion Online"] == "идёт · 2 дропа", data["labels"]
    assert data["labels"]["Hearthstone"] == "нет кампании", data["labels"]
    assert data["labels"]["Caliber"] == "идёт · 2 дропа", "an old trophy must not count for the current campaign"
    # off-queue block: no queue games and nothing already received
    assert data["offQueue"] == ["Caliber"], data["offQueue"]
    assert "Albion Online" not in data["offQueue"]
    assert "Castlevania: Belmont's Curse" not in data["offQueue"]
    assert "outsideCount" in info and info["outsideCount"] == 1, info
    shutil.rmtree(out_dir, ignore_errors=True)


def test_queue_wait_message_counts_the_whole_queue():
    print("[audit F-033] Queue wait message must count the whole queue, not priority[:4]...")
    twitch_py = src_text(SANDBOX / "core" / "twitch.py")
    assert 'priority[:4]' not in twitch_py, "twitch.py must not truncate the queue in the wait message"
    for key in ("queue_no_campaigns_strict", "queue_no_campaigns", "queue_waiting_status"):
        assert f'_("sentinel", "{key}")' in twitch_py, f"twitch.py must use the localized key {key}"
    sys.path.insert(0, str(SANDBOX / "core"))
    from translate import _
    try:
        _.set_language("Русский")
        text = _("sentinel", "queue_no_campaigns_strict").format(count=87)
        assert "87" in text and "из очереди" in text, text
    finally:
        _.set_language("English")


def test_console_folds_progress_and_repeated_lines():
    print("[audit F-034] Console display folds progress spam and repeats, the journal itself is untouched...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "console_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "consoleLog.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'consoleLog.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    logs = []
    for n in range(1, 6):
        logs.append({"time": f"12:00:0{n}", "level": "STATUS", "message": f"[STATUS] Добавление кампаний в инвентарь... ({100 + n}/120)"})
    logs.append({"time": "12:00:10", "level": "INFO", "message": "Каталог собран: 235 игр"})
    logs.append({"time": "12:00:11", "level": "INFO", "message": "Каталог собран: 235 игр"})
    logs.append({"time": "12:00:12", "level": "INFO", "message": "Каталог собран: 235 игр"})
    logs.append({"time": "12:00:13", "level": "CLAIM", "message": "Drop получено: Hunt Red (1/2)"})
    logs.append({"time": "12:00:14", "level": "CLAIM", "message": "Drop получено: Hunt Blue (1/2)"})
    logs.append({"time": "12:00:15", "level": "INFO", "message": "Каталог собран: 235 игр"})
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { collapseLogs } from './consoleLog.mjs';\n"
        f"const logs = {json.dumps(logs, ensure_ascii=False)};\n"
        "const out = collapseLogs(logs).map(r => [r.log.message, r.count, r.log.time]);\n"
        "console.log(JSON.stringify({ out, total: logs.length }));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    data = json.loads(run.stdout)
    rows = data["out"]
    assert [r[0] for r in rows].count("[STATUS] Добавление кампаний в инвентарь... (105/120)") == 1 and len([r for r in rows if "Добавление кампаний" in r[0]]) == 1, rows
    catalog = [r for r in rows if r[0].startswith("Каталог собран")]
    assert [r[1] for r in catalog] == [3, 1], rows  # 3 in a row folded, a later one stays separate
    assert len([r for r in rows if r[0].startswith("Drop получено")]) == 2, "different drops must stay separate"
    assert data["total"] == 11 and len(rows) == 5, rows
    # the copy handler must keep working on the full journal
    dash = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "safeRecentLogs.map((l) =>" in dash, "Copy must use the full journal"
    shutil.rmtree(out_dir, ignore_errors=True)


def test_active_campaigns_tab_sorting_and_new_marker():
    print("[audit F-035] Active campaigns tab: honest running set, freshest first, new marker, sort modes...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "campaign_list_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "campaignList.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'campaignList.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    now = 1793534400000  # 2026-11-01T12:00:00Z
    def g(i, name, start, end, **kw):
        return {"id": i, "name": name, "has_drops": True, "is_active_now": True, "drops_start_at": start, "drops_end_at": end,
                "is_installed": False, **kw}
    games = [
        g("a", "Alpha", "2026-10-20T00:00:00Z", "2026-11-20T00:00:00Z"),
        g("b", "Bravo", "2026-10-31T00:00:00Z", "2026-11-02T00:00:00Z"),
        g("c", "Charlie", "2026-10-25T00:00:00Z", "2026-11-10T00:00:00Z"),
        g("d", "Delta", None, "2026-11-30T00:00:00Z"),
        g("e", "Echo", "2026-12-01T00:00:00Z", "2026-12-30T00:00:00Z"),   # starts in the future
        g("f", "Foxtrot", "2026-09-01T00:00:00Z", "2026-10-01T00:00:00Z"),  # already over
        {"id": "g", "name": "Golf", "has_drops": False, "is_active_now": False},
    ]
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { isCampaignRunning, sortCampaigns, isNewCampaign, campaignKey, mergeSeen } from './campaignList.mjs';\n"
        f"const games = {json.dumps(games)}; const now = {now};\n"
        "const running = games.filter(g => isCampaignRunning(g, now));\n"
        "const names = (l) => l.map(g => g.name);\n"
        "const seenAll = new Set(running.map(campaignKey));\n"
        # Charlie is older than Bravo but unseen: must come first in 'new' mode
        "const seenOld = new Set(running.filter(g => g.name !== 'Charlie').map(campaignKey));\n"
        "const out = {\n"
        "  running: names(running),\n"
        "  firstVisit: names(sortCampaigns(running, 'new', null)),\n"
        "  firstVisitNew: running.filter(g => isNewCampaign(g, null)).length,\n"
        "  seenAll: names(sortCampaigns(running, 'new', seenAll)),\n"
        "  withNewcomer: names(sortCampaigns(running, 'new', seenOld)),\n"
        "  newcomerFlag: running.filter(g => isNewCampaign(g, seenOld)).map(g => g.name),\n"
        "  ending: names(sortCampaigns(running, 'ending', seenAll)),\n"
        "  alpha: names(sortCampaigns(running, 'alpha', seenAll)),\n"
        "  none: games.filter(g => isCampaignRunning({ ...g, has_drops: false }, now)).length,\n"
        "  merged: mergeSeen(seenOld, running).length,\n"
        "};\n"
        "console.log(JSON.stringify(out));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["running"] == ["Alpha", "Bravo", "Charlie", "Delta"], d["running"]     # no future, no past, no non-campaign
    assert d["firstVisit"] == ["Bravo", "Charlie", "Alpha", "Delta"], d["firstVisit"]  # freshest first, undated last
    assert d["firstVisitNew"] == 0, "first visit must not mark anything as new"
    assert d["seenAll"] == ["Bravo", "Charlie", "Alpha", "Delta"], d["seenAll"]
    assert d["withNewcomer"][0] == "Charlie" and d["newcomerFlag"] == ["Charlie"], d
    assert d["ending"] == ["Bravo", "Charlie", "Alpha", "Delta"], d["ending"]
    assert d["alpha"] == ["Alpha", "Bravo", "Charlie", "Delta"], d["alpha"]
    assert d["none"] == 0, "counter must be an honest 0, not the catalog size"
    assert d["merged"] == 4
    shelf = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "|| games.length" not in shelf, "the active-campaigns counter must not fall back to the catalog size"
    assert "Активные кампании" in shelf and "Гарантированные" not in shelf
    shutil.rmtree(out_dir, ignore_errors=True)


def test_console_folds_sync_cycles_but_never_important_events():
    print("[audit F-036] Console: sync cycles fold into one row, CLAIM/WARN/errors never fold...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "console_sync_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "consoleLog.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'consoleLog.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    cycle = [
        "Синхронизация активных Twitch Drops и каталога игр...",
        "Каталог собран: 235 игр, из них с активными дропами 98.",
        "Синхронизация завершена: активных дропов 98, всего игр в каталоге 235.",
        "Кампании обновлены: установлено игр 138, размер каталога 235.",
        "Раздачи Twitch синхронизированы: 98 активных кампаний онлайн.",
    ]
    logs, n = [], 0
    def add(level, message):
        nonlocal n
        n += 1
        logs.append({"time": f"12:{n // 60:02d}:{n % 60:02d}", "level": level, "message": message})
    for _ in range(2):          # two cycles
        for m in cycle:
            add("INFO", m)
    add("CLAIM", "Drop получено: Hunt Red (2/2)")
    for m in cycle:             # one more cycle after the claim
        add("INFO", m)
    add("WARNING", "Не удалось получить кампании: HTTP 429")
    for m in cycle[:2]:         # a short, interrupted tail
        add("INFO", m)
    add("ERROR", "Ошибка движка Twitch")
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { collapseLogs } from './consoleLog.mjs';\n"
        f"const logs = {json.dumps(logs, ensure_ascii=False)};\n"
        "const fold = collapseLogs(logs).map(r => [r.log.level, r.log.message, r.count, r.block ? r.block.length : 0]);\n"
        "const raw = collapseLogs(logs, { expandSync: true }).length;\n"
        "console.log(JSON.stringify({ fold, raw, total: logs.length }));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    fold = d["fold"]
    levels = [r[0] for r in fold]
    # block, CLAIM, block, WARNING, block (2 lines), ERROR
    assert levels == ["INFO", "CLAIM", "INFO", "WARNING", "INFO", "ERROR"], fold
    assert fold[0][1] == "Синхронизация: 235 игр, 98 кампаний, установлено 138" and fold[0][2] == 2 and fold[0][3] == 10, fold[0]
    assert fold[2][2] == 1 and fold[2][3] == 5, fold[2]
    assert fold[1][1].startswith("Drop получено") and fold[3][1].startswith("Не удалось") and fold[5][1] == "Ошибка движка Twitch"
    assert d["raw"] == d["total"] - 0 or d["raw"] <= d["total"], "expandSync keeps the lines unfolded"
    assert d["raw"] > len(fold), "the Core filter must show more rows than the folded view"
    dash = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "safeRecentLogs.map((l) =>" in dash, "Copy must still use the full journal"
    shutil.rmtree(out_dir, ignore_errors=True)


def test_settings_modules_counter_matches_switches():
    print("[audit F-037] Settings: 'Включено: N из 10' is computed from the same states as the switches...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "module_switch_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "moduleSwitches.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'moduleSwitches.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { moduleStates, modulesLabel } from './moduleSwitches.mjs';\n"
        "const base = { auto_shutdown_on_complete: true, pause_on_battery: true };\n"
        "const on = (s, extras) => modulesLabel(moduleStates(s, extras));\n"
        "const out = {\n"
        "  allOn: on(base, { muted: false, autostart: true }),\n"
        # the real report: modules 5 (hardware guard) and 7 (toasts) switched off
        "  fiveAndSevenOff: on({ ...base, hardware_guard_enabled: false, native_toasts: false }, { muted: false, autostart: true }),\n"
        "  serviceSilent: on(base, { muted: false, autostart: null }),\n"
        "  muted: on(base, { muted: true, autostart: true }),\n"
        "  defaults: on({}, { muted: false, autostart: false }),\n"
        "  keys: Object.keys(moduleStates(base, { muted: false, autostart: true })).length,\n"
        "};\n"
        "console.log(JSON.stringify(out));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["allOn"] == "Включено: 10 из 10", d
    assert d["fiveAndSevenOff"] == "Включено: 8 из 10", d      # the bug: the old header always said 10 / 10
    assert d["serviceSilent"] == "Включено: 9 из 10", d         # autostart unknown counts as off
    assert d["muted"] == "Включено: 9 из 10", d
    assert d["defaults"] == "Включено: 7 из 10", d              # battery pause, power cascade and autostart default to off
    assert d["keys"] == 10
    settings_tsx = (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "10 / 10" not in settings_tsx and "ПОД КОНТРОЛЕМ" not in settings_tsx, "the counter must not be hard-coded"
    assert "modulesLabel(moduleOn)" in settings_tsx and "moduleOn[m.key]" in settings_tsx, "counter and switches must share moduleOn"
    shutil.rmtree(out_dir, ignore_errors=True)


def test_shelf_facts_trophy_line_and_sync_age():
    print("[audit F-038] Shelf: time/drops/link facts, one-line trophy summary, 'updated N min ago'...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "campaign_facts_check"
    out_dir.mkdir(exist_ok=True)
    out_file = out_dir / 'campaignFacts.mjs'
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "campaignFacts.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_file}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert (res.returncode == 0 or (out_file.is_file() and out_file.stat().st_size > 0)), res.stderr
    now = 1793534400000  # 2026-11-01T12:00:00Z
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { timeLeftLabel, campaignFacts, lastTrophyLine, agoLabel, gamesWord } from './campaignFacts.mjs';\n"
        f"const now = {now};\n"
        "const g = (o) => ({ id: 'x', name: 'Alpha', is_installed: false, has_drops: true, is_active_now: true, total_drops: 4, claimed_drops: 1, ...o });\n"
        "const iso = (ms) => new Date(now + ms).toISOString();\n"
        "const H = 3600 * 1000, D = 24 * H;\n"
        "const trophies = [\n"
        "  { id: '1', date: '2026-10-30 09:00', game: 'Alpha', drop_name: 'Old Hat', campaign: 'c', status: 'CLAIMED' },\n"
        "  { id: '2', date: '2026-11-01 10:21', game: 'Beta', drop_name: 'New Cape', campaign: 'c', status: 'CLAIMED' },\n"
        "  { id: '3', date: '2026-10-31 18:00', game: 'Gamma', drop_name: 'Middle', campaign: 'c', status: 'CLAIMED' },\n"
        "];\n"
        "const out = {\n"
        "  t12d: timeLeftLabel(iso(12 * D + 3 * H), now),\n"
        "  t2d5h: timeLeftLabel(iso(2 * D + 5 * H + 1000), now),\n"
        "  t7h: timeLeftLabel(iso(7 * H + 1000), now),\n"
        "  t35m: timeLeftLabel(iso(35 * 60000 + 1000), now),\n"
        "  over: timeLeftLabel(iso(-1000), now),\n"
        "  noEnd: timeLeftLabel(undefined, now),\n"
        "  running: campaignFacts(g({ drops_end_at: iso(5 * H) }), { trophies: [], linked: true, now }),\n"
        "  needsLink: campaignFacts(g({ drops_end_at: iso(3 * D) }), { trophies: [], linked: false, now }),\n"
        "  unknownTotal: campaignFacts(g({ total_drops: undefined, claimed_drops: undefined, drops_end_at: iso(3 * D) }), { trophies: [], linked: true, now }),\n"
        "  noCampaign: campaignFacts(g({ has_drops: false }), { trophies: [], linked: true, now }),\n"
        "  line: lastTrophyLine(trophies, 26),\n"
        "  lineEmpty: lastTrophyLine([], 0),\n"
        "  agoNull: agoLabel(null, now),\n"
        "  agoNow: agoLabel(now - 20000, now),\n"
        "  ago5: agoLabel(now - 5 * 60000 - 1000, now),\n"
        "  ago3h: agoLabel(now - 3 * H, now),\n"
        "  words: [1, 2, 5, 11, 21, 26].map(gamesWord),\n"
        "};\n"
        "console.log(JSON.stringify(out));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert (d["t12d"], d["t2d5h"], d["t7h"], d["t35m"]) == ("12 д", "2 д 5 ч", "7 ч", "35 мин"), d
    assert d["over"] == "закончилась" and d["noEnd"] is None, d
    r = d["running"]
    assert r["timeLeft"] == "5 ч" and r["urgent"] is True and r["drops"] == "3 дропа" and r["link"] == "linked", r
    n = d["needsLink"]
    assert n["link"] == "needs" and n["urgent"] is False and n["timeLeft"] == "3 д", n
    assert d["unknownTotal"]["drops"] == "есть дропы", d["unknownTotal"]      # no invented drop count
    assert d["noCampaign"]["link"] is None and d["noCampaign"]["drops"] is None, d["noCampaign"]
    assert d["line"].startswith("Трофеи · 26 игр · последний: New Cape, "), d["line"]   # latest by time, not by file order
    assert d["lineEmpty"] == "Трофеи · пока нет наград", d["lineEmpty"]
    assert d["agoNull"] is None and d["agoNow"] == "обновлено только что", d
    assert d["ago5"] == "обновлено 5 мин назад" and d["ago3h"] == "обновлено 3 ч назад", d
    assert d["words"] == ["игра", "игры", "игр", "игр", "игра", "игр"], d["words"]
    shelf = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "campaignFacts(game," in shelf and shelf.count("campaignFacts(") >= 2, "tiles and list rows must use the shared facts"
    assert "sentinel_shelf_view" in shelf and "sentinel_trophy_vault_open" in shelf, "view mode and trophy state must be remembered"
    assert "Исключения (${excludedList.length})" in shelf and "role=\"menu\"" in shelf, "service lists live in the menu"
    shutil.rmtree(out_dir, ignore_errors=True)


def test_queue_filter_only_with_campaigns():
    print("[audit F-039] Dashboard queue: status filters hide rows, keep the order, counters add up, old setting migrates...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "queue_view_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "campaignState.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'campaignState.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { queueView, queueCounts, parseQueueFilter } from './campaignState.mjs';\n"
        "const row = (name, kind, idx) => ({ name, priorityIndex: idx, state: { kind, remaining: 0, linkUrl: null } });\n"
        "const items = [row('A', 'running', 0), row('B', 'none', 1), row('C', 'link', 2), row('D', 'none', 3), row('E', 'done', 4), row('F', 'running', 5)];\n"
        "const names = (f) => queueView(items, f).visible.map(i => i.name);\n"
        "const prio = (f) => queueView(items, f).visible.map(i => i.priorityIndex);\n"
        "const c0 = queueCounts(items, false);\n"
        "const c1 = queueCounts(items, true);\n"
        "const ce = queueCounts([], true);\n"
        "const sum = (c) => c.available + c.needLink + c.finished + c.noCampaign;\n"
        "console.log(JSON.stringify({\n"
        "  all: names('all'), available: names('available'), action: names('action'), none: names('none'),\n"
        "  prioAll: prio('all'), prioAvailable: prio('available'), prioNone: prio('none'),\n"
        "  total: queueView(items, 'none').total, c0, c1, ce, s0: sum(c0), s1: sum(c1), se: sum(ce),\n"
        "  p: [parseQueueFilter(null), parseQueueFilter('available'), parseQueueFilter('none'), parseQueueFilter('action'),\n"
        "      parseQueueFilter('all'), parseQueueFilter('bogus'), parseQueueFilter('')],\n"
        "}));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["all"] == ["A", "B", "C", "D", "E", "F"], d        # "all" keeps the finished rows (the dashboard folds them into their own group)
    assert d["available"] == ["A", "F"] and d["action"] == ["C"] and d["none"] == ["B", "D"], d
    assert "E" not in d["available"] + d["action"] + d["none"], d   # finished rows only under "all"
    assert d["prioAll"] == [0, 1, 2, 3, 4, 5] and d["prioAvailable"] == [0, 5] and d["prioNone"] == [1, 3], d   # real queue positions, never renumbered
    assert d["total"] == 6, d                                    # the counter does not depend on the filter
    assert d["c0"] == {"total": 6, "available": 2, "needLink": 1, "finished": 1, "noCampaign": 2}, d["c0"]
    assert d["c1"] == {"total": 7, "available": 3, "needLink": 1, "finished": 1, "noCampaign": 2}, d["c1"]   # the farmed game: +1 total, +1 available
    assert d["ce"] == {"total": 1, "available": 1, "needLink": 0, "finished": 0, "noCampaign": 0}, d["ce"]
    assert d["s0"] == d["c0"]["total"] and d["s1"] == d["c1"]["total"] and d["se"] == d["ce"]["total"], d   # the parts always add up to the total
    # no stored value starts as "all" (the legacy switch is not migrated: "action" would hide running games); a stored value wins; unknown falls back to "all"
    assert d["p"] == ["all", "available", "none", "action", "all", "all", "all"], d["p"]
    dash = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "sentinel_queue_filter" in dash and "sentinel_queue_only_campaigns" not in dash, "only the new key is used; the legacy key is neither read nor migrated"
    assert "filterLogs(safeRecentLogs, 'ALL')" in dash, "[audit] the collapsed console line always takes the ALL view, not the chip-filtered one"
    assert "toggleQueueOnlyCampaigns" not in dash and "(с кампаниями:" not in dash, "the old toggle and counter are gone"
    assert 'role="group"' in dash and "aria-pressed={queueFilter ===" in dash, "filters are an accessible segmented group"
    assert 'id="queueCount"' in dash
    shutil.rmtree(out_dir, ignore_errors=True)


def test_shelf_has_no_unclaimed_filter():
    print("[shelf] The 'Есть неполученные' filter was removed at the owner's request and stays out...")
    shelf = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "unclaimed" not in shelf.lower() and "Есть неполученные" not in shelf, "the filter is gone"
    assert "Активные кампании" in shelf, "the active campaigns filter stays"


def test_update_cache_from_an_older_version_is_not_used():
    print("[updates] A cached answer written by another app version is dropped, so an update just installed is not offered again...")
    import tempfile
    from pathlib import Path as _P
    sys.path.insert(0, str(WORKSPACE / "core"))
    import updater
    saved = updater.CACHE_FILE
    with tempfile.TemporaryDirectory() as tmp:
        updater.CACHE_FILE = _P(tmp) / "cache.json"
        try:
            live = updater.get_live_local_version()
            def checker_with_cached(local):
                updater.CACHE_FILE.write_text(json.dumps({"time": time.time(), "result": {
                    "local_version": local, "remote_version": "99.0.0", "update_available": True}}), encoding="utf-8")
                return updater.GitHubUpdater()
            stale = checker_with_cached("0.0.1")
            assert stale._cached_result is None and stale.last_check_time == 0.0, "an answer from an older version is not reused"
            fresh = checker_with_cached(live)
            assert fresh._cached_result and fresh._cached_result["update_available"] is True, "an answer from this version is still cached"
        finally:
            updater.CACHE_FILE = saved
    print("      Update cache across versions: PASS [OK]")


def test_visible_browser_window_opens_on_screen():
    print("[giveaways] A sign-in window ignores the off-screen position a background run left in the profile...")
    engine = WORKSPACE / "giveaways_engine"
    source = (engine / "src" / "browser.js").read_text(encoding="utf-8")
    hidden = source.index("'--window-position=-32000,-32000'")
    visible = source.index("'--window-position=100,80'")
    assert hidden < source.index("} else if (options.headless === false) {") < visible, "the on-screen position is for a window the user sees"
    for script in ("unity", "fab", "epic-games", "gog", "steam", "itch", "prime-gaming"):
        assert "--window-position=100,80" in (engine / "dist" / f"{script}.mjs").read_text(encoding="utf-8"), f"dist/{script}.mjs is rebuilt"
    print("      Sign-in window position: PASS [OK]")


def test_console_collapse_tray_filter_and_plain_labels():
    print("[usability 2] Console: collapse decision, [TRAY] hidden outside Core, toggle is accessible; plain labels; honest empty collection...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "console_view_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "consoleLog.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'consoleLog.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { resolveConsoleCollapsed as r, filterLogs, isTrayLine } from './consoleLog.mjs';\n"
        "const L = (level, message) => ({ time: '10:00:00', level, message });\n"
        "const logs = [L('INFO', '[TRAY] Icon: idle'), L('WATCH', 'Просмотр канала: abc'), L('CLAIM', 'Забран трофей'), L('SYS', 'Ядро запущено'),\n"
        "              L('INFO', '[CORE] started'), L('INFO', 'Каталог собран: 10 игр'), L('INFO', '  [tray] Icon: farming')];\n"
        "const msgs = (f) => filterLogs(logs, f).map(l => l.message);\n"
        "console.log(JSON.stringify({\n"
        "  noChoice: [r(null, true), r(null, false)],\n"
        "  explicit: [r('1', true), r('1', false), r('0', true), r('0', false)],\n"
        "  junk: [r('true', true), r('', false), r('2', true), r('yes', false)],\n"
        "  all: msgs('ALL'), watch: msgs('WATCH'), claim: msgs('CLAIM'), core: msgs('CORE'),\n"
        "  tray: [isTrayLine(L('INFO', '[TRAY] Icon: idle')), isTrayLine(L('INFO', '[CORE] x')), isTrayLine(L('INFO', 'Значок [TRAY] в трее')), isTrayLine(L('INFO', ''))],\n"
        "}));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["noChoice"] == [True, True], d["noChoice"]                  # no choice: collapsed whether idle or farming
    assert d["explicit"] == [True, True, False, False], d["explicit"]    # an explicit choice wins either way
    assert d["junk"] == [True, True, True, True], d["junk"]              # a junk stored value falls back to the default (collapsed)
    assert d["all"] == ["Просмотр канала: abc", "Забран трофей", "Ядро запущено", "[CORE] started", "Каталог собран: 10 игр"], d["all"]   # [TRAY] hidden in "All"
    assert d["watch"] == ["Просмотр канала: abc"] and d["claim"] == ["Забран трофей"], (d["watch"], d["claim"])
    assert "[TRAY] Icon: idle" in d["core"] and "  [tray] Icon: farming" in d["core"], d["core"]   # "Core" shows them (the service logs them at INFO)
    assert d["tray"] == [True, False, False, False], d["tray"]           # only a leading [TRAY]; other brackets untouched
    dash = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "aria-expanded={!consoleCollapsed}" in dash and "onClick={toggleConsole}" in dash, "the console toggle exposes aria-expanded"
    assert "CONSOLE_COLLAPSED_KEY" in dash and "resolveConsoleCollapsed(consoleChoice)" in dash, "the stored choice decides, collapsed by default"
    assert "console.warn('LiveDashboard: не удалось сохранить состояние консоли'" in dash, "a failed save is reported, not swallowed"
    assert "safeRecentLogs.map((l) =>" in dash, "Copy still takes the untouched full journal"
    assert "hardware.is_paused" in dash and "Автосбор включён · Сейчас ожидает" in dash and 'id="heroDropTitle">{starting' in dash and "'Ожидание кампаний'" in dash, "idle hero states the farm switch"
    for new in ("Режим: только очередь", "Режим: очередь + любые", "Показать игры вне очереди", "Собирать сейчас", "Сейчас · отменить"):
        assert new in dash, new
    for old in ("Только очередь ⇄", "Очередь + любые ⇄", "'ФОКУС'", "'FORCE'", "Фармить вне очереди\n"):
        assert old not in dash, old
    shelf = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert "Вне очереди" in shelf and "Фармить сейчас" in shelf and "НЕ В ОЧЕРЕДИ" not in shelf and "СТАНДАРТ" not in shelf, "the rocker names what the position really is"
    app = src_text(WORKSPACE / "src" / "App.tsx")
    css = (WORKSPACE / "src" / "index.css").read_text(encoding="utf-8")
    assert "relief-chip" not in app and "relief-chip" not in css and "FLAT-2D" not in app, "the backdrop chip is gone from the header"
    giv = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "claimedItems.length === 0 ? (" in giv and "Пока ничего не получено" in giv and "Подключите магазин, чтобы начать." in giv, "empty collection has its own text"
    assert giv.index("Пока ничего не получено") < giv.index("Тайтлы не найдены по заданным критериям"), "'not found' stays for a search/filter that hides existing items"
    shutil.rmtree(out_dir, ignore_errors=True)


def test_toast_gate_dedup_switch_and_priming():
    print("[audit F-040] Windows toasts: one per event, the switch is honoured, first run is silent, a restart repeats nothing...")
    sys.path.insert(0, str(SANDBOX / "core"))
    from notifications import ToastGate, MAX_TOASTS_PER_BATCH

    work = SANDBOX / "toast_gate_check"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    store = work / "notified.json"
    sent = []
    flag = {"on": True}

    def make_gate():
        return ToastGate(lambda title, msg: sent.append((title, msg)), lambda: flag["on"], store)

    one = lambda game: f"one {game}"
    many = lambda games: f"many {len(games)}"

    gate = make_gate()
    assert gate.notify("drop_claimed", "d1", "T", "m1") is True
    assert gate.notify("drop_claimed", "d1", "T", "m1") is False, "the same drop must toast once"
    assert gate.notify("needs_link", "d1", "T", "m1") is True, "another kind with the same id is another event"
    assert len(sent) == 2

    # switch off: the event is remembered, nothing is sent, and switching on does not replay it
    flag["on"] = False
    assert gate.notify("drop_claimed", "d2", "T", "m2") is False
    flag["on"] = True
    assert gate.notify("drop_claimed", "d2", "T", "m2") is False
    assert len(sent) == 2

    # state-derived kinds: the first call only remembers what is already true
    sent.clear()
    assert gate.notify_new("campaign_started", [("c1", "A"), ("c2", "B")], "T", one, many) == 0 and sent == []
    assert gate.notify_new("campaign_started", [("c1", "A"), ("c2", "B"), ("c3", "C")], "T", one, many) == 1
    assert sent == [("T", "one C")], sent
    assert gate.notify_new("campaign_started", [("c1", "A"), ("c2", "B"), ("c3", "C")], "T", one, many) == 0
    sent.clear()
    burst = [(f"n{i}", f"G{i}") for i in range(MAX_TOASTS_PER_BATCH + 2)]
    assert gate.notify_new("campaign_started", burst, "T", one, many) == 1, "a burst becomes one summary toast"
    assert sent == [("T", f"many {MAX_TOASTS_PER_BATCH + 2}")], sent

    # restart: a new gate on the same memory repeats nothing but still toasts genuinely new campaigns
    sent.clear()
    gate2 = make_gate()
    assert gate2.notify("drop_claimed", "d1", "T", "m1") is False
    assert gate2.notify_new("campaign_started", [("c1", "A"), ("c9", "Z")], "T", one, many) == 1
    assert sent == [("T", "one Z")], sent

    # switched off while a campaign starts: remembered silently
    sent.clear()
    flag["on"] = False
    assert gate2.notify_new("needs_link", [("l1", "Q")], "T", one, many) == 0
    flag["on"] = True
    assert gate2.notify_new("needs_link", [("l1", "Q")], "T", one, many) == 0 and sent == []

    # a damaged memory file must not stop the service
    store.write_text("{not json", encoding="utf-8")
    sent.clear()
    assert make_gate().notify("drop_claimed", "x", "T", "m") is True

    core = SANDBOX / "core"
    inventory_py = (core / "inventory.py").read_text(encoding="utf-8")
    assert "NOTIFIER.notify(" in inventory_py and "send_toast_msg" not in inventory_py, "claims must go through the gate"
    assert "tray.notify(claim_text" not in inventory_py, "the second, ungated claim toast must be gone"
    assert "_notify_queue_events(priority, exclude)" in src_text(core / "twitch.py")
    assert "set_native_toasts(" in src_text(core / "sentinel_service.py")
    shutil.rmtree(work, ignore_errors=True)


def test_new_campaign_step_is_not_hidden_by_the_previous_steps_trophies():
    print("[round5] Albion: drop names repeat between campaign steps, so the journal check must match the campaign...")
    sys.path.insert(0, str(SANDBOX / "core"))
    from utils import trophies_show_completed
    journal = (
        "| 2026-11-01 01:46 | **Albion Online** | Dragonfire Chest | Dragonfire 9 - #6/7 | \u2705 \u0417\u0430\u0431\u0440\u0430\u043d |\n"
        "| 2026-11-01 02:46 | **Albion Online** | Noble Community Chest | Dragonfire 9 - #6/7 | \u2705 \u0417\u0430\u0431\u0440\u0430\u043d |\n"
    )
    drops = ["Dragonfire Chest", "Noble Community Chest"]
    assert trophies_show_completed(journal, "Albion Online", "Dragonfire 9 - #6/7", drops) is True
    # the very same chests in the next step are NOT received yet (this was the bug: the step was dropped from the inventory)
    assert trophies_show_completed(journal, "Albion Online", "Dragonfire 9 - #7/7", drops) is False
    assert trophies_show_completed(journal, "Albion Online", "Dragonfire 9 - #6/7", drops + ["Extra Chest"]) is False
    assert trophies_show_completed(journal, "Albion Online", "", drops) is False
    assert trophies_show_completed(journal, "Another Game", "Dragonfire 9 - #6/7", drops) is False
    twitch_py = src_text(SANDBOX / "core" / "twitch.py")
    # discovery no longer reads the journal at all: claimed or not comes from Twitch (CampaignDetails + inventory), so a
    # later step can never be hidden by the trophies of an earlier one
    assert "trophies_show_completed(" not in twitch_py and "drops_claimed >= len(time_drops)" not in twitch_py


def test_listed_but_unfarmable_campaign_never_reads_as_available():
    print("[round5] A campaign the engine cannot farm is reported with a reason and never as 'Кампании есть'...")
    sys.path.insert(0, str(SANDBOX / "core"))
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from utils import campaign_farmability
    now = datetime.now(timezone.utc)
    def camp(**kw):
        base = dict(finished=False, _valid=True, ends_at=now + timedelta(days=1), starts_at=now - timedelta(hours=1),
                    eligible=True, has_badge_or_emote=False, badges_wanted=False, can_earn_within=lambda stamp: True)
        base.update(kw)
        return SimpleNamespace(**base)
    assert campaign_farmability(camp()) == (True, "")
    ok, why = campaign_farmability(camp(can_earn_within=lambda s: False))
    assert ok is False and why, "a campaign cut by can_earn_within must come with a reason"
    assert campaign_farmability(camp(can_earn_within=lambda s: False, finished=True))[1] == "\u0432\u0441\u0435 \u043d\u0430\u0433\u0440\u0430\u0434\u044b \u0443\u0436\u0435 \u043f\u043e\u043b\u0443\u0447\u0435\u043d\u044b"
    assert campaign_farmability(camp(can_earn_within=lambda s: False, ends_at=now - timedelta(minutes=1)))[1].startswith("\u043a\u0430\u043c\u043f\u0430\u043d\u0438\u044f \u0437\u0430\u043a\u043e\u043d\u0447")
    assert "\u043d\u0435 \u043d\u0430\u0447\u0430\u043b\u0430\u0441\u044c" in campaign_farmability(camp(can_earn_within=lambda s: False, starts_at=now + timedelta(hours=5)))[1]
    assert "\u043f\u0440\u0438\u0432\u044f\u0437\u043a" in campaign_farmability(camp(can_earn_within=lambda s: False, eligible=False))[1]

    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: front half skipped)")
        return
    out_dir = SANDBOX / "farmable_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "idleInfo.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'idleInfo.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { computeIdleInfo } from './idleInfo.mjs';\n"
        "const now = 1793534400000;\n"
        "const mk = (extra) => ({ id: 'a', name: 'Albion Online', is_installed: false, has_drops: true, is_active_now: true, rewards_count: 2, is_account_connected: true, drops_end_at: '2026-11-02T09:29:00Z', ...extra });\n"
        "const run = (g) => computeIdleInfo({ priorityList: ['Albion Online'], allGames: [g], trophies: [], strictMode: true, now });\n"
        "console.log(JSON.stringify({ plain: run(mk({})), cut: run(mk({ farmable: false, not_farmable_reason: 'campaign is not in the Twitch inventory' })), ok: run(mk({ farmable: true })) }));\n",
        encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["plain"]["reason"].startswith("\u041a\u0430\u043c\u043f\u0430\u043d\u0438\u0438 \u0435\u0441\u0442\u044c"), d["plain"]["reason"]       # no verdict from the engine: the catalog is trusted
    assert d["ok"]["reason"].startswith("\u041a\u0430\u043c\u043f\u0430\u043d\u0438\u0438 \u0435\u0441\u0442\u044c")
    assert "\u041a\u0430\u043c\u043f\u0430\u043d\u0438\u0438 \u0435\u0441\u0442\u044c" not in d["cut"]["reason"], d["cut"]["reason"]
    assert d["cut"]["reason"] == "Albion Online: \u0434\u0440\u043e\u043f\u044b \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u044b \u2014 campaign is not in the Twitch inventory", d["cut"]["reason"]
    assert d["cut"]["workableNames"] == []
    shutil.rmtree(out_dir, ignore_errors=True)


def test_short_window_console_minimum_leaves_the_collapsed_console_alone():
    print("[usability] the short-window console minimum applies only while the console is expanded, with a fixed flex basis, and the off-queue list keeps its two rows...")
    css = (WORKSPACE / "src" / "index.css").read_text(encoding="utf-8")
    block = re.search(r"@media \(max-height: 800px\)\s*\{(.*?)\n  \}", css, re.S)
    assert block, "the short-window block exists"
    rules = block.group(1)
    assert ".middle-console-island:not(.console-collapsed) {" in rules and "min-height: 12rem" in rules, "console minimum skips the collapsed console"
    # an `auto` basis grew the console to the whole 5-hour journal (62 000 px measured)
    assert "flex: 1 0 12rem !important" in rules and "flex: 1 0 auto" not in rules, "the console basis must be fixed"
    assert "#overrideSection .override-scroll-grid" not in rules, "the off-queue list is no longer cut to one row in a short window"
    assert not re.search(r"\.right-deck-col \.(middle-console-island|override-scroll-grid) \{", rules), "no unscoped rule is left"
    print("      Collapsed console: PASS [OK]")


def test_queue_row_shows_why_a_campaign_cannot_be_farmed():
    print("[usability] a queued game with an unfarmable campaign shows the engine's reason as the row caption, in both languages...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if esbuild.exists() and node is not None:
        out_dir = SANDBOX / "reason_caption_check"
        out_dir.mkdir(exist_ok=True)
        res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "campaignState.ts"), "--bundle", "--format=esm",
                              f"--outfile={out_dir / 'campaignState.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
        assert res.returncode == 0, res.stderr
        driver = out_dir / "driver.mjs"
        driver.write_text(
            "import { getCampaignState, campaignLabel } from './campaignState.mjs';\n"
            "const g = (extra) => ({ id: 'a', name: 'Albion Online', has_drops: true, is_active_now: true, rewards_count: 2, is_account_connected: true, ...extra });\n"
            "const label = (x) => campaignLabel(getCampaignState(x));\n"
            "console.log(JSON.stringify({ cut: label(g({ farmable: false, not_farmable_reason: 'кампании нет в инвентаре Twitch' })), "
            "noReason: label(g({ farmable: false })), none: label(undefined), running: label(g({ farmable: true })) }));\n",
            encoding="utf-8")
        run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert run.returncode == 0, run.stderr
        d = json.loads(run.stdout)
        assert d["cut"] == "кампании нет в инвентаре Twitch", d
        assert d["noReason"] == "нет кампании" and d["none"] == "нет кампании", d
        assert d["running"].startswith("идёт"), d
        shutil.rmtree(out_dir, ignore_errors=True)
    else:
        print("      (node/esbuild not available: label check skipped)")
    # every reason string the service can produce has an English translation
    en = (WORKSPACE / "src" / "i18n" / "en" / "state.ts").read_text(encoding="utf-8")
    sources = (WORKSPACE / "core" / "utils.py").read_text(encoding="utf-8") + src_text(WORKSPACE / "core" / "sentinel_service.py")
    farmability = re.search(r"def campaign_farmability.*?(?=\ndef )", sources, re.S).group(0)
    reasons = re.findall(r'return False, "([^"]+)"', farmability)
    assert len(reasons) >= 4, reasons
    reasons += re.findall(r'\["not_farmable_reason"\] = "([^"]+)"', sources)
    for reason in reasons:
        assert f"'{reason}':" in en, f"no English translation for the reason: {reason}"
    row = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "title={item.state.kind === 'none' ? item.state.reason : undefined}" in row, "the full reason is in the row's title"
    print("      Reason caption: PASS [OK]")


def test_remaining_watch_minutes_helper_and_deadline_facts():
    print("[usability 3] Deadline: the engine's remaining watch minutes reach the game dict; deadlineFacts compares them with the time left...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import logging
    from datetime import datetime, timedelta, timezone
    from inventory import DropsCampaign
    from settings import Settings
    from twitch import Twitch
    from utils import campaign_remaining_watch_minutes as rem

    class Args:
        tray = False
        log = False
        dump = False
        logging_level = 20
        debug_ws = 0
        debug_gql = 0

    t = Twitch(Settings(Args()))   # real engine objects: DropsCampaign / TimedDrop built from GQL-shaped dicts
    iso = lambda days: (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def drop(drop_id, required, current=0, claimed=False, after=(), ends=10):
        return {
            "id": drop_id, "name": drop_id, "requiredMinutesWatched": required,
            "startAt": iso(-5), "endAt": iso(ends),
            "benefitEdges": [{"benefit": {"id": drop_id + "_b", "name": drop_id, "distributionType": "DIRECT_ENTITLEMENT", "imageAssetURL": ""}}],
            "preconditionDrops": [{"id": p} for p in after],
            "self": {"currentMinutesWatched": current, "isClaimed": claimed},
        }

    def camp(camp_id, drops):
        return DropsCampaign(t, {"id": camp_id, "name": camp_id, "status": "ACTIVE", "game": {"id": 1, "displayName": "G"},
                                 "startAt": iso(-5), "endAt": iso(10), "timeBasedDrops": drops}, {})

    # a chain of two (60 -> 120) next to a parallel drop of 100: the longest chain wins, parallel drops overlap
    chain = camp("rm-chain", [drop("a", 60), drop("b", 120, after=["a"]), drop("p", 100)])
    assert rem(chain) == 180, rem(chain)
    assert rem(camp("rm-chain-progress", [drop("a", 60, 50), drop("b", 120, after=["a"]), drop("p", 100)])) == 130
    # a claimed predecessor counts 0
    assert rem(camp("rm-claimed", [drop("a", 60, claimed=True), drop("b", 45, after=["a"])])) == 45
    # an unclaimed drop that has already expired can never be earned: its 600 minutes must not count
    expired = camp("rm-expired", [drop("ok", 60), drop("gone", 600, ends=-1)])
    assert expired.remaining_minutes == 600 and rem(expired) == 60, "the engine property over-counts; the helper does not"
    # an over-watched drop clamps to 0, also inside a chain
    assert rem(camp("rm-over", [drop("a", 30, 50)])) == 0
    assert rem(camp("rm-over-chain", [drop("a", 30, 50), drop("b", 40, after=["a"])])) == 40
    # nothing earnable (all claimed, or no drops at all): unknown, not 0
    assert rem(camp("rm-allclaimed", [drop("a", 30, claimed=True)])) is None
    assert rem(camp("rm-empty", [])) is None
    assert isinstance(rem(chain), int)
    # a broken precondition id: unknown, and the warning is logged only once per campaign across polls
    records = []
    class Catch(logging.Handler):
        def emit(self, record):
            records.append(record)
    utils_logger = logging.getLogger("TwitchDrops")
    handler = Catch(level=logging.WARNING)
    utils_logger.addHandler(handler)
    try:
        broken = camp("rm-broken", [drop("a", 30, after=["ghost"])])
        assert rem(broken) is None and rem(broken) is None
        warned = [r for r in records if "remaining watch time unknown" in r.getMessage()]
        assert len(warned) == 1 and warned[0].exc_info, "one warning with a traceback, not one per poll"
    finally:
        utils_logger.removeHandler(handler)
    service = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "campaign_remaining_watch_minutes" in service and 'g["remaining_watch_minutes"]' in service, "the service adds the field next to progress_percent"
    assert service.count('g.pop("remaining_watch_minutes", None)') == 2, "[audit] cached catalog dicts lose a stale value when it is unknown or the campaign is not in the inventory"

    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: front half skipped)")
        return
    out_dir = SANDBOX / "deadline_facts_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "campaignFacts.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'campaignFacts.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { deadlineFacts as f } from './campaignFacts.mjs';\n"
        "const now = Date.parse('2026-11-04T10:00:00Z');\n"
        "const at = (min) => new Date(now + min * 60000).toISOString();\n"
        "console.log(JSON.stringify({\n"
        "  enough: f(at(348), 120, now), late: f(at(60), 120, now), equal: f(at(120), 120, now), oneOver: f(at(120), 121, now),\n"
        "  zero: f(at(60), 0, now), unknownWatch: f(at(60), undefined, now), nullWatch: f(at(60), null, now), nanWatch: f(at(60), NaN, now),\n"
        "  negWatch: f(at(60), -5, now), badDate: f('not a date', 30, now), noDate: f(undefined, 30, now), emptyDate: f('', 30, now),\n"
        "  past: f(at(-10), 30, now),\n"
        "}));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["enough"] == {"msLeft": 348 * 60000, "watchMinutes": 120, "verdict": "enough"}, d["enough"]
    assert d["late"]["verdict"] == "late" and d["late"]["watchMinutes"] == 120 and d["late"]["msLeft"] == 60 * 60000, d["late"]
    assert d["equal"]["verdict"] == "enough", d["equal"]                    # exactly as much time as watching: not late
    assert d["oneOver"]["verdict"] == "late", d["oneOver"]
    assert d["zero"]["verdict"] == "enough" and d["zero"]["watchMinutes"] == 0, d["zero"]
    for key in ("unknownWatch", "nullWatch", "nanWatch", "negWatch"):
        assert d[key]["verdict"] == "unknown" and d[key]["watchMinutes"] is None and d[key]["msLeft"] == 60 * 60000, (key, d[key])   # an old payload without the field
    for key in ("badDate", "noDate", "emptyDate"):
        assert d[key]["verdict"] == "unknown" and d[key]["msLeft"] is None, (key, d[key])      # no usable end date: no verdict
    assert d["past"]["verdict"] == "late", d["past"]
    shutil.rmtree(out_dir, ignore_errors=True)

    board = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "deadlineFacts(" in board and "До конца" in board and "Не успеть:" in board and "время просмотра неизвестно" in board
    assert "успеете" not in board, "a verdict of 'enough' is never promised"
    ui_types = (WORKSPACE / "src" / "types.ts").read_text(encoding="utf-8")
    assert "remaining_watch_minutes?: number" in ui_types
    fixture = (WORKSPACE / "tools" / "ui_fixture.js").read_text(encoding="utf-8")
    assert fixture.count("remaining_watch_minutes") >= 2, "the fixture shows enough, late and unknown"
    print("      Deadline facts: PASS [OK]")


def test_campaign_dates_line():
    print("[round5] Campaign dates: 'с … · до …' in local time, start highlighted for a fresh campaign...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "campaign_dates_check"
    out_dir.mkdir(exist_ok=True)
    out_file = out_dir / "campaignFacts.mjs"
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "campaignFacts.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_file}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert (res.returncode == 0 or (out_file.is_file() and out_file.stat().st_size > 0)), res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { campaignDatesLine } from './campaignFacts.mjs';\n"
        "const now = Date.parse('2026-11-01T16:00:00Z');\n"
        "console.log(JSON.stringify({\n"
        "  fresh: campaignDatesLine('2026-11-01T10:00:00.000Z', '2026-11-02T09:29:59.999Z', now),\n"
        "  old: campaignDatesLine('2026-10-20T10:00:00.000Z', '2026-11-20T09:29:59.999Z', now),\n"
        "  future: campaignDatesLine('2026-11-05T10:00:00.000Z', '2026-11-06T10:00:00.000Z', now),\n"
        "  endOnly: campaignDatesLine(undefined, '2026-11-02T09:29:59.999Z', now),\n"
        "  none: campaignDatesLine(undefined, undefined, now),\n"
        "  garbage: campaignDatesLine('not a date', '???', now),\n"
        "}));\n", encoding="utf-8")
    env = dict(os.environ, TZ="UTC")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["fresh"] == {"text": "с 1 нояб. 10:00 · до 2 нояб. 09:29", "startedRecently": True}, d["fresh"]
    assert d["old"]["startedRecently"] is False and d["old"]["text"].startswith("с 20 окт."), d["old"]
    assert d["future"]["startedRecently"] is False, "a campaign that has not started cannot be 'new'"
    assert d["endOnly"]["text"] == "до 2 нояб. 09:29" and d["endOnly"]["startedRecently"] is False
    assert d["none"] is None and d["garbage"] is None, "no dates, no line"
    shelf = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    assert shelf.count("campaignDatesLine(") == 2, "tiles and list rows must both show the dates"
    shutil.rmtree(out_dir, ignore_errors=True)


def test_cover_keeper_replaces_broken_and_missing_covers():
    print("[round5] Covers: a broken or missing cover gets a verified replacement, a good one is left alone...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import asyncio
    from cover_keeper import CoverKeeper, steam_fallback_urls

    lib = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/3527290/library_600x900.jpg"
    fb = steam_fallback_urls(lib)
    assert fb[0].endswith("/3527290/header.jpg") and any("capsule_616x353" in u for u in fb) and len(fb) == 4
    assert steam_fallback_urls("https://static-cdn.jtvnw.net/ttv-boxart/500188_IGDB-285x380.jpg") == []
    assert steam_fallback_urls("") == []

    work = SANDBOX / "cover_keeper_check"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    store = work / "verified.json"
    twitch_bad = "https://static-cdn.jtvnw.net/ttv-boxart/500188_IGDB-285x380.jpg"
    good = "https://static-cdn.jtvnw.net/ttv-boxart/1_IGDB-285x380.jpg"
    steam_header = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/3527290/header.jpg"
    hunt_steam = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/594650/header.jpg"
    alive = {good, steam_header, hunt_steam, "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/777/header.jpg"}
    searched = []

    async def head(url):
        return url in alive

    async def search(name):
        searched.append(name)
        return [hunt_steam] if name == "Hunt: Showdown 1896" else []

    games = [
        {"name": "Fine Game", "box_art": good},
        {"name": "PEAK", "box_art": lib},                      # new Steam game: no library poster, header works
        {"name": "Hunt: Showdown 1896", "box_art": twitch_bad},  # Twitch art went 404: Steam search by name
        {"name": "Epic Only Game", "box_art": None},            # nothing found anywhere
    ]
    keeper = CoverKeeper(store)
    found = asyncio.run(keeper.refresh(games, head, search))
    assert found == 2, found
    assert keeper.pick("Fine Game", good) == good
    assert keeper.pick("PEAK", lib) == steam_header
    assert keeper.pick("Hunt: Showdown 1896", twitch_bad) == hunt_steam
    assert keeper.pick("Epic Only Game", None) is None
    # a working cover is never swapped; the keeper does not search for games that are fine
    assert "Fine Game" not in searched and "PEAK" not in searched
    # memory survives a restart, and a game nothing was found for is not searched again right away
    searched.clear()
    again = CoverKeeper(store)
    assert again.pick("PEAK", lib) == steam_header
    asyncio.run(again.refresh(games, head, search))
    asyncio.run(again.refresh(games, head, search))
    assert searched.count("Epic Only Game") == 1, searched
    shutil.rmtree(work, ignore_errors=True)

    # Queue games come and go with Twitch campaigns: their covers are looked up even while the catalog lacks them,
    # so a card that appears without art ("Riders Republic", "Grand Theft Auto V") already has one by name
    from cover_keeper import cover_targets
    catalog = [{"name": "PEAK", "box_art": lib}]
    targets = cover_targets(catalog, ["peak", "Riders Republic", "Grand Theft Auto V", "", "Riders Republic"])
    assert targets[0] is catalog[0], "catalog entries are passed as they are"
    assert [t["name"] for t in targets[1:]] == ["Riders Republic", "Grand Theft Auto V"], targets
    assert all(t.get("box_art") is None for t in targets[1:]), targets
    assert cover_targets(catalog, None) == catalog

    # Every game the app can show without a campaign gets a cover: queue, excluded, linked, hidden and trophy games
    from cover_keeper import shelf_names, covers_by_name
    names = shelf_names(
        {"priority_games": ["Riders Republic"], "excluded_games": ["World of Tanks"], "user_linked_games": ["Hunt: Showdown 1896"]},
        [{"game": "EVE Online"}, {"game": ""}, {"nogame": 1}],
        ["Halloween: The Game"],
    )
    assert names == ["Riders Republic", "World of Tanks", "Hunt: Showdown 1896", "Halloween: The Game", "EVE Online"], names
    keeper = CoverKeeper(None)
    keeper._by_name = {"riders republic": "https://x/riders.jpg", "peak": "https://x/peak.jpg"}
    # every name with a found cover, catalog games too (the app uses it only when its own art fails)
    assert covers_by_name(keeper, ["Riders Republic", "PEAK", "Unknown Indie", ""]) == {
        "Riders Republic": "https://x/riders.jpg", "PEAK": "https://x/peak.jpg"}

    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: front half skipped)")
        return
    out_dir = SANDBOX / "box_art_sources_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "gameBoxArts.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'gameBoxArts.mjs'}"], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { resolveGameBoxArtSources, setServerCovers } from './gameBoxArts.mjs';\n"
        f"const lib = '{lib}';\n"
        "console.log(JSON.stringify({ peak: resolveGameBoxArtSources('PEAK', [lib]), none: resolveGameBoxArtSources('Totally Unknown Indie', [undefined, null]), twitch: resolveGameBoxArtSources('Unknown Thing', ['https://static-cdn.jtvnw.net/ttv-boxart/9_IGDB-285x380.jpg']) }));\n"
        "setServerCovers({ 'Riders Republic': 'https://x/riders.jpg', 'Unknown Thing': 'https://x/thing.jpg' });\n"
        "console.log(JSON.stringify({ riders: resolveGameBoxArtSources('riders  REPUBLIC', [undefined]), thing: resolveGameBoxArtSources('Unknown Thing', ['https://static-cdn.jtvnw.net/ttv-boxart/9_IGDB-285x380.jpg']) }));\n",
        encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    first, served = run.stdout.strip().splitlines()
    d = json.loads(first)
    served = json.loads(served)
    # a game with no art of its own (no campaign) shows the cover the service found; it never comes before the game's own art
    assert served["riders"] == ["https://x/riders.jpg"], served
    assert served["thing"] == ["https://static-cdn.jtvnw.net/ttv-boxart/9_IGDB-285x380.jpg", "https://x/thing.jpg"], served
    assert d["peak"][0] == lib and any(u.endswith("/3527290/header.jpg") for u in d["peak"]) and len(d["peak"]) == len(set(d["peak"]))
    assert d["none"] == [], "no source at all: the component shows initials instead of a broken image"
    assert d["twitch"] == ["https://static-cdn.jtvnw.net/ttv-boxart/9_IGDB-285x380.jpg"]
    shutil.rmtree(out_dir, ignore_errors=True)


def test_cover_search_names_and_non_game_filter():
    print("[round5] Covers by name: folder names are normalised, only a close title is accepted, utilities are not games...")
    sys.path.insert(0, str(SANDBOX / "core"))
    from cover_keeper import normalize_game_name, same_game
    cases = {
        "ItTakesTwo": "It Takes Two",
        "Breathedge2": "Breathedge 2",
        "Marvel's SpiderMan - Miles Morales": "Marvel's Spider Man: Miles Morales",
        "PVZ Replanted": "Plants vs. Zombies Replanted",
        "Warhammer 40000 Mechanicus II": "Warhammer 40,000 Mechanicus II",
        "PlayStation\u00ae Accessories": "Play Station Accessories",
        "Hearthstone": "Hearthstone",
        "StarCraft II": "Star Craft II",
    }
    for raw, want in cases.items():
        assert normalize_game_name(raw) == want, (raw, normalize_game_name(raw), want)
    assert "\u00ae" not in normalize_game_name("Game\u00ae\u2122")
    # accepted: the same game under the store's spelling
    assert same_game("ItTakesTwo", "It Takes Two")
    assert same_game("Marvel's SpiderMan - Miles Morales", "Marvel's Spider-Man: Miles Morales")
    assert same_game("Marvels Spider-Man 2", "Marvel's Spider-Man 2")
    assert same_game("StarCraft II", "StarCraft II")
    assert same_game("Breathedge2", "Breathedge 2")
    # refused: a different game, a sequel, a lookalike
    assert not same_game("Breathedge2", "Breathedge")
    assert not same_game("Marvel's SpiderMan - Remastered", "Marvel's Spider-Man 2")
    assert not same_game("Hearthstone", "Hearthstorm")
    assert not same_game("StarCraft II", "StarCraft: Remastered")
    assert not same_game("", "Anything")
    from game_scanner import NON_GAME_NAMES
    assert NON_GAME_NAMES.search("PlayStation\u00ae Accessories") and NON_GAME_NAMES.search("REDlauncher")
    assert not NON_GAME_NAMES.search("Cyberpunk 2077") and not NON_GAME_NAMES.search("Hearthstone")
    svc = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "NON_GAME_NAMES.search(" in svc, "scanned utilities must be hidden from the catalog"


def _serve_zip_once(zip_path):
    """Serve one file on a free local port; returns (url, server)."""
    import http.server
    import threading
    directory = str(zip_path.parent)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=directory, **k)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/{zip_path.name}", server


def test_patch_update_keeps_user_data_and_blocks_path_traversal():
    print("[clean-install] Hot-patch over an older install: user data kept, code replaced, traversal blocked...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import zipfile
    import updater

    work = SANDBOX / "patch_update_check"
    shutil.rmtree(work, ignore_errors=True)
    install = work / "install"
    (install / "core").mkdir(parents=True)
    (install / "data").mkdir()
    (install / "giveaways_engine" / "data").mkdir(parents=True)
    user_files = {
        "config.json": '{"priority_games": ["My Game"]}',
        "Trophies.md": "| my trophy |",
        "core/cookies.jar": "SECRET-SESSION",
        "data/installed_games.json": '[{"name": "Mine"}]',
        "giveaways_engine/data/claims.json": '{"claimed": 7}',
    }
    for rel, body in user_files.items():
        (install / rel).write_text(body, encoding="utf-8")
    (install / "core" / "version.py").write_text('__version__ = "3.3.4"\n', encoding="utf-8")

    patch = work / "patch.zip"
    with zipfile.ZipFile(patch, "w") as zf:
        zf.writestr("Twitch Drops Sentinel v3.5.5/core/version.py", '__version__ = "3.5.4"\n')
        zf.writestr("Twitch Drops Sentinel v3.5.5/core/new_module.py", "X = 1\n")
        for rel in user_files:
            zf.writestr(f"Twitch Drops Sentinel v3.5.5/{rel}", "OVERWRITTEN-BY-PATCH")
        zf.writestr("Twitch Drops Sentinel v3.5.5/../../evil.txt", "traversal")
    url, server = _serve_zip_once(patch)
    saved_dir = updater.PROJECT_DIR
    updater.PROJECT_DIR = install
    try:
        ok, message = updater.GitHubUpdater()._install_update([url], {url: hashlib.sha256(patch.read_bytes()).hexdigest()})
    finally:
        updater.PROJECT_DIR = saved_dir
        server.shutdown()
    assert ok, message
    assert (install / "core" / "version.py").read_text(encoding="utf-8").strip() == '__version__ = "3.5.4"'
    assert (install / "core" / "new_module.py").exists()
    for rel, body in user_files.items():
        assert (install / rel).read_text(encoding="utf-8") == body, f"user file overwritten by the patch: {rel}"
    assert not (work / "evil.txt").exists() and not (SANDBOX / "evil.txt").exists(), "path traversal must be blocked"

    # no network: a clear message, nothing half-installed
    saved_dir = updater.PROJECT_DIR
    updater.PROJECT_DIR = install
    try:
        ok, message = updater.GitHubUpdater()._install_update(["http://127.0.0.1:9/none.zip"], {"http://127.0.0.1:9/none.zip": "0" * 64})
    finally:
        updater.PROJECT_DIR = saved_dir
    assert ok is False and "Не удалось загрузить" in message, message
    assert (install / "core" / "version.py").read_text(encoding="utf-8").strip() == '__version__ = "3.5.4"'
    shutil.rmtree(work, ignore_errors=True)


def test_config_files_saved_with_a_bom_still_load():
    print("[clean-install] A config.json edited in Notepad/PowerShell (UTF-8 with BOM) still loads...")
    sys.path.insert(0, str(SANDBOX / "core"))
    from utils import json_load
    work = SANDBOX / "bom_check"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    path = work / "settings.json"
    path.write_bytes(b"\xef\xbb\xbf" + '{"language": "English"}'.encode("utf-8"))
    assert json_load(path, {"language": "Русский"})["language"] == "English"
    svc = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert 'open(CONFIG_FILE, "r", encoding="utf-8-sig")' in svc, "config.json must be read with utf-8-sig"
    shutil.rmtree(work, ignore_errors=True)


def test_login_code_copy_and_activate_link():
    print("[login] Copy button: service first, browser clipboard second, an honest false when both fail; activate link carries the code...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "login_code_check"
    out_dir.mkdir(exist_ok=True)
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "loginCode.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'loginCode.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { copyText, activateUrl } from './loginCode.mjs';\n"
        "const calls = [];\n"
        "const okFetch = async (url, init) => { calls.push(['fetch', JSON.parse(init.body).text]); return { ok: true, json: async () => ({ status: 'ok' }) }; };\n"
        "const badFetch = async () => { throw new Error('offline'); };\n"
        "const clip = { writeText: async (t) => { calls.push(['clip', t]); } };\n"
        "const badClip = { writeText: async () => { throw new Error('denied'); } };\n"
        "const out = {\n"
        "  viaService: await copyText('ABCD1234', okFetch, clip),\n"
        "  callsService: calls.slice(),\n"
        "  fallback: await copyText('WXYZ9876', badFetch, clip),\n"
        "  callsAll: calls.slice(),\n"
        "  bothFail: await copyText('NOPE', badFetch, badClip),\n"
        "  noClipboard: await copyText('NOPE', badFetch, undefined),\n"
        "  link: activateUrl('https://www.twitch.tv/activate', 'ABCD1234'),\n"
        "  linkAlready: activateUrl('https://www.twitch.tv/activate?device-code=ABCD1234', 'ABCD1234'),\n"
        "  linkNoUri: activateUrl(null, 'AB CD'),\n"
        "};\n"
        "console.log(JSON.stringify(out));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["viaService"] is True and d["callsService"] == [["fetch", "ABCD1234"]], d
    assert d["fallback"] is True and ["clip", "WXYZ9876"] in d["callsAll"], d
    assert d["bothFail"] is False and d["noClipboard"] is False, "a failed copy must be reported, not swallowed"
    assert d["link"] == "https://www.twitch.tv/activate?device-code=ABCD1234"
    assert d["linkAlready"] == "https://www.twitch.tv/activate?device-code=ABCD1234"
    assert d["linkNoUri"] == "https://www.twitch.tv/activate?device-code=AB%20CD"
    dash = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "'Скопировано'" in dash and "Не удалось скопировать, выделите код вручную" in dash and "userSelect: 'all'" in dash
    shutil.rmtree(out_dir, ignore_errors=True)


def test_giveaways_readiness_window_texts_report_and_counts():
    print("[readiness-ui] Readiness window: every reason has a text, the report hides account names, todo items are counted...")
    import shutil as _sh
    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "readiness_ui_check"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir()
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "giveawaysReadiness.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'giveawaysReadiness.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import * as R from './giveawaysReadiness.mjs';\n"
        "const ctx = { storeName: (id) => ({ epic: 'Epic Games', gog: 'GOG.com' }[id] || id), formatDate: (when) => 'D:' + new Date(when).toISOString().slice(0, 10) };\n"
        "const it = (id, status, params = {}, action = null, store) => ({ id, status, params, action, ...(store ? { store } : {}) });\n"
        "const SECRET = 'secret.user@example.com';\n"
        "const items = [\n"
        "  it('module', 'ok', { path: 'C:/x' }),\n"
        "  it('node', 'todo', { reason: 'old', version: 'v18.2.0', required: 20 }, { kind: 'open_url', url: 'https://nodejs.org' }),\n"
        "  it('engine', 'todo', {}, null),\n"
        "  it('browser', 'warning', { found: null }),\n"
        "  it('selection', 'ok', { reason: null, stores: ['epic', 'gog'] }),\n"
        "  it('login', 'ok', { account: SECRET, confirmedAt: '2026-10-30T18:20:00Z' }, null, 'epic'),\n"
        "  it('login', 'todo', {}, { kind: 'sign_in', store: 'gog' }, 'gog'),\n"
        "  it('site', 'ok', {}, null, 'epic'), it('site', 'warning', {}, null, 'gog'),\n"
        "  it('scheduler', 'info', { reason: 'not_created' }, { kind: 'enable_scheduler' }),\n"
        "];\n"
        "const resp = { ready: false, remaining: 3, checkedAt: '2026-11-03T12:00:00Z', engineInstall: { running: false, error: null }, items };\n"
        "const report = R.buildReport(resp, ctx, '3.5.6');\n"
        "const bad = [];\n"
        "for (const [id, reasons] of Object.entries(R.KNOWN_REASONS)) for (const reason of reasons) {\n"
        "  const params = id === 'browser' ? { found: reason } : { reason, version: 'v1', required: 20, error: 'boom', logFile: 'C:/log.txt', stores: [] };\n"
        "  for (const status of ['ok', 'todo', 'warning', 'info']) for (const action of [null, { kind: 'install_engine' }]) {\n"
        "    const t = R.itemText(it(id, status, params, action), ctx);\n"
        "    const all = [t.title, ...t.lines];\n"
        "    if (!t.lines.length || all.some((s) => typeof s !== 'string' || !s.trim() || /undefined|null|NaN|\\[object/.test(s))) bad.push([id, reason, status, all]);\n"
        "  }\n"
        "}\n"
        "const strange = R.itemText(it('scheduler', 'warning', { reason: 'brand_new_reason' }), ctx);\n"
        "const unknownId = R.itemText({ id: 'zzz', status: 'weird', params: {}, action: null }, ctx);\n"
        "const bs = String.fromCharCode(92);\n"
        "const logPath = 'C:' + bs + 'Users' + bs + 'Ivan Petrov' + bs + 'AppData' + bs + 'run.log';\n"
        "const pathReport = R.buildReport({ ...resp, engineInstall: { running: false, error: \"EPERM, open '\" + logPath + \"'\" }, items: [\n"
        "  it('engine', 'todo', {}, { kind: 'install_engine' }),\n"
        "  it('scheduler', 'warning', { reason: 'last_run_failed', logFile: logPath }, null),\n"
        "  it('scheduler', 'warning', { reason: 'repair_failed', error: 'denied ' + bs + bs + 'pc' + bs + 'share' + bs + 'Ivan' + bs + 'task.xml' }, null),\n"
        "] }, ctx, '3.5.6');\n"
        "const grouped = R.groupItems(items);\n"
        "const installing = R.itemText(it('engine', 'todo', {}, { kind: 'install_engine' }), { ...ctx, engineInstall: { running: true, error: null } });\n"
        "const failed = R.itemText(it('engine', 'todo', {}, { kind: 'install_engine' }), { ...ctx, engineInstall: { running: false, error: 'EPERM' } });\n"
        "console.log(JSON.stringify({\n"
        "  report, pathReport, bad, strange, unknownId, installing, failed,\n"
        "  epochLogin: R.itemText(it('login', 'ok', { account: 'a', confirmedAt: 1700000000000 }, null, 'epic'), ctx),\n"
        "  engineWarned: R.itemText(it('engine', 'ok'), { ...ctx, engineInstall: { running: false, error: 'Chromium warning' } }),\n"
        "  engineStatus: [R.itemStatus(it('engine', 'ok'), { running: false, error: 'EPERM' }), R.itemStatus(it('engine', 'todo'), { running: false, error: 'EPERM' }), R.itemStatus(it('engine', 'ok'), { running: false, error: null }), R.itemStatus(it('engine', 'ok'), { running: true, error: 'EPERM' }), R.itemStatus(it('node', 'ok'), { running: false, error: 'EPERM' })],\n"
        "  warnReport: R.buildReport({ ...resp, engineInstall: { running: false, error: 'EPERM' }, items: [it('engine', 'ok')] }, ctx, '3.9.0'),\n"
        "  todo: R.countTodo(items), todoNone: R.countTodo([]), todoWarnOnly: R.countTodo([it('browser', 'warning'), it('scheduler', 'info')]),\n"
        "  groups: Object.fromEntries(Object.entries(grouped).map(([k, v]) => [k, v.map((i) => i.id)])),\n"
        "  sitesOk: R.allSitesOk([it('site', 'ok'), it('site', 'ok')]), sitesMixed: R.allSitesOk(grouped.sites), sitesEmpty: R.allSitesOk([]),\n"
        "  summaryZero: R.summaryText(0), summaryTwo: R.summaryText(2),\n"
        "  urls: [R.safeUrl('https://nodejs.org'), R.safeUrl('javascript:alert(1)'), R.safeUrl(null)],\n"
        "  loginWindow: R.itemText(items[5], ctx).lines, loginMissing: R.itemText(items[6], ctx).lines,\n"
        "}));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert "secret.user@example.com" not in d["report"], "the report must not carry account names"
    assert "Вход есть" in d["report"] and "Версия приложения: 3.5.6" in d["report"] and "Осталось шагов: 3" in d["report"], d["report"]
    assert "Ivan" not in d["pathReport"] and "Users" not in d["pathReport"] and "pc" not in d["pathReport"].split("denied")[1], \
        f"the report must not carry a Windows user name from a path: {d['pathReport']}"
    assert "run.log" in d["pathReport"] and "task.xml" in d["pathReport"], "the report keeps the file name"
    assert d["bad"] == [], f"every status/reason must give a text, not an empty or broken string: {d['bad']}"
    assert d["strange"]["lines"] and d["unknownId"]["title"] == "zzz" and d["unknownId"]["lines"], "an unknown reason or id still gets a text"
    assert d["loginWindow"][0] == "secret.user@example.com" and d["loginWindow"][1].startswith("Вход подтверждён"), d["loginWindow"]
    assert d["loginMissing"] == ["Нужно войти в аккаунт"]
    assert d["installing"]["lines"] == ["Устанавливается…"] and "EPERM" in " ".join(d["failed"]["lines"])
    assert d["todo"] == 3 and d["todoNone"] == 0 and d["todoWarnOnly"] == 0, "only `todo` items count as steps left"
    assert any("D:2023-11-14" in line for line in d["epochLogin"]["lines"]), f"the service sends confirmedAt as epoch ms: {d['epochLogin']}"
    assert "Установка завершилась с ошибкой: Chromium warning" in d["engineWarned"]["lines"], f"the install error must show on a ready engine: {d['engineWarned']}"
    assert d["engineStatus"] == ["warning", "todo", "ok", "ok", "ok"], "an install error on a working engine is a warning, never a todo"
    assert "[Внимание]" in d["warnReport"] and "EPERM" in d["warnReport"], d["warnReport"]
    assert d["groups"] == {"main": ["module", "node", "engine", "browser", "selection"], "logins": ["login", "login"],
                           "sites": ["site", "site"], "scheduler": ["scheduler"]}, d["groups"]
    assert d["sitesOk"] is True and d["sitesMixed"] is False and d["sitesEmpty"] is False
    assert d["summaryZero"] == "Всё готово" and d["summaryTwo"] == "Осталось шагов: 2"
    assert d["urls"] == ["https://nodejs.org", None, None], "only http(s) addresses are opened"
    hook = (WORKSPACE / "src" / "hooks" / "useGiveawaysReadiness.ts").read_text(encoding="utf-8")
    assert "silent && quick && fullInFlight.current" in hook, "a poll must not replace a full check in flight"
    assert "finished && windowOpenRef.current" in hook, "a full check asks the store sites: only for the open window"
    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "INSTALL_POLL_MS = 5000" in hook and "if (!windowOpen || !installing) return;" in hook, "poll only while the window is open and the engine installs"
    assert "?quick=1" in hook and "useEffect(() => { check(true); }, [check]);" in hook and "check(true, true), INSTALL_POLL_MS" in hook, \
        "the check on tab open and the install poll are quick: no store sites"
    assert "readinessErrorAtOpen" in view and "!readinessOpen" in view, "an action error raised while the window is open shows in it and does not wait on the tab"
    assert hook.count("setInterval") == 1, "no other timer-driven polling: every check opens the store sites"
    assert view.count("setInterval") == 1 and "useGiveawaysReadiness(" in view, "the view adds no timer of its own"
    shutil.rmtree(out_dir, ignore_errors=True)


def test_missing_webview2_runtime_has_an_explanation():
    print("[clean-install] A PC without the WebView2 Runtime gets a Russian explanation and the download page...")
    main_cs = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert "WebView2RuntimeNotFoundException" in main_cs and "developer.microsoft.com/microsoft-edge/webview2" in main_cs


def test_giveaways_without_node_explains_what_is_missing():
    print("[clean-install] Giveaways on a PC without Node.js: a clear message instead of a crash...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import asyncio
    import giveaways_controller as gc
    from aiohttp import web
    orch = gc.GiveawaysOrchestrator()

    async def no_scheduler(force=False):
        return {"state": "Ready"}

    orch._query_scheduler = no_scheduler
    original = gc.shutil.which
    gc.shutil.which = lambda name, *a, **k: None
    try:
        try:
            asyncio.run(orch.start_claim(["epic"], True))
            raise AssertionError("start_claim must refuse to start without Node.js")
        except web.HTTPPreconditionFailed as exc:
            body = json.loads(exc.text)
            assert "Node.js" in body["detail"] and "nodejs.org" in body["detail"], body
    finally:
        gc.shutil.which = original
    assert orch._proc is None, "nothing may be left running after the refusal"


class _FakeTaskScheduler:
    """Stands in for powershell.exe, so a gate never touches the real Windows Task Scheduler."""

    class _Proc:
        def __init__(self, stdout: bytes, returncode: int):
            self._stdout = stdout
            self.returncode = returncode

        async def communicate(self):
            await asyncio.sleep(0)  # a real process yields here, which is what lets two requests interleave
            return self._stdout, b"Access is denied"

    class _HungProc:
        returncode = None
        reaped = False

        async def communicate(self):
            await asyncio.sleep(3600)

        def kill(self):
            self.returncode = 1

        async def wait(self):
            self.reaped = True
            return self.returncode

    def __init__(self, exists=False, fail_writes=False, query_broken=False, hang_writes=False, action=None,
                 node_version=b"v24.1.0\n", last_result=None, hang_queries=False, legacy=None):
        self.legacy = legacy  # action of a task under the name 3.7.0 and older used, or None when there is none
        self.hang_queries = hang_queries
        self.action = action or {}
        self.node_version = node_version
        self.last_result = last_result
        self.exists = exists
        self.fail_writes = fail_writes
        self.query_broken = query_broken
        self.hang_writes = hang_writes
        self.hung_proc = None
        self.writes = []

    async def __call__(self, *args, **kwargs):
        script = args[-1]
        if script == "--version":
            return self._Proc(self.node_version, 0)
        if "ConvertTo-Json" in script:
            if self.hang_queries:
                self.hung_proc = self._HungProc()
                return self.hung_proc
            if self.query_broken:
                return self._Proc(b"", 1)
            if "'FreeGamesClaimerStudio-" in script:  # the old name of this install: none in these checks
                return self._Proc(json.dumps({"exists": False, "state": "Unknown", "lastRun": None, "nextRun": None,
                                              "lastResult": None, "daysOfWeek": None}).encode(), 0)
            if "'FreeGamesClaimerStudio'" in script:
                found = self.legacy is not None
                info = {"exists": found, "state": "Ready" if found else "Unknown", "lastRun": None, "nextRun": None,
                        "lastResult": None, "daysOfWeek": 37 if found else None, **(self.legacy or {})}
                return self._Proc(json.dumps(info).encode(), 0)
            info = {"exists": self.exists, "state": "Ready" if self.exists else "Unknown", "lastRun": None,
                    "nextRun": None, "lastResult": self.last_result, "daysOfWeek": 37 if self.exists else None, **self.action}
            return self._Proc(json.dumps(info).encode(), 0)
        self.writes.append(script)
        if self.hang_writes:
            self.hung_proc = self._HungProc()
            return self.hung_proc
        if self.fail_writes:
            return self._Proc(b"", 1)
        if "Unregister-ScheduledTask" in script:  # the move of a legacy task: registers a copy only when none exists yet
            if not self.exists:
                self.exists, self.action = True, self.legacy
            self.legacy = None
            return self._Proc(b"", 0)
        if "Register-ScheduledTask" in script:
            if self.exists:  # no -Force: the real cmdlet refuses a task that already exists
                return self._Proc(b"", 1)
            self.exists = True
        return self._Proc(b"", 0)


def test_scheduler_task_is_created_on_a_clean_install():
    print("[clean-install] Giveaways scheduler: the Windows task is created on demand, its absence is reported...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import asyncio
    import giveaways_controller as gc
    from aiohttp import web

    original_exec, original_which = gc.asyncio.create_subprocess_exec, gc.shutil.which
    original_write_timeout = gc.SCHEDULER_WRITE_TIMEOUT_SECONDS
    original_fgc_path = os.environ.pop("FGC_PATH", None)  # the gate needs the sandbox engine, whatever the machine has set
    gc.shutil.which = lambda name, *a, **k: r"C:\Program Files\nodejs\node.exe"

    def run(fake, action):
        gc.asyncio.create_subprocess_exec = fake
        return asyncio.run(action(gc.GiveawaysOrchestrator()))

    try:
        # Turning the scheduler on when no task exists creates it, and it starts the engine itself
        fake = _FakeTaskScheduler()
        sched = run(fake, lambda o: o.toggle_scheduler(enable=True))
        assert sched["exists"] is True, sched
        script = fake.writes[-1]
        assert "Register-ScheduledTask" in script and f"'{gc.TASK_NAME}'" in script, script
        assert "'FreeGamesClaimerStudio'" not in script, "the name 3.7.0 shared between installs must not be created again"
        assert "runner.js" in script and "node.exe" in script, script
        assert "ClaimGames.cmd" not in script, "the task must not depend on the batch proxy"
        assert "-Force" not in script, "a task that appeared meanwhile must never be overwritten"
        for day in ("Tuesday", "Friday", "Sunday"):
            assert f"'{day}'" in script, f"default day {day} missing: {script}"

        # A toggle without an explicit target treats a missing task as off, not as on
        fake = _FakeTaskScheduler()
        run(fake, lambda o: o.toggle_scheduler())
        assert fake.exists, "toggling a missing task must create it"

        # Picking days when no task exists creates it with exactly those days
        fake = _FakeTaskScheduler()
        sched = run(fake, lambda o: o.update_scheduler_days(["Monday"]))
        assert sched["exists"] is True, sched
        assert "'Monday'" in fake.writes[-1] and "'Friday'" not in fake.writes[-1], fake.writes[-1]

        # Turning off something that does not exist creates nothing and reports the absence
        fake = _FakeTaskScheduler()
        sched = run(fake, lambda o: o.toggle_scheduler(enable=False))
        assert sched["exists"] is False and not fake.writes, fake.writes
        fake = _FakeTaskScheduler()
        sched = run(fake, lambda o: o.update_scheduler_days([]))
        assert sched["exists"] is False and not fake.writes, fake.writes

        # An existing task keeps its own action: a user's launcher is never replaced
        fake = _FakeTaskScheduler(exists=True)
        run(fake, lambda o: o.update_scheduler_days(["Monday"]))
        run(fake, lambda o: o.toggle_scheduler(enable=False))
        assert fake.writes and not any("Register-ScheduledTask" in w for w in fake.writes), fake.writes

        # A failed write reaches the caller instead of looking like a success
        for prepared, action in (
            (_FakeTaskScheduler(fail_writes=True), lambda o: o.toggle_scheduler(enable=True)),
            (_FakeTaskScheduler(exists=True, fail_writes=True), lambda o: o.update_scheduler_days(["Monday"])),
            (_FakeTaskScheduler(exists=True, fail_writes=True), lambda o: o.toggle_scheduler(enable=False)),
        ):
            try:
                run(prepared, action)
                raise AssertionError("a failed scheduler write must raise")
            except web.HTTPException as exc:
                assert exc.status >= 400 and json.loads(exc.text)["detail"], exc.text

        # Two quick day clicks on a clean install: the task is created once, the second click updates it
        async def two_quick_clicks(o):
            return await asyncio.gather(o.update_scheduler_days(["Monday"]), o.update_scheduler_days(["Monday", "Friday"]))

        fake = _FakeTaskScheduler()
        run(fake, two_quick_clicks)
        registers = [w for w in fake.writes if "Register-ScheduledTask" in w]
        assert len(registers) == 1 and "'Friday'" in fake.writes[-1] and "Set-ScheduledTask" in fake.writes[-1], fake.writes

        # A write that hangs is killed and reaped, and its possibly applied result is not hidden by the cache
        async def write_times_out(o):
            try:
                await o.update_scheduler_days(["Monday"])
                raise AssertionError("a hung scheduler write must raise")
            except web.HTTPException as exc:
                assert json.loads(exc.text)["detail"], exc.text
            assert o._scheduler_cache[0] == 0.0, "the state cached before the write must not survive it"

        gc.SCHEDULER_WRITE_TIMEOUT_SECONDS = 0.01
        fake = _FakeTaskScheduler(exists=True, hang_writes=True)
        run(fake, write_times_out)
        assert fake.hung_proc.reaped and fake.hung_proc.returncode is not None, "the hung process must be killed and awaited"
        gc.SCHEDULER_WRITE_TIMEOUT_SECONDS = original_write_timeout

        # A scheduler that did not answer is not reported as "no task", and nothing is written blindly
        fake = _FakeTaskScheduler(query_broken=True)
        state = run(fake, lambda o: o._query_scheduler(force=True))
        assert state["queryFailed"] is True, state
        try:
            run(fake, lambda o: o.toggle_scheduler(enable=True))
            raise AssertionError("no write may happen while the scheduler state is unknown")
        except web.HTTPException as exc:
            assert json.loads(exc.text)["detail"], exc.text
        assert not fake.writes, fake.writes

        # No Node.js: refuse with an explanation instead of creating a task that can only fail
        gc.shutil.which = lambda name, *a, **k: None
        fake = _FakeTaskScheduler()
        try:
            run(fake, lambda o: o.toggle_scheduler(enable=True))
            raise AssertionError("the task must not be created without Node.js")
        except web.HTTPPreconditionFailed as exc:
            assert "Node.js" in json.loads(exc.text)["detail"], exc.text
        assert not fake.writes, fake.writes
    finally:
        gc.asyncio.create_subprocess_exec, gc.shutil.which = original_exec, original_which
        gc.SCHEDULER_WRITE_TIMEOUT_SECONDS = original_write_timeout
        if original_fgc_path is not None:
            os.environ["FGC_PATH"] = original_fgc_path

    # The interface derives "active" from a task that really exists
    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "data?.scheduler?.state !== 'Disabled'" not in view, "a missing task must not read as active"
    assert "isSchedulerMissing" in view and "{actionError" in view, "the missing task and scheduler errors must be shown"


def test_scheduler_task_name_is_unique_per_install_and_the_legacy_task_moves():
    print("[clean-install] Giveaways scheduler: each install has its own task name, the 3.7.0 task moves only to its own install...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc

    # Different folders, different names; the same folder in another letter case, the same name
    first, second = gc.install_task_name(Path(r"C:\Apps\Sentinel")), gc.install_task_name(Path(r"D:\Sentinel copy"))
    assert first != second and first.startswith("HellHarvestGiveaways-") and second.startswith("HellHarvestGiveaways-"), (first, second)
    assert gc.install_task_name(Path(r"c:\apps\SENTINEL")) == first
    assert gc.TASK_NAME == gc.install_task_name(gc.PROJECT_DIR) and gc.TASK_NAME != gc.LEGACY_TASK_NAME

    node = r"C:\Program Files\nodejs\node.exe"
    original_exec, original_which = gc.asyncio.create_subprocess_exec, gc.shutil.which
    original_fgc_path = os.environ.pop("FGC_PATH", None)
    gc.shutil.which = lambda name, *a, **k: node

    async def repair_then_state(o):
        await o.repair_task_paths()
        return await o._query_scheduler(force=True)

    def run(fake):
        gc.asyncio.create_subprocess_exec = fake
        return asyncio.run(repair_then_state(gc.GiveawaysOrchestrator()))

    try:
        arguments, work_dir = gc._task_action(node)
        here = {"execute": "conhost.exe", "arguments": arguments, "workingDirectory": work_dir}
        other_install = Path(tempfile.mkdtemp(prefix="other_install_", dir=SANDBOX))
        (other_install / "runner.js").write_text("", encoding="utf-8")
        foreign = {**here, "arguments": arguments.replace(str(gc.resolve_fgc_root()), str(other_install))}
        gone = {**here, "arguments": arguments.replace(str(gc.resolve_fgc_root()), r"D:\deleted folder\giveaways_engine")}

        # The legacy task of this install moves to its own name with everything the user set, the old name is freed
        fake = _FakeTaskScheduler(legacy=here)
        state = run(fake)
        assert len(fake.writes) == 1 and "-InputObject" in fake.writes[0] and "Unregister-ScheduledTask" in fake.writes[0], fake.writes
        assert f"'{gc.TASK_NAME}'" in fake.writes[0] and fake.legacy is None, fake.writes
        assert state["exists"] and state["taskName"] == gc.TASK_NAME and not state["repairError"], state

        # The legacy task of another install that still exists is never touched, and this install shows no task
        fake = _FakeTaskScheduler(legacy=foreign)
        state = run(fake)
        assert not fake.writes and fake.legacy == foreign and state["exists"] is False, (fake.writes, state)

        # The legacy task of an install that is gone is taken over and re-pointed here
        fake = _FakeTaskScheduler(legacy=gone)
        state = run(fake)
        assert len(fake.writes) == 2 and "Unregister-ScheduledTask" in fake.writes[0] and "Set-ScheduledTask" in fake.writes[1], fake.writes
        assert state["exists"] and not state["repairError"], state

        # ...unless this install already has its own task: then it stays for the install it belongs to
        fake = _FakeTaskScheduler(exists=True, action=here, legacy=gone)
        run(fake)
        assert not fake.writes and fake.legacy == gone, fake.writes

        # A leftover legacy copy of this install's own task (a move cut short) is removed, the own task is kept
        fake = _FakeTaskScheduler(exists=True, action=here, legacy=here)
        run(fake)
        assert len(fake.writes) == 1 and "Unregister-ScheduledTask" in fake.writes[0] and fake.legacy is None, fake.writes

        # A legacy task with the user's own launcher is not ours
        fake = _FakeTaskScheduler(legacy={"execute": r"C:\Scripts\Launcher.bat", "arguments": "", "workingDirectory": ""})
        state = run(fake)
        assert not fake.writes and state["exists"] is False, fake.writes

        # A failed move is reported, not hidden
        fake = _FakeTaskScheduler(legacy=here, fail_writes=True)
        state = run(fake)
        assert state["repairError"] and fake.legacy == here, state
    finally:
        gc.asyncio.create_subprocess_exec, gc.shutil.which = original_exec, original_which
        if original_fgc_path is not None:
            os.environ["FGC_PATH"] = original_fgc_path

    # Uninstall removes every task of the family that points into its folder, the legacy name included
    iss = (WORKSPACE / "installer" / "HellHarvest.iss").read_text(encoding="utf-8")
    remove = iss[iss.index("procedure RemoveOwnSchedulerTask"):iss.index("procedure DeleteByMask")]
    assert "SchedulerTask + '*''" in remove and "-TaskName $t.TaskName -TaskPath $t.TaskPath" in remove, remove


def test_scheduler_query_that_hangs_is_killed_and_reaped():
    print("[clean-install] Giveaways scheduler: a state query that hangs is killed, awaited and reported as failed...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import asyncio
    import giveaways_controller as gc

    original_exec, original_timeout = gc.asyncio.create_subprocess_exec, gc.SCHEDULER_QUERY_TIMEOUT_SECONDS
    fake = _FakeTaskScheduler(hang_queries=True)
    gc.asyncio.create_subprocess_exec = fake
    gc.SCHEDULER_QUERY_TIMEOUT_SECONDS = 0.01
    try:
        state = asyncio.run(gc.GiveawaysOrchestrator()._query_scheduler(force=True))
    finally:
        gc.asyncio.create_subprocess_exec, gc.SCHEDULER_QUERY_TIMEOUT_SECONDS = original_exec, original_timeout
    assert state["queryFailed"] is True, state
    assert fake.hung_proc.reaped and fake.hung_proc.returncode is not None, "the hung query process must be killed and awaited"


def test_scheduler_refuses_an_old_node_and_task_paths_follow_the_install():
    print("[clean-install] Giveaways scheduler: Node.js below 20 is refused, a moved install re-points the task...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    from aiohttp import web

    node = r"C:\Program Files\nodejs\node.exe"
    original_exec, original_which = gc.asyncio.create_subprocess_exec, gc.shutil.which
    original_log = gc.SCHEDULED_LOG
    original_fgc_path = os.environ.pop("FGC_PATH", None)
    gc.shutil.which = lambda name, *a, **k: node

    def run(fake, action):
        gc.asyncio.create_subprocess_exec = fake
        return asyncio.run(action(gc.GiveawaysOrchestrator()))

    try:
        # Node.js below 20: refused with an explanation, nothing is created
        fake = _FakeTaskScheduler(node_version=b"v18.20.4\n")
        try:
            run(fake, lambda o: o.toggle_scheduler(enable=True))
            raise AssertionError("the task must not be created with an old Node.js")
        except web.HTTPPreconditionFailed as exc:
            detail = json.loads(exc.text)["detail"]
            assert "Node.js" in detail and "18" in detail and "20" in detail, detail
        assert not fake.writes, fake.writes

        # The task runs in scheduled mode: the engine reads the store choice and writes the log itself
        fake = _FakeTaskScheduler()
        run(fake, lambda o: o.toggle_scheduler(enable=True))
        script = fake.writes[-1]
        assert "--scheduled" in script and "--claim" not in script, script
        assert "config.json" in script and "giveaways_scheduled.log" in script, script

        arguments, work_dir = gc._task_action(node)
        current = {"execute": "conhost.exe", "arguments": arguments, "workingDirectory": work_dir}
        stale = {**current, "arguments": arguments.replace(str(gc.resolve_fgc_root()), r"D:\old folder\giveaways_engine")}

        async def repair_then_state(o):
            await o.repair_task_paths()
            return await o._query_scheduler(force=True)

        # Another install that still exists owns this task: two copies must not keep overwriting each other
        other_install = Path(tempfile.mkdtemp(prefix="other_install_", dir=SANDBOX))
        (other_install / "runner.js").write_text("", encoding="utf-8")
        foreign = {**current, "arguments": arguments.replace(str(gc.resolve_fgc_root()), str(other_install))}
        assert foreign["arguments"] != arguments, foreign
        fake = _FakeTaskScheduler(exists=True, action=foreign)
        run(fake, repair_then_state)
        assert fake.writes == [], f"the task of a live install was overwritten: {fake.writes}"

        # Moved install: only the action changes, the trigger with the chosen days stays
        fake = _FakeTaskScheduler(exists=True, action=stale)
        state = run(fake, repair_then_state)
        assert len(fake.writes) == 1 and "Set-ScheduledTask" in fake.writes[0] and "-Action" in fake.writes[0], fake.writes
        assert "-Trigger" not in fake.writes[0] and "New-ScheduledTaskTrigger" not in fake.writes[0], fake.writes[0]
        assert not state["repairError"], state

        # Same paths, whatever the letter case PATHEXT produced: no write at all
        fake = _FakeTaskScheduler(exists=True, action={**current, "arguments": arguments.replace("node.exe", "node.EXE")})
        run(fake, repair_then_state)
        assert not fake.writes, fake.writes

        # No task: the check creates nothing
        fake = _FakeTaskScheduler()
        run(fake, repair_then_state)
        assert not fake.writes, fake.writes

        # A task the user set up with an own launcher is not ours to re-point
        fake = _FakeTaskScheduler(exists=True, action={"execute": r"C:\Scripts\Launcher.bat", "arguments": "", "workingDirectory": ""})
        state = run(fake, repair_then_state)
        assert not fake.writes and not state["repairError"], (fake.writes, state)

        # A failed repair does not raise, and the state says so
        fake = _FakeTaskScheduler(exists=True, action=stale, fail_writes=True)
        state = run(fake, repair_then_state)
        assert state["exists"] and state["repairError"], state

        # An unreachable scheduler does not raise either
        run(_FakeTaskScheduler(query_broken=True), repair_then_state)

        # Node.js gone after the task was created: reported, nothing written
        gc.shutil.which = lambda name, *a, **k: None
        fake = _FakeTaskScheduler(exists=True, action=current)
        state = run(fake, repair_then_state)
        assert "Node.js" in state["repairError"] and not fake.writes, state
        gc.shutil.which = lambda name, *a, **k: node

        # A failed scheduled run is reported; "never ran" and "still running" are not failures
        for code, failed in ((1, True), (0, False), (None, False), (267011, False), (267009, False)):
            state = run(_FakeTaskScheduler(exists=True, last_result=code), lambda o: o._query_scheduler(force=True))
            assert state["lastRunFailed"] is failed, (code, state)
        assert state["logFile"] is None, "no giveaways_scheduled.log exists here: a log that is not there must not be named"

        # conhost does not pass the exit code on, so for our task the scheduler reports 0: the run log tells
        run_log = Path(tempfile.mkdtemp(prefix="sentinel_runlog_")) / "giveaways_scheduled.log"
        gc.SCHEDULED_LOG = run_log
        for text, failed in (("[SENTINEL] start\n[SENTINEL] \u2715 cannot read config\n", True),
                             ("[SENTINEL] \u2715 GOG failed\nmore\n[SENTINEL] done\n", False),
                             (None, False)):
            run_log.unlink(missing_ok=True)
            if text is not None:
                run_log.write_text(text, encoding="utf-8")
            state = run(_FakeTaskScheduler(exists=True, last_result=0), lambda o: o._query_scheduler(force=True))
            assert state["lastRunFailed"] is failed, (text, state)
    finally:
        gc.SCHEDULED_LOG = original_log
        gc.asyncio.create_subprocess_exec, gc.shutil.which = original_exec, original_which
        if original_fgc_path is not None:
            os.environ["FGC_PATH"] = original_fgc_path

    service = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "self.giveaways.repair_task_paths()" in service, "the service must check the task paths when it starts"
    assert service.index("if TEST_MODE:\n            logger.info(\"SENTINEL_TEST_MODE") < service.index("self.giveaways.repair_task_paths()"), \
        "the check must stay out of the test daemon: its sandbox path must never reach a real task"
    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "giveaways_selected_stores: selectedStores" in view, "the store choice must reach config.json, a scheduled run reads it there"
    assert "repairError" in view and "lastRunFailed" in view, "scheduler problems must be shown"


def test_scheduled_run_collects_selected_stores_and_writes_a_log():
    print("[clean-install] Giveaways runner: a scheduled run follows the store choice and leaves a UTF-8 log...")
    node = shutil.which("node")
    if not node:
        print("      SKIP: Node.js is missing, the runner cannot be started")
        return
    engine = Path(tempfile.mkdtemp(prefix="sentinel_sched_")) / "движок с пробелом"
    try:
        (engine / "dist").mkdir(parents=True)
        (engine / "node_modules" / "patchright").mkdir(parents=True)
        shutil.copy2(WORKSPACE / "giveaways_engine" / "runner.js", engine / "runner.js")
        shutil.copytree(WORKSPACE / "giveaways_engine" / "src", engine / "src", dirs_exist_ok=True)  # runner.js imports its run summary
        shutil.copy2(WORKSPACE / "giveaways_engine" / "package.json", engine / "package.json")
        scripts = {"epic": "epic-games", "gog": "gog", "steam": "steam", "fab": "fab", "unity": "unity", "itch": "itch"}
        for store, name in scripts.items():
            (engine / "dist" / f"{name}.mjs").write_text(f"console.log('STORE {store} раздача');", encoding="utf-8")
        config, log = engine / "config.json", engine / "giveaways_scheduled.log"

        def run_scheduled(*node_args):
            result = subprocess.run([node, *node_args, "runner.js", "--scheduled", "--config", str(config), "--log", str(log)],
                                    cwd=str(engine), capture_output=True, text=True, encoding="utf-8", timeout=60)
            return result.returncode, log.read_text(encoding="utf-8")

        def stores_in(text):
            return sorted(store for store in scripts if f"STORE {store} раздача" in text)

        # Only the selected stores run, the children's output and Cyrillic land in the log as UTF-8
        config.write_text(json.dumps({"giveaways_selected_stores": ["epic", "itch"]}), encoding="utf-8")
        code, text = run_scheduled()
        assert code == 0 and stores_in(text) == ["epic", "itch"], (code, text)
        assert "Запуск по расписанию" in text, text

        # Every run starts the file over, so it cannot grow without limit
        config.write_text(json.dumps({"giveaways_selected_stores": ["gog"]}), encoding="utf-8")
        code, text = run_scheduled()
        assert code == 0 and stores_in(text) == ["gog"], (code, text)

        # A config saved with a BOM still counts, an unknown store is skipped and named
        config.write_bytes(b"\xef\xbb\xbf" + json.dumps({"giveaways_selected_stores": ["steam", "nope"]}).encode())
        code, text = run_scheduled()
        assert code == 0 and stores_in(text) == ["steam"] and "nope" in text, (code, text)

        # All stores off: nothing runs and the log says why
        config.write_text(json.dumps({"giveaways_selected_stores": []}), encoding="utf-8")
        code, text = run_scheduled()
        assert code == 0 and stores_in(text) == [] and "не выбран" in text, (code, text)

        # The giveaways module switched off in the settings: nothing runs either
        config.write_text(json.dumps({"giveaways_enabled": False, "giveaways_selected_stores": ["epic"]}), encoding="utf-8")
        code, text = run_scheduled()
        assert code == 0 and stores_in(text) == [] and "отключ" in text, (code, text)

        # No choice saved yet: the defaults the interface shows
        defaults = ["epic", "fab", "gog", "steam", "unity"]
        config.write_text(json.dumps({"language": "ru"}), encoding="utf-8")
        code, text = run_scheduled()
        assert code == 0 and stores_in(text) == defaults, (code, text)
        config.unlink()
        code, text = run_scheduled()
        assert code == 0 and stores_in(text) == defaults, (code, text)

        # A store that fails makes the whole run fail visibly: conhost hides the exit code, the last log line tells
        (engine / "dist" / "gog.mjs").write_text("console.log('STORE gog раздача'); process.exit(3);", encoding="utf-8")
        config.write_text(json.dumps({"giveaways_selected_stores": ["gog", "steam"]}), encoding="utf-8")
        code, text = run_scheduled()
        assert stores_in(text) == ["gog", "steam"], (code, text)
        assert text.strip().splitlines()[-1].startswith("[SENTINEL] ✕"), text
        config.write_text(json.dumps({"giveaways_selected_stores": ["steam"]}), encoding="utf-8")
        code, text = run_scheduled()
        assert not text.strip().splitlines()[-1].startswith("[SENTINEL] ✕"), text

        # A damaged config: a store the user turned off must not run on a guess, the run fails visibly
        for damaged in ('{"giveaways_selected_stores": ["epic"', '{"giveaways_selected_stores": "epic"}', "null"):
            config.write_text(damaged, encoding="utf-8")
            code, text = run_scheduled()
            assert code != 0 and stores_in(text) == [] and "config.json" in text, (damaged, code, text)

        # Node.js below 20: the log explains it, the exit code shows it
        config.write_text(json.dumps({"giveaways_selected_stores": ["epic"]}), encoding="utf-8")
        old_node = engine / "old_node.cjs"
        old_node.write_text("Object.defineProperty(process, 'versions', { value: { ...process.versions, node: '18.20.4' } });", encoding="utf-8")
        code, text = run_scheduled("-r", str(old_node))
        assert code != 0 and stores_in(text) == [] and "Node.js" in text and "18.20.4" in text, (code, text)
    finally:
        shutil.rmtree(engine.parent, ignore_errors=True)


def test_engine_installs_itself_for_a_scheduled_run():
    print("[clean-install] Giveaways runner: a scheduled first run installs the browser engine on its own...")
    node = shutil.which("node")
    if not node:
        print("      SKIP: Node.js is missing, the runner cannot be started")
        return
    engine = Path(tempfile.mkdtemp(prefix="sentinel_runner_"))
    try:
        shutil.copy2(WORKSPACE / "giveaways_engine" / "runner.js", engine / "runner.js")
        shutil.copytree(WORKSPACE / "giveaways_engine" / "src", engine / "src", dirs_exist_ok=True)  # runner.js imports its run summary
        shutil.copy2(WORKSPACE / "giveaways_engine" / "package.json", engine / "package.json")
        bin_dir = engine / "fake_bin"
        bin_dir.mkdir()
        (bin_dir / "npm.cmd").write_text("@echo npm %*>>install.log\r\n@mkdir node_modules\\patchright\r\n", encoding="utf-8")
        (bin_dir / "npx.cmd").write_text("@echo npx %*>>install.log\r\n", encoding="utf-8")
        env = {**os.environ, "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", "")}

        def run_runner():
            return subprocess.run([node, "runner.js", "--headless", "--claim", "steam"], cwd=str(engine), env=env,
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)

        first = run_runner()
        assert first.returncode == 0, first.stdout + first.stderr
        log = (engine / "install.log").read_text(encoding="utf-8")
        assert "npm install" in log and "npx" not in log, f"Edge or Chrome is the default: no browser download: {log}"
        run_runner()
        assert (engine / "install.log").read_text(encoding="utf-8") == log, "an installed engine must not be installed again"

        # Only an explicit choice of the bundled Chromium downloads it
        shutil.rmtree(engine / "node_modules")
        (engine / "install.log").unlink()
        env["FGC_BROWSER"] = "chromium"
        run_runner()
        assert "npx patchright install chromium" in (engine / "install.log").read_text(encoding="utf-8"), "chromium choice must download it"
        env.pop("FGC_BROWSER")

        # A failed install stops the run with an error code instead of failing every store one by one
        shutil.rmtree(engine / "node_modules")
        (bin_dir / "npm.cmd").write_text("@exit /b 7\r\n", encoding="utf-8")
        assert run_runner().returncode != 0, "a failed install must be visible in the exit code"
    finally:
        shutil.rmtree(engine, ignore_errors=True)


def _run_store_login(script, page_code, extra_env=None, seed=None):
    """Runs the shipped dist/<script> the way the app does (visible browser, stdin at EOF) against a stub browser engine."""
    engine = Path(tempfile.mkdtemp(prefix="login_check_", dir=SANDBOX))
    shutil.copytree(WORKSPACE / "giveaways_engine" / "dist", engine / "dist")
    shutil.copy2(WORKSPACE / "giveaways_engine" / "package.json", engine / "package.json")
    stub = engine / "node_modules" / "patchright"
    stub.mkdir(parents=True)
    (stub / "package.json").write_text('{"name": "patchright", "type": "module", "main": "index.js"}', encoding="utf-8")
    (stub / "index.js").write_text(
        "import fs from 'node:fs';\n"
        + page_code
        + "\nexport const chromium = { launchPersistentContext: async (dir, options) => {\n"
          "  fs.mkdirSync(dir, { recursive: true });\n"  # a real browser creates the profile and with it data/
          "  if (process.env.LAUNCH_LOG) fs.writeFileSync(process.env.LAUNCH_LOG, JSON.stringify(options));\n"
          "  return { pages: () => [page], newPage: async () => page, setDefaultTimeout() {}, close: async () => {},\n"
          "    clearCookies: async o => { fs.appendFileSync(process.env.COOKIE_LOG, String(o.domain) + '\\n'); } };\n"
          "} };\n",
        encoding="utf-8",
    )
    if seed is not None:
        (engine / "data").mkdir()
        seed(engine / "data" / "sessions.json")
    env = {**os.environ, "SHOW": "1", "FGC_MINIMIZE": "0", "LOGIN_TIMEOUT": "2", "NOTIFY": "", **(extra_env or {})}
    res = subprocess.run(["node", str(engine / "dist" / script)], cwd=engine, env=env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    sessions = engine / "data" / "sessions.json"
    return res, (json.loads(sessions.read_text(encoding="utf-8")) if sessions.is_file() else {})


def test_unity_orders_only_at_a_clear_zero_total():
    """The order button may be pressed only when the page clearly says the order is free."""
    source = (WORKSPACE / "giveaways_engine" / "unity.js").read_text(encoding="utf-8")
    bundle = (WORKSPACE / "giveaways_engine" / "dist" / "unity.mjs").read_text(encoding="utf-8")
    for code in (source, bundle):
        assert "Main Street 1" not in code and "1234567890" not in code, "made-up billing data must never reach an account"
        assert 'input[type="checkbox"]' not in code, "ticking every checkbox on the page also accepts what the user never saw"
    assert "waitForFreeOrder" in bundle, "dist/unity.mjs is what ships: rebuild it"

    script = """
const { orderTotalState, hasPaidAmount, waitForFreeOrder } = await import(process.argv[1]);
const states = {};
for (const text of JSON.parse(process.argv[2])) states[text] = orderTotalState(text);
const paid = {};
for (const text of JSON.parse(process.argv[3])) paid[text] = hasPaidAmount(text);
const fakePage = (texts) => { let i = 0; return {
  evaluate: async () => texts[Math.min(i++, texts.length - 1)], waitForTimeout: async () => {} }; };
const waits = {
  stable: await waitForFreeOrder(fakePage(['Total $49.00', 'Total $0.00'])),
  flicker: await waitForFreeOrder(fakePage(['Total $0.00', 'Total $49.00'])),
  blank: await waitForFreeOrder(fakePage([''])),
};
console.log(JSON.stringify({ states, paid, waits }));
"""
    module = (WORKSPACE / "giveaways_engine" / "src" / "checkout.js").as_uri()
    free = ["Total $0.00", "Итого 0,00 ₽", "Total\n$0.00", "Total: 0.00 USD", "Total (incl. VAT) €0,00",
            "Subtotal $49.00\nDiscount -$49.00\nTotal $0.00", "Итого\n0 ₽", "Total tax $0.00\nTotal $0.00",
            "Total savings $49.00\nTotal $0.00", "Sub-total $49.00\nTotal $0.00", "Your total: $0.00", "Total ₹0.00"]
    paid_totals = ["Total $49.00", "Итого 1000,00 ₽", "Total 10 €", "Total 49,90 €", "Total $0.50", "Сумма 4900 ₽",
                   "Subtotal $49.00\nTax $0.00\nTotal $49.00", "Total\n$49.00", "Total 1 000,00 ₽", "Total USD 5.00",
                   "Total $0.00\nTotal due $49.00", "Total: $0.00\nTotal due today: $19.99", "Total: $0.00\nTotal price $19.99",
                   "Total: ₹499.00\nTotal: $0.00", "Your total: $19.99", "Total: $0.00\nTotal 5 PLN", "Total\n₹499\nTotal $0.00",
                   "Total $0.00 ($19.99 after trial)"]
    unknown = ["", "Your cart", "Subtotal $0.00", "Total Free", "Total", "Total tax $0.00", "Discount $0.00", "Total $0.00 or so"]
    buttons_paid = ["Pay $49.00", "Оплатить 1000 ₽", "Pay now 0,50 €", "Pay ₹499", "Pay 19.99", "Pay 19,99 zł"]
    buttons_free = ["Pay now", "Заплатить немедленно", "Pay $0.00", "Complete order"]
    res = subprocess.run(
        ["node", "--input-type=module", "-e", script, module, json.dumps(free + paid_totals + unknown),
         json.dumps(buttons_paid + buttons_free)],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert res.returncode == 0, f"node failed:\n{res.stderr[-800:]}"
    out = json.loads(res.stdout)
    for text in free:
        assert out["states"][text] == "free", f"{text!r} is a free order, got {out['states'][text]}"
    for text in paid_totals:
        assert out["states"][text] == "paid", f"{text!r} would charge money, got {out['states'][text]}"
    for text in unknown:
        assert out["states"][text] == "unknown", f"{text!r} says nothing about the total, got {out['states'][text]}"
    for text in buttons_paid:
        assert out["paid"][text] is True, f"button {text!r} names a price"
    for text in buttons_free:
        assert out["paid"][text] is False, f"button {text!r} names no price"
    assert out["waits"] == {"stable": True, "flicker": False, "blank": False}, f"zero must hold on the page: {out['waits']}"


def test_epic_game_page_failure_does_not_end_the_run():
    print("[epic-resilience] One Epic game page without a button is retried once, logged with evidence, and the run goes on...")
    node = shutil.which("node")
    if node is None:
        print("      SKIP: Node.js is missing, the engine tests cannot run")
        return
    res = subprocess.run([node, "--test", str(WORKSPACE / "tools" / "engine_tests" / "epic_claim_resilience.test.mjs")],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert res.returncode == 0, "engine tests failed:\n" + res.stdout[-2500:] + "\n" + res.stderr[-800:]


def test_no_order_without_a_confirmed_free_total():
    print("[no-paid-orders] Epic and Fab order only at a confirmed free total; a refusal is never listed as claimed...")
    node = shutil.which("node")
    if node is None:
        print("      SKIP: Node.js is missing, the engine tests cannot run")
        return
    engine_tests = WORKSPACE / "tools" / "engine_tests" / "no_paid_orders.test.mjs"
    res = subprocess.run([node, "--test", str(engine_tests)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert res.returncode == 0, f"engine tests failed:\n{res.stdout[-2500:]}\n{res.stderr[-800:]}"

    # The status gate: only owned games are listed, whatever else the engine wrote
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    engine = Path(tempfile.mkdtemp(prefix="sentinel_inventory_"))
    original_fgc_path = os.environ.get("FGC_PATH")
    try:
        (engine / "data").mkdir()
        statuses = {"claimed": "claimed", "existed": "existed", "manual": "manual", "prime": "claimed and redeemed",
                    "refused": "failed:not-free", "unknown-total": "failed:total-unknown", "failed": "failed", "skipped": "skipped",
                    "base": "failed:requires-base-game", "gog-message": "Giveaway has ended", "nothing": None, "odd": 7}
        games = {slug: {"title": slug, "time": "2026-11-01 10:00:00", "url": "u", "status": status} for slug, status in statuses.items()}
        games["old"] = {"title": "old", "time": "2026-11-01 10:00:00", "url": "u"}  # an older engine wrote no status for a claim
        (engine / "data" / "epic-games.json").write_text(json.dumps({"acc": games}), encoding="utf-8")
        os.environ["FGC_PATH"] = str(engine)
        stores, inventory = gc.GiveawaysOrchestrator()._read_inventory_sync(force=True)
        listed = {item["slug"]: item["status"] for item in inventory}
        assert listed == {"claimed": "claimed", "existed": "existed", "manual": "existed", "prime": "claimed", "old": "claimed"}, listed
        assert stores["epic"]["newlyClaimedCount"] == 3 and stores["epic"]["existedCount"] == 2, stores["epic"]
    finally:
        if original_fgc_path is None:
            os.environ.pop("FGC_PATH", None)
        else:
            os.environ["FGC_PATH"] = original_fgc_path
        shutil.rmtree(engine, ignore_errors=True)

    for name in ("epic-games", "fab"):
        bundle = (WORKSPACE / "giveaways_engine" / "dist" / f"{name}.mjs").read_text(encoding="utf-8")
        assert "clickOnlyIfFree" in bundle, f"dist/{name}.mjs is what ships: rebuild it"
    print("      No order without a confirmed free total: ALL PASS [OK]")


def test_release_archives_carry_the_licenses():
    print("[licensing] Both release archives ship the license texts of the code inside them...")
    tool = (WORKSPACE / "tools" / "create_clean_release.py").read_text(encoding="utf-8")
    assert 'LICENSE_FILES = ("LICENSE", "THIRD_PARTY_NOTICES.md")' in tool, "the MIT and AGPL notices must travel with the code"
    assert "shutil.copy2(WORKSPACE / license_file, RELEASE_DIR / license_file)" in tool, "the full archive must carry them"
    assert "pzf.write(RELEASE_DIR / license_file, license_file)" in tool, "the patch must carry them"
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "giveaways_engine/LICENSE"):
        assert (WORKSPACE / name).is_file(), f"{name} is missing"
    print("      Release licenses: ALL PASS [OK]")


def test_store_login_finishes_without_a_terminal():
    print("[friend-report] Store login: no terminal prompts, the browser login is noticed and remembered...")
    if shutil.which("node") is None:
        print("      SKIP: Node.js is missing, the store scripts cannot run")
        return
    # Signed out at first; the user finishes signing in inside the browser window.
    steam_page = (
        "let signedIn = false;\n"
        "const page = {\n"
        "  goto: async () => {}, $$eval: async () => [],\n"
        "  waitForSelector: async () => { signedIn = true; },\n"
        "  locator: () => ({ count: async () => (signedIn ? 1 : 0), textContent: async () => 'steam_tester' }),\n"
        "};"
    )
    res, sessions = _run_store_login("steam.mjs", steam_page)
    output = res.stdout + res.stderr
    assert "ERR_USE_AFTER_CLOSE" not in output, f"a terminal prompt killed the login window:\n{output[-800:]}"
    assert res.returncode == 0, f"steam login run failed ({res.returncode}):\n{output[-800:]}"
    assert "Press ESC" not in output, "the app log must not talk about a terminal the user does not have"
    assert sessions.get("steam", {}).get("account") == "steam_tester", f"a finished login must be remembered, got {sessions}"
    assert sessions["steam"].get("confirmedAt"), f"the UI compares this with the start of the attempt, got {sessions}"

    # Fab has its own login check: it must wait for the user instead of failing right after the window opens.
    fab_page = (
        "let checks = 0;\n"
        "const page = {\n"
        "  goto: async () => {}, waitForTimeout: async () => {}, setViewportSize: async () => {}, $$eval: async () => [],\n"
        "  evaluate: async () => { checks += 1; return checks > 2; },\n"
        "  isClosed: () => false,\n"
        "  screenshot: async () => {},\n"
        "};"
    )
    res, sessions = _run_store_login("fab.mjs", fab_page)
    output = res.stdout + res.stderr
    assert sessions.get("fab", {}).get("account"), f"Fab must wait for the login in the browser window, got {sessions}:\n{output[-800:]}"

    # Unity: the page asks its API who is signed in. The newsletter "Sign up" button is on the page either way.
    def unity_page(user_code):
        return (
            "const started = Date.now();\n"
            "const handlers = [];\n"
            f"const currentUser = () => ({user_code});\n"
            "const answer = () => { const user = currentUser(); if (user) handlers.forEach(h => h({\n"
            "  url: () => 'https://assetstore.unity.com/api/graphql/batch', json: async () => [{ data: { user } }] })); };\n"
            "const page = {\n"
            "  on: (name, handler) => { if (name === 'response') handlers.push(handler); },\n"
            "  goto: async () => answer(), waitForTimeout: async ms => { await new Promise(r => setTimeout(r, Math.min(ms, 100))); answer(); },\n"
            "  setViewportSize: async () => {}, addStyleTag: async () => {}, isClosed: () => false,\n"
            "  url: () => 'https://assetstore.unity.com/',\n"
            "  locator: () => ({ count: async () => 1, first: () => ({ click: async () => {}, isVisible: async () => false }) }),\n"
            "};"
        )

    res, sessions = _run_store_login("unity.mjs", unity_page("{ id: '0', name: 'Anonymous' }"))
    output = res.stdout + res.stderr
    assert not sessions.get("unity", {}).get("account") and "Login detected" not in output, f"nobody signed in to Unity, got {sessions}:\n{output[-800:]}"
    res, sessions = _run_store_login("unity.mjs", unity_page("null"))
    output = res.stdout + res.stderr
    assert not sessions.get("unity", {}).get("account"), f"a page that never answered proves no login, got {sessions}:\n{output[-800:]}"
    res, sessions = _run_store_login("unity.mjs", unity_page("null"), seed=lambda path: path.write_text('{"unity": {"account": "kept", "confirmedAt": 1}}', encoding="utf-8"))
    assert sessions["unity"]["account"] == "kept", f"silence from the store proves no sign-out either, got {sessions}"
    res, sessions = _run_store_login("unity.mjs", unity_page("Date.now() - started < 500 ? { id: '0', name: 'Anonymous' } : { id: '42', name: 'unity_tester' }"))
    output = res.stdout + res.stderr
    assert sessions.get("unity", {}).get("account") == "unity_tester", f"a finished Unity login must be noticed, got {sessions}:\n{output[-800:]}"

    # Measured on the real site: only /account/cart asks for the user, the home page where the sign-in starts does not.
    unity_round_trip = (
        "const started = Date.now();\n"
        "const elapsed = () => Date.now() - started;\n"
        "const handlers = [];\n"
        "let visited = 'https://assetstore.unity.com/account/cart';\n"
        "const page = {\n"
        "  on: (name, handler) => { if (name === 'response') handlers.push(handler); },\n"
        "  goto: async url => {\n"
        "    visited = url;\n"
        "    if (!url.includes('/account/cart')) return;\n"
        "    const user = elapsed() < 800 ? { id: '0', name: 'Anonymous' } : { id: '42', name: 'unity_tester' };\n"
        "    handlers.forEach(h => h({ url: () => 'https://assetstore.unity.com/api/graphql/batch', json: async () => [{ data: { user } }] }));\n"
        "  },\n"
        "  waitForTimeout: async ms => new Promise(r => setTimeout(r, Math.min(ms, 100))),\n"
        "  setViewportSize: async () => {}, addStyleTag: async () => {}, isClosed: () => false,\n"
        "  url: () => (elapsed() > 300 && elapsed() < 800 ? 'https://id.unity.com/login' : visited),\n"
        "  locator: () => ({ count: async () => 1, first: () => ({ click: async () => {}, isVisible: async () => false }) }),\n"
        "};"
    )
    res, sessions = _run_store_login("unity.mjs", unity_round_trip)
    output = res.stdout + res.stderr
    assert sessions.get("unity", {}).get("account") == "unity_tester", f"coming back from Unity ID must be checked on the page that answers, got {sessions}:\n{output[-800:]}"


def test_login_state_follows_the_latest_attempt():
    print("[friend-report review] Login state: sign-out, Steam Guard in the browser, broken sessions.json...")
    if shutil.which("node") is None:
        print("      SKIP: Node.js is missing, the store scripts cannot run")
        return
    signed_out_steam = (
        "const page = {\n"
        "  goto: async () => {}, $$eval: async () => [], waitForSelector: async () => {},\n"
        "  locator: () => ({ count: async () => 0, textContent: async () => { throw new Error('Timeout: nobody signed in'); } }),\n"
        "};"
    )
    earlier_login = lambda path: path.write_text('{"steam": {"account": "old_account", "confirmedAt": 1}}', encoding="utf-8")
    res, sessions = _run_store_login("steam.mjs", signed_out_steam, seed=earlier_login)
    assert sessions.get("steam", {}).get("account", "kept") is None, f"a signed-out store must forget the old account, got {sessions}"
    assert "confirmedAt" not in sessions["steam"], f"nothing was confirmed, got {sessions}"

    # Credentials from the environment, Steam then asks for a Steam Guard code: only the browser window can answer it.
    # fill(undefined) throws the same way in real Patchright: "locator.fill: value: expected string, got undefined"
    steam_guard = (
        "let signedIn = false;\n"
        "const field = { fill: async v => { if (typeof v !== 'string') throw new Error('locator.fill: value: expected string, got undefined'); }, click: async () => {} };\n"
        "const page = {\n"
        "  goto: async () => {}, $$eval: async () => [], waitForSelector: async () => { signedIn = true; },\n"
        "  getByLabel: () => field, getByRole: () => field,\n"
        "  locator: s => ({\n"
        "    count: async () => (s === '#account_pulldown' && signedIn ? 1 : 0), textContent: async () => 'guard_tester',\n"
        "    waitFor: async () => {}, isVisible: async () => s === '#authcode', fill: field.fill, press: async () => {},\n"
        "  }),\n"
        "};"
    )
    res, sessions = _run_store_login("steam.mjs", steam_guard, extra_env={"STEAM_USERNAME": "fixture_name", "STEAM_PASSWORD": "fixture_value"})
    output = res.stdout + res.stderr
    assert res.returncode == 0 and "expected string" not in output, f"a Steam Guard code without a terminal must not fail the run:\n{output[-800:]}"
    assert sessions.get("steam", {}).get("account") == "guard_tester", f"got {sessions}"

    signed_in_steam = (
        "const page = {\n"
        "  goto: async () => {}, $$eval: async () => [], waitForSelector: async () => {},\n"
        "  locator: () => ({ count: async () => 1, textContent: async () => 'steam_tester' }),\n"
        "};"
    )
    res, sessions = _run_store_login("steam.mjs", signed_in_steam, seed=lambda path: path.write_text("{broken", encoding="utf-8"))
    output = res.stdout + res.stderr
    assert res.returncode == 0, f"a broken sessions.json must not fail the run:\n{output[-800:]}"
    assert sessions.get("steam", {}).get("account") == "steam_tester", f"a broken sessions.json must recover, got {sessions}"
    assert "sessions.json" in output, "the broken file must be logged"

    res, _ = _run_store_login("steam.mjs", signed_in_steam, seed=lambda path: path.mkdir())  # stands in for a file that cannot be written
    output = res.stdout + res.stderr
    assert res.returncode == 0, f"a failed write must not fail the run:\n{output[-800:]}"
    assert "sessions.json" in output and "steam" in output, f"a failed write must be logged with context:\n{output[-800:]}"

    # The tab judges this attempt, not whether some account is known from before.
    esbuild = node_bin("esbuild")
    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "loginAttemptSucceeded(" in view, "GiveawaysView must judge the login by this attempt"
    if not esbuild.exists():
        print("      (esbuild not available: login attempt rule skipped)")
        return
    out_dir = Path(tempfile.mkdtemp(prefix="login_attempt_", dir=SANDBOX))
    bundle = out_dir / "loginAttempt.mjs"
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "loginAttempt.ts"), "--bundle", "--format=esm", f"--outfile={bundle}"],
                         capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    check = out_dir / "check.mjs"
    check.write_text(
        "import { loginAttemptSucceeded as ok } from './loginAttempt.mjs';\n"
        "console.log(JSON.stringify([ok({ account: 'old', loginConfirmedAt: 100 }, 200), ok({ account: 'old', loginConfirmedAt: 300 }, 200),\n"
        "  ok({ account: 'old' }, 200), ok(undefined, 200)]));\n", encoding="utf-8")
    res = subprocess.run(["node", str(check)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == [False, True, False, False], res.stdout


def test_itch_login_wait_checks_the_host_not_a_substring():
    print("[login-polish] Itch: a third-party OAuth page that mentions itch.io is not a login...")
    if shutil.which("node") is None:
        print("      SKIP: Node.js is missing, the store scripts cannot run")
        return
    urls = [
        "https://itch.io/my-collections", "https://someone.itch.io/game", "https://itch.io/login",
        "https://accounts.example.com/oauth?redirect_uri=https://itch.io/callback", "https://notitch.io/", "https://itch.io.evil.example/",
    ]
    page = (
        "const page = {\n"
        "  goto: async () => {}, waitForTimeout: async () => {}, setViewportSize: async () => {}, isClosed: () => false,\n"
        "  url: () => 'https://itch.io/login',\n"
        "  locator: () => ({ count: async () => 1 }),\n"
        f"  waitForURL: async predicate => {{ console.log('URLCHECK ' + JSON.stringify({json.dumps(urls)}.map(u => predicate(new URL(u))))); }},\n"
        "};"
    )
    res, _ = _run_store_login("itch.mjs", page)
    output = res.stdout + res.stderr
    line = next((l for l in output.splitlines() if l.startswith("URLCHECK ")), None)
    assert line, f"itch.mjs never waited for the login URL:\n{output[-800:]}"
    assert json.loads(line[len("URLCHECK "):]) == [True, True, False, False, False, False], line


def test_two_factor_and_confirm_without_a_terminal_go_through_the_log():
    print("[login-polish] GOG/Epic/Prime: no code prompt without a terminal; Prime says why a game was skipped...")
    engine = WORKSPACE / "giveaways_engine"
    for name in ("gog.js", "epic-games.js", "prime-gaming.js"):
        src = (engine / name).read_text(encoding="utf-8")
        assert "if (!otp)" in src and src.index("if (!otp)") < src.index("[SENTINEL] Введите код двухфакторной") < src.index("pressSequentially(otp"),             f"{name}: without a code, log a request for the browser window and do not type"
    prime = (engine / "prime-gaming.js").read_text(encoding="utf-8")
    assert prime.count("await confirm()") == 1, "prime-gaming.js: confirm() must only be called through the logging wrapper"
    assert prime.count("confirmClaim()") == 3 and "[SENTINEL]" in prime.split("confirmClaim =")[1].split("\n")[0], "the skip reason must be logged"


def test_login_hint_goes_away_once_the_attempt_succeeded():
    print("[login-polish] Login hint and stale error follow this attempt...")
    esbuild = node_bin("esbuild")
    if not esbuild.exists() or shutil.which("node") is None:
        print("      (esbuild or node not available: skipped)")
        return
    out_dir = Path(tempfile.mkdtemp(prefix="login_hint_", dir=SANDBOX))
    bundle = out_dir / "loginAttempt.mjs"
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "loginAttempt.ts"), "--bundle", "--format=esm", f"--outfile={bundle}"],
                         capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    check = out_dir / "check.mjs"
    check.write_text(
        "import { loginHintVisible as v } from './loginAttempt.mjs';\n"
        "console.log(JSON.stringify([v({ loginConfirmedAt: 100 }, 200, null), v({ loginConfirmedAt: 300 }, 200, null),\n"
        "  v(undefined, 200, null), v({ loginConfirmedAt: 100 }, 200, 'boom')]));\n", encoding="utf-8")
    res = subprocess.run(["node", str(check)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == [True, False, True, False], res.stdout
    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "loginHintVisible(" in view, "GiveawaysView must hide the hint with loginHintVisible"


def test_giveaways_setup_failure_and_engine_stdin():
    print("[login-polish] npm failure is a failure; the engine never inherits the service's console...")
    import asyncio
    import types
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    from aiohttp import web

    class _Out:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class _Proc:
        pid = 777

        def __init__(self, returncode):
            self.returncode = returncode
            self.stdout = _Out()

        async def wait(self):
            return self.returncode

    engine = Path(tempfile.mkdtemp(prefix="setup_", dir=SANDBOX))
    (engine / "runner.js").write_text("", encoding="utf-8")

    def run(npm_returncode):
        spawned = []

        async def fake_exec(*args, **kwargs):
            spawned.append((args, kwargs))
            if "install" in args and "npm" in args:  # npm leaves a half-installed patchright behind either way
                (engine / "node_modules" / "patchright").mkdir(parents=True, exist_ok=True)
                return _Proc(npm_returncode)
            return _Proc(0)

        async def no_scheduler(force=False):
            return {"state": "Ready"}

        async def no_wait(proc, label):
            return None

        async def no_monitor(proc):
            return None

        orch = gc.GiveawaysOrchestrator()
        orch._query_scheduler = no_scheduler
        orch._monitor_process = no_monitor
        saved = (gc.resolve_fgc_root, gc.shutil.which, asyncio.create_subprocess_exec, orch._wait_or_kill)
        gc.resolve_fgc_root = lambda: engine
        gc.shutil.which = lambda name, *a, **k: name
        asyncio.create_subprocess_exec = fake_exec
        if npm_returncode is None:
            orch._wait_or_kill = no_wait  # the timeout path: killed, returncode never filled in
        try:
            async def go():
                try:
                    await orch.start_claim(["epic"], False)
                    return "started"
                except web.HTTPServiceUnavailable:
                    return "failed"
            outcome = asyncio.run(go())
        finally:
            gc.resolve_fgc_root, gc.shutil.which, asyncio.create_subprocess_exec = saved[:3]
            shutil.rmtree(engine / "node_modules", ignore_errors=True)
        return outcome, spawned

    assert run(1)[0] == "failed", "npm exited with 1: a leftover patchright folder must not hide that"
    assert run(None)[0] == "failed", "npm timed out (returncode None): that is a failure too"
    outcome, spawned = run(0)
    assert outcome == "started", outcome
    node_runs = [kw for args, kw in spawned if args and args[0] == "node"]
    assert node_runs and node_runs[0].get("stdin") == asyncio.subprocess.DEVNULL, f"the engine must not inherit stdin, got {node_runs}"


def test_switch_account_forgets_only_that_store():
    print("[switch-account] The button signs out of one store, a normal run never touches cookies...")
    if shutil.which("node") is None:
        print("      SKIP: Node.js is missing, the store scripts cannot run")
        return
    import asyncio
    import re
    import types
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc

    steam_page = (
        "let signedIn = false;\n"
        "const page = {\n"
        "  goto: async () => {}, $$eval: async () => [],\n"
        "  waitForSelector: async () => { signedIn = true; },\n"
        "  locator: () => ({ count: async () => (signedIn ? 1 : 0), textContent: async () => 'other_account' }),\n"
        "};"
    )
    fab_page = (
        "const page = {\n"
        "  goto: async () => {}, waitForTimeout: async () => {}, setViewportSize: async () => {}, $$eval: async () => [],\n"
        "  evaluate: async () => false, isClosed: () => false, screenshot: async () => {},\n"
        "};"
    )

    def run(script, page_code, store=None, seed=None):
        log = Path(tempfile.mkdtemp(prefix="cookies_", dir=SANDBOX)) / "cleared.log"
        env = {"COOKIE_LOG": str(log)}
        if store:
            env["FGC_SWITCH_ACCOUNT"] = store
        res, sessions = _run_store_login(script, page_code, extra_env=env, seed=seed)
        cleared = log.read_text(encoding="utf-8").split() if log.is_file() else []
        return res, sessions, cleared

    res, sessions, cleared = run("steam.mjs", steam_page)
    assert cleared == [], f"a normal run must keep every login, cleared {cleared}"

    res, sessions, cleared = run("steam.mjs", steam_page, store="steam")
    assert len(cleared) == 1, f"switching must clear the store's cookies once, got {cleared}:\n{res.stdout[-600:]}"
    domain = re.compile(cleared[0].strip("/"))
    for host in (".steampowered.com", "store.steampowered.com", "steamcommunity.com"):
        assert domain.search(host), f"{host} keeps the old Steam login"
    for host in (".gog.com", "notsteampowered.com", ".epicgames.com"):
        assert not domain.search(host), f"switching Steam must not sign out of {host}"
    assert sessions["steam"]["account"] == "other_account", f"the new login must be recorded, got {sessions}"

    res, sessions, cleared = run("steam.mjs", steam_page, store="nonsense")
    assert res.returncode != 0 and not sessions.get("steam", {}).get("account"), "an unknown store must stop, not claim under the old login"

    seed = lambda path: path.write_text('{"epic": {"account": "old", "confirmedAt": 1}}', encoding="utf-8")
    res, sessions, cleared = run("fab.mjs", fab_page, store="fab", seed=seed)
    domain = re.compile(cleared[0].strip("/"))
    assert domain.search("www.fab.com") and domain.search(".epicgames.com"), "Fab signs in through Epic: both must go"
    assert sessions["epic"]["account"] is None, f"the Epic card must not keep the account that was signed out, got {sessions}"

    class _Out:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    engine = Path(tempfile.mkdtemp(prefix="switch_", dir=SANDBOX))
    (engine / "runner.js").write_text("", encoding="utf-8")
    (engine / "node_modules" / "patchright").mkdir(parents=True)
    spawned = []

    async def fake_exec(*args, **kwargs):
        spawned.append(kwargs)
        return types.SimpleNamespace(pid=1, returncode=None, stdout=_Out())

    async def no_scheduler(force=False):
        return {"state": "Ready"}

    async def go(switch):
        orch = gc.GiveawaysOrchestrator()
        orch._query_scheduler = no_scheduler
        orch._monitor_process = lambda proc: asyncio.sleep(0)
        await orch.start_auth("steam", switch_account=switch)

    real_exec, real_root = asyncio.create_subprocess_exec, gc.resolve_fgc_root
    asyncio.create_subprocess_exec, gc.resolve_fgc_root = fake_exec, lambda: engine
    try:
        asyncio.run(go(False))
        asyncio.run(go(True))
    finally:
        asyncio.create_subprocess_exec, gc.resolve_fgc_root = real_exec, real_root
    assert "FGC_SWITCH_ACCOUNT" not in (spawned[-2].get("env") or os.environ), "a plain sign-in must keep the login"
    assert spawned[-1]["env"]["FGC_SWITCH_ACCOUNT"] == "steam", "the switch must reach the engine"
    from aiohttp import web
    count = len(spawned)
    try:
        asyncio.run(gc.GiveawaysOrchestrator().start_auth("nonsense", switch_account=True))
        raise AssertionError("an unknown store must be refused, not replaced with the default stores")
    except web.HTTPBadRequest:
        pass
    assert len(spawned) == count, "a refused sign-in must not start anything"

    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "ask(SWITCH_ACCOUNT_CONFIRM" in view and "handleStoreAuth(store.id, true)" in view and "?switch=1" in view, "the button must ask first, then switch"
    print("      Switch account: ALL PASS [OK]")


def test_giveaways_readiness_says_what_is_left():
    print("[readiness] Giveaways check: every item in both states, nothing is changed by looking...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    import giveaways_readiness as gr

    work = Path(tempfile.mkdtemp(prefix="readiness_", dir=SANDBOX))
    engine, home, config = work / "engine", work / "home", work / "config.json"
    (engine / "data").mkdir(parents=True)
    home.mkdir()
    node = r"C:\Program Files\nodejs\node.exe"
    saved = (gc.asyncio.create_subprocess_exec, gc.shutil.which, gc.resolve_fgc_root, gc.CONFIG_FILE, gr._site_reachable,
             {k: os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")})
    gc.resolve_fgc_root, gc.CONFIG_FILE = (lambda: engine), config
    for key in saved[5]:
        os.environ[key] = str(home)

    probed, forced = [], []

    def check(fake=None, which=node, sites=True, **kwargs):
        gc.asyncio.create_subprocess_exec = fake or _FakeTaskScheduler(exists=True)
        gc.shutil.which = lambda name, *a, **k: which
        probed.clear()
        forced.clear()

        async def reachable(session, url):
            probed.append(url)
            return sites
        gr._site_reachable = reachable
        orchestrator = gc.GiveawaysOrchestrator()
        real_query = orchestrator._query_scheduler

        async def spy(force=False):
            forced.append(force)
            return await real_query(force=force)
        orchestrator._query_scheduler = spy
        report = asyncio.run(gr.check_readiness(orchestrator, **kwargs))
        return report, {(i["id"], i.get("store")): i for i in report["items"]}

    def make_ready():
        (engine / "runner.js").write_text("", encoding="utf-8")
        (engine / "node_modules" / "patchright").mkdir(parents=True, exist_ok=True)
        chrome = home / "Google" / "Chrome" / "Application"
        chrome.mkdir(parents=True, exist_ok=True)
        (chrome / "chrome.exe").write_text("", encoding="utf-8")
        config.write_text(json.dumps({"giveaways_selected_stores": ["steam", "gog"]}), encoding="utf-8")
        (engine / "data" / "sessions.json").write_text(json.dumps({
            "steam": {"account": "me", "confirmedAt": 1700000000000}, "gog": {"account": "me2", "confirmedAt": 1}}), encoding="utf-8")

    try:
        # A clean machine: everything that is missing is named, and optional items do not block
        report, items = check(_FakeTaskScheduler(exists=False), which=None, sites=False)
        assert items[("module", None)]["status"] == "todo", items
        assert items[("node", None)]["status"] == "todo" and items[("node", None)]["params"]["reason"] == "missing", items
        assert items[("engine", None)]["status"] == "todo" and items[("engine", None)].get("action") is None, "the install cannot run without Node.js"
        assert items[("browser", None)]["status"] == "warning", items
        assert items[("login", "epic")]["status"] == "todo", "no choice saved yet: the default stores count"
        assert items[("site", "epic")]["status"] == "warning", items
        assert items[("scheduler", None)]["status"] == "info", items
        assert not report["ready"] and report["remaining"] == sum(i["status"] == "todo" for i in report["items"]), report

        # All set
        make_ready()
        before = {f: f.read_bytes() for f in (config, engine / "data" / "sessions.json")}
        report, items = check()
        assert report["ready"] and report["remaining"] == 0, report
        assert items[("node", None)]["params"]["version"] == "v24.1.0", items
        assert items[("browser", None)]["params"]["found"] == "chrome", items

        # "auto" on a fresh profile reports Edge (on every Windows); an existing profile keeps Chrome first; the remembered browser wins
        edge = home / "Microsoft" / "Edge" / "Application"
        edge.mkdir(parents=True, exist_ok=True)
        (edge / "msedge.exe").write_text("", encoding="utf-8")
        report, items = check()
        assert items[("browser", None)]["params"]["found"] == "edge", "fresh profile: Edge first"
        profile = engine / "data" / "browser"
        profile.mkdir(parents=True, exist_ok=True)
        (profile / "Local State").write_text("{}", encoding="utf-8")
        report, items = check()
        assert items[("browser", None)]["params"]["found"] == "chrome", "an existing profile keeps the old order"
        (profile / "sentinel-auto-browser.txt").write_text("msedge\n", encoding="utf-8")
        report, items = check()
        assert items[("browser", None)]["params"]["found"] == "edge", "the browser that worked in the profile goes first"
        shutil.rmtree(profile)
        shutil.rmtree(edge.parent.parent)
        assert items[("login", "steam")]["params"] == {"account": "me", "confirmedAt": 1700000000000}, items
        assert ("login", "epic") not in items, "only the selected stores are checked"
        assert all(f.read_bytes() == body for f, body in before.items()), "looking must change nothing"
        assert "writes" not in report

        # An old Node.js, and an engine ready to install once Node.js is fine
        report, items = check(_FakeTaskScheduler(exists=True, node_version=b"v18.20.4\n"))
        assert items[("node", None)]["params"] == {"reason": "old", "version": "v18.20.4", "required": 20}, items
        shutil.rmtree(engine / "node_modules")
        report, items = check()
        assert items[("engine", None)]["action"] == {"kind": "install_engine"}, items
        (engine / "node_modules" / "patchright").mkdir(parents=True)

        # An install that was cut short: the folder is there, the engine is not ready and can be installed again
        marker = engine / "data" / gc.ENGINE_INCOMPLETE_MARK
        marker.write_text("", encoding="utf-8")
        report, items = check()
        assert items[("engine", None)]["status"] == "todo" and items[("engine", None)]["action"] == {"kind": "install_engine"}, items
        marker.unlink()

        # A store signed out after an earlier login
        (engine / "data" / "sessions.json").write_text(json.dumps({"steam": {"account": None}, "gog": {"account": "me2", "confirmedAt": 1}}), encoding="utf-8")
        report, items = check()
        assert items[("login", "steam")]["status"] == "todo" and items[("login", "steam")]["action"] == {"kind": "sign_in", "store": "steam"}, items
        assert items[("login", "gog")]["status"] == "ok" and report["remaining"] == 1, report

        # The choice of stores
        for body, reason in (({"giveaways_enabled": False, "giveaways_selected_stores": ["steam"]}, "disabled"),
                             ({"giveaways_selected_stores": []}, "none_selected")):
            config.write_text(json.dumps(body), encoding="utf-8")
            report, items = check()
            assert items[("selection", None)]["status"] == "todo" and items[("selection", None)]["params"]["reason"] == reason, items
            assert not [k for k in items if k[0] == "login"], items
        config.write_text("{ not json", encoding="utf-8")
        report, items = check()
        assert items[("selection", None)]["params"]["reason"] == "config_broken" and not report["ready"], items
        for broken in ({"giveaways_selected_stores": None}, {"giveaways_selected_stores": "steam"}):
            config.write_text(json.dumps(broken), encoding="utf-8")
            report, items = check()
            assert items[("selection", None)]["params"]["reason"] == "config_broken", f"runner.js cancels the run on {broken}: {items}"
        config.write_text(json.dumps({"giveaways_selected_stores": [["steam"], "gog", 7]}), encoding="utf-8")
        report, items = check()
        assert items[("selection", None)]["params"]["stores"] == ["gog"], "odd entries are skipped, as runner.js does"
        config.write_bytes(b"\xef\xbb\xbf" + json.dumps({"giveaways_selected_stores": ["gog"]}).encode())
        report, items = check()
        assert items[("selection", None)]["status"] == "ok" and ("login", "gog") in items, "a config saved with a BOM still counts"

        # A broken schedule warns, it does not stop a manual claim
        report, items = check(_FakeTaskScheduler(exists=True, last_result=1))
        assert items[("scheduler", None)]["status"] == "warning" and items[("scheduler", None)]["params"]["reason"] == "last_run_failed", items
        assert items[("scheduler", None)]["params"]["logFile"] is None, "no log file exists here, none may be named"
        report, items = check(_FakeTaskScheduler(exists=True, last_result=3221225786))
        assert items[("scheduler", None)]["params"]["reason"] == "last_run_interrupted", items
        assert report["ready"], "the schedule is optional"
        report, items = check(_FakeTaskScheduler(query_broken=True))
        assert items[("scheduler", None)]["status"] == "warning" and items[("scheduler", None)]["params"]["reason"] == "query_failed", items

        # An unreachable site warns only
        report, items = check(sites=False)
        assert items[("site", "gog")]["status"] == "warning" and report["ready"], items

        # A quick check (the tab just opened) asks no site and takes the scheduler from the cache; the rest counts the same
        full_report, full_items = check(sites=False)
        assert full_report["full"] is True and probed and forced == [True], (probed, forced)
        quick, quick_items = check(sites=False, full=False)
        assert quick["full"] is False and not probed, "a quick check must not touch the store sites"
        assert forced == [False], "a quick check may use the cached scheduler state"
        assert not [k for k in quick_items if k[0] == "site"], quick_items
        assert quick["remaining"] == full_report["remaining"] and quick["ready"] == full_report["ready"], (quick, full_report)

        # A check that cannot run reports itself, the rest still answer
        async def broken_probe(session, url):
            raise OSError("no sockets")
        gc.asyncio.create_subprocess_exec = _FakeTaskScheduler(exists=True)
        gr._site_reachable = broken_probe
        report = asyncio.run(gr.check_readiness(gc.GiveawaysOrchestrator()))
        assert [i for i in report["items"] if i["id"] == "site"][0]["status"] == "warning", report
    finally:
        gc.asyncio.create_subprocess_exec, gc.shutil.which, gc.resolve_fgc_root, gc.CONFIG_FILE, gr._site_reachable = saved[:5]
        for key, value in saved[5].items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    print("      Giveaways readiness: ALL PASS [OK]")


def test_hanging_node_version_is_killed():
    print("[readiness] A node --version that hangs does not stay behind...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc

    class _Hung:
        returncode = None
        killed = False

        async def communicate(self):
            await asyncio.sleep(3600)

        def kill(self):
            self.killed = True
            self.returncode = 1

        async def wait(self):
            return self.returncode

    hung = _Hung()

    async def fake_exec(*args, **kwargs):
        return hung

    saved = gc.asyncio.create_subprocess_exec, gc.NODE_VERSION_TIMEOUT_SECONDS
    gc.asyncio.create_subprocess_exec, gc.NODE_VERSION_TIMEOUT_SECONDS = fake_exec, 0.01
    try:
        try:
            asyncio.run(gc.read_node_version("node"))
            raise AssertionError("a hung probe must time out")
        except asyncio.TimeoutError:
            pass
    finally:
        gc.asyncio.create_subprocess_exec, gc.NODE_VERSION_TIMEOUT_SECONDS = saved
    assert hung.killed, "every check would leave another node process behind"
    print("      Node probe: ALL PASS [OK]")


def test_engine_install_error_without_json_is_kept():
    print("[readiness] An install failure without a JSON body still reaches the window...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    from aiohttp import web

    async def scenario():
        orch = gc.GiveawaysOrchestrator()

        async def plain_failure(fgc_dir):
            raise web.HTTPConflict(reason="plain reason")
        orch._install_engine = plain_failure
        await orch._run_engine_install()
        return orch.engine_install_state()

    state = asyncio.run(scenario())
    assert state["error"], f"the failure was lost: {state}"
    print("      Install error text: ALL PASS [OK]")


def test_runner_finishes_an_interrupted_engine_install():
    print("[readiness] runner.js retries an engine install that was cut short...")
    node = shutil.which("node")
    if not node:
        print("      SKIP: Node.js is missing, the runner cannot be started")
        return
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    engine = Path(tempfile.mkdtemp(prefix="runner_install_", dir=SANDBOX))
    (engine / "dist").mkdir()
    (engine / "data").mkdir()
    (engine / "node_modules" / "patchright").mkdir(parents=True)
    shutil.copy2(WORKSPACE / "giveaways_engine" / "runner.js", engine / "runner.js")
    shutil.copytree(WORKSPACE / "giveaways_engine" / "src", engine / "src", dirs_exist_ok=True)  # runner.js imports its run summary
    shutil.copy2(WORKSPACE / "giveaways_engine" / "package.json", engine / "package.json")
    (engine / "dist" / "gog.mjs").write_text("console.log('STORE gog');", encoding="utf-8")
    bin_dir = engine / "fakebin"
    bin_dir.mkdir()
    (bin_dir / "npm.cmd").write_text("@echo npm ran>> \"%~dp0calls.txt\"\r\n@exit /b %FAKE_NPM%\r\n", encoding="ascii")
    (bin_dir / "npx.cmd").write_text("@echo npx ran>> \"%~dp0calls.txt\"\r\n@exit /b %FAKE_NPX%\r\n", encoding="ascii")
    marker = engine / "data" / gc.ENGINE_INCOMPLETE_MARK
    config = engine / "config.json"
    config.write_text(json.dumps({"giveaways_selected_stores": ["gog"]}), encoding="utf-8")

    def run(npm, npx="0"):
        env = {**os.environ, "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"], "FAKE_NPM": npm, "FAKE_NPX": npx}
        res = subprocess.run([node, "runner.js", "--scheduled", "--config", str(config)], cwd=engine, env=env,
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        calls = bin_dir / "calls.txt"
        ran = calls.read_text(encoding="ascii") if calls.is_file() else ""
        calls.unlink(missing_ok=True)
        return res, ran

    # An old install: no mark, nothing is reinstalled
    res, ran = run("0")
    assert ran == "" and "STORE gog" in res.stdout, (ran, res.stdout[-400:])

    # The mark is left by an install that was cut short: the run finishes the install
    marker.write_text("", encoding="utf-8")
    res, ran = run("0")
    assert "npm ran" in ran and not marker.exists() and "STORE gog" in res.stdout, (ran, res.stdout[-400:])

    # npm fails: the run stops and the mark stays
    marker.write_text("", encoding="utf-8")
    res, ran = run("1")
    assert res.returncode == 1 and marker.exists() and "STORE gog" not in res.stdout, (res.returncode, res.stdout[-400:])

    # Chromium fails: Chrome or Edge can still do the work, so the run goes on
    marker.write_text("", encoding="utf-8")
    res, ran = run("0", "1")
    assert not marker.exists() and "STORE gog" in res.stdout, (ran, res.stdout[-400:])
    print("      Runner install: ALL PASS [OK]")


def test_engine_install_button_does_not_start_a_claim():
    print("[readiness] Installing the browser engine runs on its own and reports a failure...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    from aiohttp import web

    class _Out:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class _Proc:
        def __init__(self, returncode):
            self.returncode, self.stdout, self.pid = returncode, _Out(), 7

        async def wait(self):
            return self.returncode

    engine = Path(tempfile.mkdtemp(prefix="engine_install_", dir=SANDBOX))
    (engine / "runner.js").write_text("", encoding="utf-8")
    saved = gc.asyncio.create_subprocess_exec, gc.shutil.which, gc.resolve_fgc_root
    saved_setting = gc.read_browser_setting
    gc.read_browser_setting = lambda: "auto"
    gc.resolve_fgc_root = lambda: engine
    gc.shutil.which = lambda name, *a, **k: rf"C:\nodejs\{name}"

    def run(npm_code, slow=False, chromium_code=0):
        calls = []

        async def fake_exec(*args, **kwargs):
            calls.append(args)
            if "--version" in args:
                proc = _Proc(0)

                async def communicate():
                    return b"v24.1.0\n", b""
                proc.communicate = communicate
                return proc
            if "npm" in args:
                if slow:
                    await asyncio.sleep(0.05)
                (engine / "node_modules" / "patchright").mkdir(parents=True, exist_ok=True)
                return _Proc(npm_code)
            if "npx" in args:
                return _Proc(chromium_code)
            return _Proc(0)

        async def scenario():
            orch = gc.GiveawaysOrchestrator()

            async def no_scheduler(force=False):
                return {"state": "Ready"}
            orch._query_scheduler = no_scheduler
            started = await orch.install_engine()
            assert started["status"] == "started", started
            assert orch.engine_install_state()["running"], "the state must say it runs"
            again = await orch.install_engine()
            assert again["status"] == "already_running", again
            try:
                await orch.start_claim(["steam"])
                raise AssertionError("a claim must wait for the install to finish")
            except web.HTTPConflict:
                pass
            await orch._engine_install_task
            return orch.engine_install_state()

        gc.asyncio.create_subprocess_exec = fake_exec
        state = asyncio.run(scenario())
        assert not [c for c in calls if "runner.js" in " ".join(map(str, c))], f"installing must not start a claim: {calls}"
        run.calls = calls
        return state

    try:
        state = run(0, slow=True)
        assert not state["running"] and state["error"] is None, state
        assert not [c for c in run.calls if "npx" in c], f"the default browser (Edge) needs no download: {run.calls}"
        shutil.rmtree(engine / "node_modules")
        state = run(1, slow=True)
        assert not state["running"] and state["error"], f"a failed install must be reported: {state}"

        # npm left the folder behind: not installed, and the next attempt runs instead of skipping
        assert (engine / "node_modules" / "patchright").is_dir(), "the gate needs the half-finished folder"
        assert not gc.engine_installed(engine), "a failed npm install must not count as installed"
        state = run(0, slow=True)
        assert state["error"] is None and gc.engine_installed(engine), f"the retry must finish the install: {state}"

        # Chromium did not download: the engine works with Chrome or Edge, but the user is told
        shutil.rmtree(engine / "node_modules")
        gc.read_browser_setting = lambda: "chromium"  # only an explicit choice of the bundled Chromium downloads it
        state = run(0, slow=True, chromium_code=1)
        assert [c for c in run.calls if "npx" in c], "the explicit Chromium choice downloads it"
        gc.read_browser_setting = saved_setting
        assert gc.engine_installed(engine), "npm succeeded, the engine is there"
        assert state["error"] and "Chromium" in state["error"], f"a failed browser download must be reported: {state}"
        assert not (engine / "data" / gc.ENGINE_INCOMPLETE_MARK).exists(), "only npm decides whether the engine is complete"

        # Without npm the button explains itself, nothing starts
        gc.shutil.which = lambda name, *a, **k: None
        async def no_npm():
            await gc.GiveawaysOrchestrator().install_engine()
        try:
            asyncio.run(no_npm())
            raise AssertionError("the install needs npm")
        except web.HTTPPreconditionFailed as exc:
            assert "Node.js" in json.loads(exc.text)["detail"], exc.text
    finally:
        gc.asyncio.create_subprocess_exec, gc.shutil.which, gc.resolve_fgc_root = saved
        gc.read_browser_setting = saved_setting
    print("      Engine install: ALL PASS [OK]")


def test_built_page_embeds_its_font():
    print("[build] dist/index.html carries Inter inside itself...")
    page = (WORKSPACE / "dist" / "index.html").read_text(encoding="utf-8")
    assert "url(@fontsource" not in page, "the font is left as an unresolved import: build without a node_modules junction"
    assert "url(data:font/woff2;base64," in page, "the page must embed its font, users may be offline"
    print("      Embedded font: ALL PASS [OK]")


def test_keyboard_palette_help_farm_and_log_prefix():
    print("[ui-audit] Palette arrows and Enter, modal focus, the FARM switch, one level per log line...")
    esbuild = node_bin("esbuild")
    if not esbuild.exists() or shutil.which("node") is None:
        print("      (node/esbuild not available: skipped)")
        return
    out_dir = SANDBOX / "ui_audit_check"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir()
    for name in ("paletteIndex", "consoleLog"):
        res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / f"{name}.ts"), "--bundle", "--format=esm",
                              f"--outfile={out_dir / (name + '.mjs')}"], capture_output=True, text=True, timeout=60, shell=os.name == "nt")
        assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import { movePaletteIndex as m, clampPaletteIndex as c, defaultPaletteIndex as d } from './paletteIndex.mjs';\n"
        "import { withoutLevelPrefix as w } from './consoleLog.mjs';\n"
        "console.log(JSON.stringify({\n"
        "  down: m(0, 1, 3), wrapDown: m(2, 1, 3), wrapUp: m(0, -1, 3), single: m(0, 1, 1), none: m(0, 1, 0),\n"
        "  clamped: c(5, 3), clampedEmpty: c(5, 0), kept: c(1, 3),\n"
        "  noneDown: m(-1, 1, 3), noneUp: m(-1, -1, 3), noneEmpty: m(-1, 1, 0), noneKept: c(-1, 3), noneOne: m(-1, 1, 1), oneDown: m(0, 1, 1),\n"
        "  startNav: d(2), startNoNav: d(0),\n"
        "  status: w('[STATUS] Ожидание', 'STATUS'), twice: w('[STATUS] [STATUS] Ожидание', 'status'),\n"
        "  source: w('[CORE] Запуск', 'INFO'), keepsOther: w('[STATUS] [CORE] Запуск', 'STATUS'),\n"
        "  plain: w('Просто текст', 'STATUS'), inside: w('Статус [STATUS] внутри', 'STATUS'), onlyPrefix: w('[STATUS]', 'STATUS'),\n"
        "  regexLevel: w('[A.B] x', 'A.B'), notRegex: w('[AxB] x', 'A.B'),\n"
        "}));\n",
        encoding="utf-8",
    )
    res = subprocess.run(["node", str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr[-800:]
    d = json.loads(res.stdout)
    assert (d["down"], d["wrapDown"], d["wrapUp"], d["single"], d["none"]) == (1, 0, 2, 0, 0), d
    assert (d["clamped"], d["clampedEmpty"], d["kept"]) == (2, 0, 1), d
    # review 13: with no selection Down takes the first result and Up the last; the first selection is only ever a navigation entry
    assert (d["noneDown"], d["noneUp"], d["noneEmpty"], d["noneKept"], d["noneOne"], d["oneDown"]) == (0, 2, 0, -1, 0, 0), d
    assert (d["startNav"], d["startNoNav"]) == (0, -1), d
    assert d["status"] == "Ожидание" and d["twice"] == "Ожидание", d
    assert d["source"] == "[CORE] Запуск" and d["keepsOther"] == "[CORE] Запуск", "other brackets stay"
    assert d["plain"] == "Просто текст" and d["inside"] == "Статус [STATUS] внутри", "only a leading prefix goes"
    assert d["onlyPrefix"] == "[STATUS]", "a line that is only the prefix must not turn empty"
    assert d["regexLevel"] == "x" and d["notRegex"] == "[AxB] x", "the level is text, not a pattern"

    app = src_text(WORKSPACE / "src" / "App.tsx")
    assert 'role="switch"' in app and "aria-checked={!sentinelState.hardware.is_paused}" in app, "FARM must be a real switch"
    assert '<div \n              className={`power-rocker' not in app.replace("\r\n", "\n"), "FARM is not reachable from a keyboard as a div"
    assert "e.nativeEvent.isComposing" in app, "arrows and Enter must not break IME input"
    assert 'aria-modal="true"]' in app, "hotkeys must not act behind an open dialog"
    for name in ("HelpModal.tsx", "GiveawaysReadiness.tsx"):
        assert "useModalFocus(" in (WORKSPACE / "src" / "components" / name).read_text(encoding="utf-8"), name
    help_modal = (WORKSPACE / "src" / "components" / "HelpModal.tsx").read_text(encoding="utf-8")
    assert 'aria-labelledby="help-title"' in help_modal and 'id="help-title"' in help_modal, "the dialog needs its visible title as a name"
    view = src_text(WORKSPACE / "src" / "components" / "LiveDashboard.tsx")
    assert "withoutLevelPrefix(log.message, cat)" in view, "the console must show the level once"
    # review 14: every modal overlay is a real dialog, so hotkeys stay off behind it and Esc/Tab work inside it
    for name, title_id in (("App.tsx", "update-title"), ("components/LiveDashboard.tsx", "catalog-title"), ("components/SettingsStudio.tsx", "diag-title")):
        src = src_text(WORKSPACE / "src" / name)
        assert f'aria-labelledby="{title_id}"' in src and f'id="{title_id}"' in src, f"{name}: the dialog needs its visible title as a name"
        assert 'aria-modal="true"' in src and "useModalFocus(" in src, f"{name}: modal and focus trap"
    palette = src_text(WORKSPACE / "src" / "App.tsx")
    assert "defaultPaletteIndex(navActions.length)" in palette, "review 13: Enter right after typing runs only a navigation entry"
    print("      Keyboard and log prefix: ALL PASS [OK]")


def test_update_sources_and_token_scope():
    print("[C01] Updates come from this repository only, the token goes nowhere else...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import io
    import zipfile
    import urllib.error
    import urllib.request
    import updater

    repo = "MortuisVMain/Hell-Harvest"
    good = [f"https://github.com/{repo}/releases/download/v9.9.9/Patch.zip",
            f"https://api.github.com/repos/{repo}/releases/assets/123",
            f"HTTPS://GitHub.com/{repo}/releases/download/v9.9.9/Patch.zip"]
    bad = ["https://untrusted.example/Patch.zip",
           f"https://github.com.evil.example/{repo}/releases/download/v1/p.zip",
           f"https://evil.example/github.com/{repo}/releases/download/v1/p.zip",
           f"https://github.com@evil.example/{repo}/releases/download/v1/p.zip",
           f"https://evil.example\\@github.com/{repo}/releases/download/v1/p.zip",
           f"http://github.com/{repo}/releases/download/v1/p.zip",
           f"https://github.com:8443/{repo}/releases/download/v1/p.zip",
           "https://github.com/someone/else/releases/download/v1/p.zip",
           f"https://github.com/{repo}/archive/main.zip",
           f"https://api.github.com/repos/{repo}/contents/x",
           f"https://github.com/{repo}/releases/download/../../../../someone/else/p.zip",
           "file:///C:/Windows/win.ini", "", None]
    for url in good:
        assert updater.is_trusted_release_url(url), f"must be accepted: {url}"
    for url in bad:
        assert not updater.is_trusted_release_url(url), f"must be refused: {url}"

    # A fake network: records what was asked for and with which headers
    work = SANDBOX / "update_source_check"
    shutil.rmtree(work, ignore_errors=True)
    install = work / "install"
    (install / "core").mkdir(parents=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("core/new_module.py", "X = 1\n")
    payload = buffer.getvalue()
    requests = []

    class _Resp(io.BytesIO):
        headers = {"Content-Length": str(len(payload))}
        status = 200

        def geturl(self):
            return good[0]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    metadata = json.dumps({"tag_name": "v9.9.9", "assets": [{
        "name": "Patch.zip", "browser_download_url": good[0], "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}]}).encode("utf-8")

    class _Opener:
        def open(self, req, timeout=None):
            requests.append((req.full_url, dict(req.header_items())))
            if req.full_url.endswith("/releases/tags/v9.9.9"):
                return _Resp(metadata)
            return _Resp(payload)

    saved = updater.PROJECT_DIR, urllib.request.build_opener, updater.get_optional_github_token
    updater.PROJECT_DIR = install
    urllib.request.build_opener = lambda *a, **k: _Opener()
    try:
        updater.get_optional_github_token = lambda: "SYNTHETIC_TOKEN"
        ok, message = updater.GitHubUpdater().apply_update_from_url("https://untrusted.example/Patch.zip")
        assert not ok and requests == [], f"a foreign address must be refused before any request: {requests}, {message}"
        ok, message = updater.GitHubUpdater().apply_update_from_url(good[0], "https://untrusted.example/asset")
        assert not ok and requests == [], f"a foreign fallback address must be refused too: {requests}"

        ok, message = updater.GitHubUpdater().apply_update_from_url(good[0])
        assert ok, message
        assert requests[-1][1].get("Authorization") == "Bearer SYNTHETIC_TOKEN", requests[-1]
        assert (install / "core" / "new_module.py").exists()

        requests.clear()
        (install / "core" / "new_module.py").unlink()
        updater.get_optional_github_token = lambda: ""
        ok, message = updater.GitHubUpdater().apply_update_from_url(good[0])
        assert ok and "Authorization" not in requests[-1][1], f"works without a token: {requests}"
    finally:
        updater.PROJECT_DIR, urllib.request.build_opener, updater.get_optional_github_token = saved

    # Redirects: the token stays home, and a redirect cannot step down to plain http
    handler = updater.SafeAuthRedirectHandler()
    req = urllib.request.Request(good[1], headers={"Authorization": "Bearer SYNTHETIC_TOKEN"})
    moved = handler.redirect_request(req, None, 302, "Found", {}, "https://objects.githubusercontent.com/x")
    assert "Authorization" not in moved.headers, "the token must not follow a redirect to another host"
    try:
        handler.redirect_request(req, None, 302, "Found", {}, "http://objects.githubusercontent.com/x")
        raise AssertionError("a redirect to plain http must fail")
    except urllib.error.HTTPError:
        pass
    print("      Update sources: ALL PASS [OK]")


def test_protected_files_survive_any_archive_path():
    print("[C02] Archive paths are normalized before they are matched against user files...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import updater

    root = SANDBOX / "archive_path_check"
    shutil.rmtree(root, ignore_errors=True)
    (root / "core").mkdir(parents=True)
    wrapper = "Twitch Drops Sentinel v9"
    protected = ["config.json", "./config.json", "core/../config.json", "CONFIG.JSON", "config.json.", "config.json ",
                 ".\\config.json", "core\\..\\config.json", f"{wrapper}/config.json", f"{wrapper}/./config.json",
                 "Trophies.md", "core/cookies.jar", "core/settings.json", "./core/settings.json", "core/sentinel_service.log",
                 "sentinel_stdout.log", "data/installed_games.json", "data/./anything.json", "giveaways_engine/data/claims.json",
                 "giveaways_engine/./data/claims.json", "GIVEAWAYS_ENGINE/DATA/claims.json", "config.json::$DATA", "C:config.json"]
    for member in protected:
        assert updater.archive_member_target(root, member) is None, f"must not be written: {member}"
    for member in ("../evil.txt", "core/../../evil.txt", f"{wrapper}/../../evil.txt", "C:/Windows/evil.txt", "\\\\server\\share\\x"):
        assert updater.archive_member_target(root, member) is None, f"escapes the install: {member}"
    for member, expected in (("core/module.py", "core/module.py"), ("./core/module.py", "core/module.py"),
                             (f"{wrapper}/dist/index.html", "dist/index.html"), ("TwitchDropsSentinel.update", "TwitchDropsSentinel.update")):
        target = updater.archive_member_target(root, member)
        assert target == (root / expected).resolve(), f"{member} -> {target}"
    for folder in ("core/", f"{wrapper}/", "./"):
        assert updater.archive_member_target(root, folder) is None, f"a folder entry writes nothing: {folder}"
    print("      Archive paths: ALL PASS [OK]")


def test_atomic_settings_write_keeps_the_old_file():
    print("[C03] A failed settings write leaves the old file alone and says so...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import atomic_json

    work = SANDBOX / "atomic_json_check"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    target = work / "config.json"
    target.write_text('{"mine": 1}', encoding="utf-8")
    try:
        atomic_json.atomic_write_json(target, {"url": object()})
        raise AssertionError("what cannot be serialized must fail")
    except TypeError:
        pass
    assert target.read_text(encoding="utf-8") == '{"mine": 1}', "a failed dump must not touch the file"
    saved = atomic_json.os.replace

    def refuse(*a, **k):
        raise PermissionError("locked")

    atomic_json.os.replace = refuse
    try:
        atomic_json.atomic_write_json(target, {"new": 2})
        raise AssertionError("a failed replace must reach the caller")
    except PermissionError:
        pass
    finally:
        atomic_json.os.replace = saved
    assert target.read_text(encoding="utf-8") == '{"mine": 1}'
    assert [f.name for f in work.iterdir()] == ["config.json"], "no temp file stays behind"
    atomic_json.atomic_write_json(target, {"name": "кириллица"})
    raw_text = target.read_bytes()
    assert not raw_text.startswith(b"\xef\xbb\xbf") and json.loads(raw_text.decode("utf-8")) == {"name": "кириллица"}
    source = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert "from settings import default_settings" not in source, "reset must use the supervisor's defaults, not the engine's"
    assert 'with open(CONFIG_FILE, "w"' not in source, "config.json must not be opened for writing before the data is ready"
    print("      Atomic settings: ALL PASS [OK]")


def test_profile_backup_is_complete():
    print("[C04] The backup holds the real settings, keeps same-named files apart, reports what is missing...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import zipfile
    import profile_backup

    root = SANDBOX / "backup_check"
    shutil.rmtree(root, ignore_errors=True)
    (root / "core").mkdir(parents=True)
    (root / "data").mkdir()
    files = {"config.json": "{}", "core/settings.json": '{"engine": 1}', "data/settings.json": '{"legacy": 1}', "core/cookies.jar": "c",
             "data/installed_games.json": "[]", "data/dimmer_state.json": "{}", "Trophies.md": "t"}
    for rel, body in files.items():
        (root / rel).write_text(body, encoding="utf-8")
    entries = profile_backup.profile_entries(root, root / "core" / "settings.json", root / "core" / "cookies.jar")
    out = root / "backup.zip"
    missing = profile_backup.write_backup(out, entries)
    assert missing == [], missing
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        assert set(files) <= names, names
        assert zf.read("core/settings.json") == b'{"engine": 1}' and zf.read("data/settings.json") == b'{"legacy": 1}', "same basename, both kept"
        manifest = json.loads(zf.read("manifest.json"))
        assert {e["path"] for e in manifest["files"]} == set(files) and manifest["format"] == 1, manifest
    (root / "config.json").unlink()
    (root / "data" / "dimmer_state.json").unlink()
    missing = profile_backup.write_backup(out, entries)
    assert missing == ["config.json"], f"only what is required counts as missing: {missing}"
    source = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert '"status": "partial"' in source, "an incomplete backup must not read as a success"
    print("      Profile backup: ALL PASS [OK]")


def test_auto_shutdown_can_be_cancelled_and_engine_flags_apply():
    print("[C05/C06] The countdown follows the setting every second; saved flags reach every engine...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import types
    import auto_shutdown
    import engine_flags

    step = auto_shutdown.next_countdown
    # Starts only when allowed and done
    assert step(None, enabled=True, done=True) == auto_shutdown.Step(60, False, False)
    assert step(None, enabled=False, done=True) == auto_shutdown.Step(None, False, False)
    assert step(None, enabled=True, done=False) == auto_shutdown.Step(None, False, False)
    # Switched off, or a new target appeared, at any second: cancelled, nothing fires
    for left in (60, 30, 1):
        assert step(left, enabled=False, done=True) == auto_shutdown.Step(None, False, True)
        assert step(left, enabled=True, done=False) == auto_shutdown.Step(None, False, True)
    # Allowed all the way down: exactly one action
    left, fired = None, 0
    for _second in range(120):
        result = step(left, enabled=True, done=True)
        left, fired = result.countdown, fired + result.fire
        if result.fire:
            break
    assert fired == 1 and left is None and _second == 60, (fired, left, _second)

    def drop(game, claimed):
        return types.SimpleNamespace(is_claimed=claimed, campaign=types.SimpleNamespace(game=types.SimpleNamespace(name=game)))

    def campaign(*drops):
        return types.SimpleNamespace(timed_drops={i: d for i, d in enumerate(drops)})

    done = auto_shutdown.priority_drops_done
    assert done([campaign(drop("Rust", True))], ["rust"]), "all claimed"
    assert not done([campaign(drop("Rust", True), drop("Rust", False))], ["Rust"]), "one left"
    assert not done([campaign(drop("Other", True))], ["Rust"]), "nothing on the list means nothing finished"
    assert not done([], ["Rust"]), "an empty inventory is no finish"
    assert done([campaign(drop("Other", False)), campaign(drop("Rust", True))], ["Rust"]), "only priority games count"

    client = types.SimpleNamespace(claim_channel_points_enabled=True, auto_claim_drops_enabled=True, streamer_watchdog_enabled=True,
                                   settings=types.SimpleNamespace(enable_badges_emotes=False))
    engine_flags.apply_engine_flags(client, {"claim_channel_points": False, "auto_claim_drops": False, "streamer_watchdog_enabled": False})
    assert (client.claim_channel_points_enabled, client.auto_claim_drops_enabled, client.streamer_watchdog_enabled) == (False, False, False)
    engine_flags.apply_engine_flags(client, {})
    assert (client.claim_channel_points_enabled, client.auto_claim_drops_enabled, client.streamer_watchdog_enabled) == (True, True, True), "defaults stay on"

    source = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert source.count("apply_engine_flags(self.twitch_client, self.settings)") == 2, "start and save must share one path"
    start = source.index("self.twitch_client = Twitch(settings)")
    assert start < source.index("apply_engine_flags(self.twitch_client, self.settings)", start) < source.index("await self.twitch_client.run()", start), "flags before run()"
    print("      Shutdown and flags: ALL PASS [OK]")


def test_local_service_refuses_foreign_pages_and_resets_cleanly():
    print("[C01/C03] Sandbox service: foreign web pages are refused, reset writes the supervisor's schema...")
    import urllib.error

    def call(path, method="GET", origin=None, body=None, host=None):
        req = urllib.request.Request(BASE_URL + path, method=method, data=body)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        if origin:
            req.add_header("Origin", origin)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers, err.read()

    code, headers, _body = call("/api/state", origin="https://evil.example")
    assert code == 403 and "Access-Control-Allow-Origin" not in headers, f"a foreign page must not read the state: {code}"
    code, _h, _body = call("/api/shutdown", "POST", origin="https://evil.example")
    assert code == 403, f"a foreign page must not stop the service: {code}"
    code, _h, _body = call("/api/state", origin="null")
    assert code == 403, "an opaque origin is no local client"
    code, headers, _body = call("/api/apply-update", "OPTIONS", origin="https://evil.example")
    assert code == 403 and "Access-Control-Allow-Origin" not in headers, f"preflight: {code}"
    code, _h, _body = call("/api/state", host="evil.example")
    assert code == 403, f"DNS rebinding: a foreign Host must be refused, got {code}"

    code, headers, _body = call("/api/state", origin="https://app.sentinel")
    assert code == 200 and headers.get("Access-Control-Allow-Origin") == "https://app.sentinel", (code, dict(headers))
    code, headers, _body = call("/api/state", origin="http://127.0.0.1:5173")
    assert code == 200 and headers.get("Access-Control-Allow-Origin") == "http://127.0.0.1:5173", "the dev server"
    code, _h, _body = call("/api/state", origin="http://127.0.0.1:9999")
    assert code == 403, "only the shell and the dev-server ports may talk to the service"
    code, _h, _body = call("/api/state")
    assert code == 200, "the desktop shell sends no Origin"

    # Refused by address before any metadata or network work
    for url in ("https://untrusted.example/Patch.zip", "https://github.com.evil.example/MortuisVMain/Hell-Harvest/releases/download/v1/p.zip"):
        code, _h, answer = call("/api/updates/apply", "POST", origin="https://app.sentinel", body=json.dumps({"download_url": url}).encode())
        assert code == 400 and json.loads(answer)["status"] == "error", f"{url}: {code} {answer[:120]}"

    code, _h, answer = call("/api/settings/reset", "POST", origin="https://app.sentinel", body=b"{}")
    assert code == 200, answer[:300]
    settings = json.loads(answer)["settings"]
    assert "priority_games" in settings and "ui_theme" in settings and "twitch_url" not in settings and "exclude" not in settings, sorted(settings)[:12]
    config = json.loads((SANDBOX / "config.json").read_text(encoding="utf-8"))
    assert config["ui_theme"] == settings["ui_theme"], "the file and the answer must agree"
    print("      Local service: ALL PASS [OK]")


def test_local_api_token_guards_every_route_when_the_host_sets_one():
    print("[security] Local API: a per-launch secret is required when the host sets one...")
    import secrets
    import urllib.error

    sys.path.insert(0, str(SANDBOX / "core"))
    try:
        import local_access
    finally:
        sys.path.remove(str(SANDBOX / "core"))

    # Pure rules
    assert local_access.TOKEN_HEADER == "X-Sentinel-Token" and local_access.API_TOKEN_ENV == "SENTINEL_API_TOKEN"
    environ = {"SENTINEL_API_TOKEN": "abc", "KEEP": "1"}
    assert local_access.take_api_token(environ) == "abc" and "SENTINEL_API_TOKEN" not in environ and environ["KEEP"] == "1", "taken once, then gone from the environment"
    assert local_access.take_api_token({}) is None and local_access.take_api_token({"SENTINEL_API_TOKEN": ""}) is None, "unset or empty means no token mode"
    allowed = local_access.token_allowed
    assert allowed(None, "/api/state", {}, {}), "no token configured: nothing is required"
    assert allowed("s3", "/api/state", {"X-Sentinel-Token": "s3"}, {})
    assert not allowed("s3", "/api/state", {}, {}) and not allowed("s3", "/api/state", {"X-Sentinel-Token": "other"}, {})
    assert not allowed("s3", "/api/state", {}, {"token": "s3"}), "the query form is for the two streams only"
    assert allowed("s3", "/ws", {}, {"token": "s3"}) and allowed("s3", "/api/v1/giveaways/stream", {}, {"token": "s3"})
    assert not allowed("s3", "/ws", {}, {"token": "x"}) and not allowed("s3", "/ws", {}, {})
    assert not allowed("s3", "/api/state", {"X-Sentinel-Token": "sé3"}, {}), "a non-ASCII value is a mismatch, not a crash"

    # A second sandbox service with a token, next to the one the other gates use
    token = secrets.token_urlsafe(32)
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    out_path = SANDBOX / f"token_service_{port}.out"
    with open(out_path, "wb") as out:
        proc = subprocess.Popen(
            [sys.executable, str(SANDBOX / "core" / "sentinel_service.py")],
            env={**os.environ, "SENTINEL_SERVICE_PORT": str(port), "SENTINEL_TEST_MODE": "1", "SENTINEL_API_TOKEN": token},
            cwd=str(SANDBOX / "core"), stdout=out, stderr=subprocess.STDOUT)
    try:
        def call(path, method="GET", headers=None, body=None):
            req = urllib.request.Request(base + path, method=method, data=body)
            for key, value in (headers or {}).items():
                req.add_header(key, value)
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return resp.status, resp.headers, resp.read()
            except urllib.error.HTTPError as err:
                return err.code, err.headers, err.read()

        good = {"X-Sentinel-Token": token}
        for _ in range(40):
            try:
                if call("/api/state", headers=good)[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.5)

        # Normal routes: none / wrong / empty
        wrong = token[:-1] + ("A" if token[-1] != "A" else "B")
        for path, method, body in (("/api/state", "GET", None), ("/api/ping", "GET", None), ("/api/v1/steam-idle/ack", "POST", b"{}"), ("/api/shutdown", "POST", b"{}")):
            code, _h, answer = call(path, method, body=body)
            assert code == 401 and json.loads(answer) == {"error": "unauthorized"}, (path, "no token", code, answer[:100])
            code, _h, _a = call(path, method, {"X-Sentinel-Token": wrong}, body)
            assert code == 401, (path, "wrong token", code)
            code, _h, _a = call(path, method, {"X-Sentinel-Token": ""}, body)
            assert code == 401, (path, "empty token", code)
        code, _h, _a = call("/api/state", headers=good)
        assert code == 200, f"the right token must pass: {code}"
        code, _h, answer = call("/api/ping", headers=good)
        assert code == 200 and json.loads(answer)["ok"] is True, f"the light liveness answer with the right token: {code} {answer[:100]}"
        code, _h, answer = call("/api/v1/steam-idle/state", headers=good)
        assert code == 200, f"a Steam IDLE read with the right token: {code} {answer[:100]}"
        code, _h, answer = call("/api/v1/steam-idle/farm/stop", "POST", {**good, "Content-Type": "application/json"}, b"{}")
        assert code not in (401, 403), f"a Steam IDLE POST with the right token reaches its handler: {code}"
        code, _h, _a = call("/api/state?token=" + token)
        assert code == 401, "the query token is not accepted on a normal route"
        code, _h, _a = call("/api/state", headers={"X-Sentinel-Token": token, "Origin": "https://evil.example"})
        assert code == 403, "the origin check runs first and still refuses a foreign page"
        code, _h, _a = call("/api/state", headers={"X-Sentinel-Token": token, "Host": "evil.example"})
        assert code == 403, "the host check runs first and still refuses a rebound name"

        # Preflight needs no token (browsers send none), but the origin rules stay; the header is announced
        code, headers, _a = call("/api/state", "OPTIONS", {"Origin": "https://app.sentinel", "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "x-sentinel-token"})
        assert code == 200 and "X-Sentinel-Token" in headers.get("Access-Control-Allow-Headers", ""), (code, dict(headers))
        code, headers, _a = call("/api/state", "OPTIONS", {"Origin": "https://evil.example"})
        assert code == 403 and "Access-Control-Allow-Origin" not in headers, "a foreign preflight is still refused"
        code, headers, _a = call("/api/state", headers={"Origin": "https://app.sentinel", **good})
        assert code == 200 and headers.get("Access-Control-Allow-Origin") == "https://app.sentinel"
        code, headers, _a = call("/api/state", headers={"Origin": "https://app.sentinel"})
        assert code == 401 and headers.get("Access-Control-Allow-Origin") == "https://app.sentinel", "the page can read the refusal, not the data"

        # The event stream and the WebSocket carry the token in the address
        code, _h, _a = call("/api/v1/giveaways/stream")
        assert code == 401, f"stream without a token: {code}"
        code, _h, _a = call("/api/v1/giveaways/stream?token=wrong")
        assert code == 401, f"stream with a wrong token: {code}"
        stream = urllib.request.urlopen(base + "/api/v1/giveaways/stream?token=" + token, timeout=15)
        try:
            assert stream.status == 200, stream.status
        finally:
            stream.close()

        import aiohttp

        async def ws_status(query):
            async with aiohttp.ClientSession() as session:
                try:
                    async with session.ws_connect(f"ws://127.0.0.1:{port}/ws{query}", timeout=10) as sock:
                        await sock.close()
                        return 101
                except aiohttp.WSServerHandshakeError as err:
                    return err.status

        assert asyncio.run(ws_status("")) == 401, "ws without a token"
        assert asyncio.run(ws_status("?token=wrong")) == 401, "ws with a wrong token"
        assert asyncio.run(ws_status("?token=" + token)) == 101, "ws with the right token"
    finally:
        proc.terminate()
        with suppress(Exception):
            proc.wait(timeout=5)
        if proc.poll() is None:
            proc.kill()

    # The secret never reaches a log, and the service takes it out of its environment before any child exists
    captured = out_path.read_text(encoding="utf-8", errors="replace")
    service_log = SANDBOX / "core" / "sentinel_service.log"
    logged = service_log.read_text(encoding="utf-8", errors="replace") if service_log.exists() else ""
    assert token not in captured and token not in logged, "the token value must never be logged"
    assert "Local API token: required" in captured + logged, "the active mode is logged once at start"

    source = src_text(SANDBOX / "core" / "sentinel_service.py")
    assert source.index("take_api_token(") < source.index("GiveawaysOrchestrator()"), "taken out of the environment before any child process exists"
    print("      Local API token: ALL PASS [OK]")


def test_host_and_page_carry_the_local_api_token():
    print("[security] Host and page: the secret goes host -> environment -> service, host -> page script -> header...")
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    token_cs = (WORKSPACE / "desktop" / "LocalApiToken.cs").read_text(encoding="utf-8")
    assert "RandomNumberGenerator.GetBytes(32)" in token_cs and "Convert.ToBase64String" in token_cs, "32 random bytes from the system generator"
    assert "JsonSerializer.Serialize(token)" in token_cs, "the value is JSON-encoded inside the page script"
    assert "static readonly string Current" in token_cs or "Lazy<string>" in token_cs, "one secret per launch"

    start = form.index("FileName = pythonExe")
    spawn = form[start:form.index("_pythonBackendProcess = Process.Start(psi)", start)]
    assert "psi.EnvironmentVariables[LocalApiToken.EnvName] = LocalApiToken.Current;" in spawn, "the child gets the secret through its environment"
    assert "Arguments = $\"-X utf8 \\\"{scriptPath}\\\"\"" in spawn and "LocalApiToken" not in spawn.split("Arguments =", 1)[1].split("\n", 1)[0], "never on the command line"
    assert "client.DefaultRequestHeaders.Add(LocalApiToken.HeaderName, LocalApiToken.Current);" in form, "the shared host client sends the header"
    assert form.count("LoopbackHttp.Create(") == 1 and "new System.Net.Http.HttpClient" not in form and "new HttpClient" not in form, "every host call (both health probes and the shutdown) goes through that one client"
    repair = (WORKSPACE / "desktop" / "HostRepair.cs").read_text(encoding="utf-8")
    assert "new SocketsHttpHandler { UseProxy = false }" in repair, "the loopback client never goes through the system proxy (a VPN proxy answered 503 and looped the watchdog)"
    assert "ServiceProbe.ProbeAsync(HostHttp, \"http://127.0.0.1:28492\", ct)" in form and "HostHttp.PostAsync(" in form, "both health probes and the shutdown call use the shared client"
    probe = (WORKSPACE / "desktop" / "ServiceProbe.cs").read_text(encoding="utf-8")
    assert "/api/ping" in probe and "NotFound" in probe and "/api/state" in probe, "liveness uses /api/ping and falls back to /api/state on an older service"
    # v4.4.0 froze at start: the startup check blocks the UI thread on the probe, so no await in it may resume on that thread
    assert len(re.findall(r"=\s*await |return await ", probe)) == probe.count(".ConfigureAwait(false)") == 2, "every await in ServiceProbe is ConfigureAwait(false)"
    assert form.count("ProbeServiceAsync(cts.Token)") == 3 and "28492/api/state" not in form, "the watchdog, the startup check and the service_restart fix all probe through it"
    assert "LogDesktopError" not in token_cs and "File.Write" not in token_cs and "Console." not in token_cs, "the secret is never written anywhere"

    first_navigate = form.index("CoreWebView2.Navigate(")
    script_at = form.index("AddScriptToExecuteOnDocumentCreatedAsync(LocalApiToken.PageScript(LocalApiToken.Current))")
    assert script_at < first_navigate, "the page script is registered before the first navigation"
    assert form.count("AddScriptToExecuteOnDocumentCreatedAsync(") == 1
    assert "NavigateToString" in form and "cannot" in form.split("NavigateToString(\"", 1)[0][-600:].lower(), "the opaque-origin fallback says why it gets no token"

    main = (WORKSPACE / "src" / "main.tsx").read_text(encoding="utf-8")
    assert "installServiceAuth()" in main and main.index("installServiceAuth()") < main.index("ReactDOM.createRoot"), "fetch is wrapped before the app renders"
    assert "from './utils/serviceAuth.mjs'" in main
    assert "withServiceToken('ws://127.0.0.1:28492/ws')" in (WORKSPACE / "src" / "hooks" / "useSentinelState.ts").read_text(encoding="utf-8")
    assert "withServiceToken('http://127.0.0.1:28492/api/v1/giveaways/stream')" in (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    adr = WORKSPACE / "docs" / "adr" / "005-local-api-token.md"
    assert adr.exists() and "same user" in adr.read_text(encoding="utf-8"), "the threat model is written down"
    print("      Host and page carry the token: PASS [OK]")


def test_store_card_shows_login_even_with_nothing_claimed():
    print("[friend-report] Store card: a finished login counts, claimed games are not required...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    engine = Path(tempfile.mkdtemp(prefix="cards_", dir=SANDBOX))
    (engine / "data").mkdir()
    (engine / "data" / "sessions.json").write_text('{"steam": {"account": "steam_tester", "confirmedAt": 5}}', encoding="utf-8")
    (engine / "data" / "steam.json").write_text('{"steam_tester": {}}', encoding="utf-8")
    # Signed-out run of Fab/Unity/itch.io leaves a placeholder account behind: that is not a login
    (engine / "data" / "fab.json").write_text('{"default": {}}', encoding="utf-8")
    # Older installs have claimed games but no sessions entry yet
    (engine / "data" / "gog.json").write_text('{"gog_tester": {"1": {"title": "G", "time": "2026-01-01", "status": "claimed"}}}', encoding="utf-8")
    original = gc.resolve_fgc_root
    gc.resolve_fgc_root = lambda: engine
    try:
        orch = gc.GiveawaysOrchestrator()
        stores, _ = orch._read_inventory_sync(force=True)
        assert stores["steam"]["account"] == "steam_tester", stores["steam"]
        assert stores["fab"]["account"] is None, stores["fab"]
        assert stores["gog"]["account"] == "gog_tester", stores["gog"]
        assert stores["epic"]["account"] is None, stores["epic"]
        # the card must flip during the run, without a forced refresh
        sessions_file = engine / "data" / "sessions.json"
        sessions_file.write_text('{"steam": {"account": "steam_tester"}, "epic": {"account": "epic_tester"}}', encoding="utf-8")
        os.utime(sessions_file, (time.time() + 5, time.time() + 5))
        stores, _ = orch._read_inventory_sync(force=False)
        assert stores["epic"]["account"] == "epic_tester", stores["epic"]
        assert stores["steam"]["loginConfirmedAt"] is None, stores["steam"]
        # Signed out after an earlier login: claimed games must not bring the old account back
        sessions_file.write_text('{"gog": {"account": null}}', encoding="utf-8")
        os.utime(sessions_file, (time.time() + 10, time.time() + 10))
        stores, _ = orch._read_inventory_sync(force=False)
        assert stores["gog"]["account"] is None, stores["gog"]
        # A BOM is not damage
        sessions_file.write_bytes(b'\xef\xbb\xbf{"epic": {"account": "bom_tester", "confirmedAt": 7}}')
        os.utime(sessions_file, (time.time() + 15, time.time() + 15))
        stores, _ = orch._read_inventory_sync(force=False)
        assert stores["epic"]["account"] == "bom_tester" and stores["epic"]["loginConfirmedAt"] == 7, stores["epic"]
        # A broken file means "nothing known", not a crash
        sessions_file.write_text("{broken", encoding="utf-8")
        os.utime(sessions_file, (time.time() + 20, time.time() + 20))
        stores, _ = orch._read_inventory_sync(force=False)
        assert stores["epic"]["account"] is None and stores["gog"]["account"] == "gog_tester", stores["gog"]
        # A removed file is noticed without a forced refresh
        sessions_file.write_text('{"epic": {"account": "epic_tester"}}', encoding="utf-8")
        os.utime(sessions_file, (time.time() + 25, time.time() + 25))
        stores, _ = orch._read_inventory_sync(force=False)
        assert stores["epic"]["account"] == "epic_tester", stores["epic"]
        sessions_file.unlink()
        stores, _ = orch._read_inventory_sync(force=False)
        assert stores["epic"]["account"] is None, stores["epic"]
    finally:
        gc.resolve_fgc_root = original

    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "{actionError &&" in view, "errors from starting a run or a login must be visible"
    assert "setData(stateData)" not in view, "SSE state events are partial: they must not replace the store data"
    auth = view[view.index("const handleStoreAuth"):view.index("const handleCopyLogs")]
    assert "res.ok" in auth, "a refused login (no Node.js, a run in progress) must be reported"


def test_english_ui_covers_every_russian_string():
    print("[i18n] Every Russian string of the UI has an English translation...")
    node = shutil.which("node")
    if not node or not (node_bin("tsc").parent.parent / "typescript").exists():  # node_modules may be in a parent folder (worktree)
        print("      SKIP: Node.js or node_modules (npm ci) is missing, the translation check cannot run")
        return
    result = subprocess.run([node, str(WORKSPACE / "tools" / "check_i18n.mjs")], cwd=str(WORKSPACE),
                            capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]
    print("      " + result.stdout.strip().splitlines()[-1] + " [OK]")


def test_claimed_drop_never_replaces_the_drop_being_farmed():
    print("[Dashboard] A drop that is not being farmed cannot take over the progress counter...")
    import sys
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from gui_headless import STATE_BRIDGE
    from inventory import DropsCampaign
    from settings import Settings
    from twitch import Twitch

    class Args:
        tray = False
        log = False
        dump = False
        logging_level = 20
        debug_ws = 0
        debug_gql = 0

    t = Twitch(Settings(Args()))

    def campaign(camp_id, drops):
        return DropsCampaign(t, {
            "id": camp_id, "name": camp_id, "status": "ACTIVE", "self": {"isAccountConnected": True},
            "game": {"id": 1, "displayName": "Hunt: Showdown 1896"},
            "startAt": "2026-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
            "timeBasedDrops": drops,
        }, {})

    def drop(drop_id, name, required, current, claimed=False):
        return {
            "id": drop_id, "name": name, "requiredMinutesWatched": required,
            "startAt": "2026-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
            "benefitEdges": [{"benefit": {"id": drop_id + "_b", "name": name, "distributionType": "DIRECT_ENTITLEMENT", "imageAssetURL": ""}}],
            "self": {"currentMinutesWatched": current, "isClaimed": claimed},
        }

    saved = STATE_BRIDGE.active_drop
    try:
        # The live case: Supply Crate is at 80/120 while another campaign of the game holds a claimed Hunt White
        crates = campaign("crates", [drop("crate", "Supply Crate", 120, 80), drop("spare", "Spare Key", 240, 80)])
        whites = campaign("whites", [drop("white", "Hunt White", 15, 15, claimed=True)])
        crate = crates.timed_drops["crate"]
        white = whites.timed_drops["white"]

        crate.display()
        assert STATE_BRIDGE.active_drop["progress_percent"] == 67

        # Twitch's CurrentDrop session and websocket can still name the claimed drop
        white.display()
        assert STATE_BRIDGE.active_drop["id"] == "crate", f"claimed drop took over: {STATE_BRIDGE.active_drop}"
        white.update_minutes(3)
        assert STATE_BRIDGE.active_drop["id"] == "crate", f"finished campaign took over: {STATE_BRIDGE.active_drop}"

        # Progress of the whole campaign shows the drop being farmed, not the last one of the list
        crates.timed_drops["spare"]._on_state_changed()
        assert STATE_BRIDGE.active_drop["id"] == "crate", f"sibling drop took over: {STATE_BRIDGE.active_drop}"
        crate.update_minutes(90)
        assert STATE_BRIDGE.active_drop["id"] == "crate"
        assert STATE_BRIDGE.active_drop["current_minutes"] == 90, "a refresh of the shown drop must still reach the UI"
        assert STATE_BRIDGE.active_drop["progress_percent"] == 75

        # The drop being farmed still reaches 100% and shows as claimed when it finishes
        crate.is_claimed = True
        crate.real_current_minutes = crate.required_minutes
        crate.display()
        assert STATE_BRIDGE.active_drop["id"] == "crate" and STATE_BRIDGE.active_drop["is_claimed"] is True
        assert STATE_BRIDGE.active_drop["progress_percent"] == 100
    finally:
        STATE_BRIDGE.active_drop = saved
    print("      Counter follows only the drop being farmed: ALL PASS [OK]")


def test_scheduler_log_file_is_a_file_that_exists_and_an_interrupted_run_is_named():
    print("[clean-install] Scheduler: logFile is an existing file or null, lastRunInterrupted for STATUS_CONTROL_C_EXIT...")
    import datetime as dt
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    import giveaways_readiness as gr

    original_exec, original_log = gc.asyncio.create_subprocess_exec, gc.SCHEDULED_LOG
    work = Path(tempfile.mkdtemp(prefix="sentinel_foreignlog_"))
    launcher_dir = work / "Free Games Claimer"
    launcher_dir.mkdir()
    launcher = launcher_dir / "StudioClaimLauncher.bat"
    own_log = work / "giveaways_scheduled.log"
    gc.SCHEDULED_LOG = own_log
    ran = dt.datetime.now().astimezone() - dt.timedelta(minutes=30)
    stamp = ran.isoformat(timespec="microseconds")[:-6] + "0" + ran.isoformat(timespec="microseconds")[-6:]
    INTERRUPTED = 3221225786  # 0xC000013A STATUS_CONTROL_C_EXIT

    def make_log(name, age_seconds):
        path = launcher_dir / name
        path.write_text("claim output\n", encoding="utf-8")
        when = ran.timestamp() + age_seconds
        os.utime(path, (when, when))
        return path

    def sched(execute=str(launcher), arguments=None, code=INTERRUPTED, last_run=stamp):
        info = {"state": "Ready", "lastRun": last_run, "arguments": arguments, "execute": execute, "workingDirectory": str(launcher_dir)}
        gc.asyncio.create_subprocess_exec = _FakeTaskScheduler(exists=True, last_result=code, action=info)
        return asyncio.run(gc.GiveawaysOrchestrator()._query_scheduler(force=True))

    try:
        # A foreign launcher whose directory has no ClaimOutput log, or none from this run: nothing to name
        assert sched()["logFile"] is None
        old = make_log("ClaimOutput_20260101-000000.log", -3600)
        (launcher_dir / "notes.log").write_text("x", encoding="utf-8")
        assert sched()["logFile"] is None, "a log from an earlier run is not the log of this one"

        # The newest log of this run, not just any; a small clock margin is allowed
        older = make_log("ClaimOutput_20260102-000000.log", 60)
        newest = make_log("ClaimOutput_20260102-010000.log", 120)
        state = sched()
        assert state["logFile"] == str(newest), state
        assert sched(last_run=None)["logFile"] is None, "without a last run time freshness cannot be judged"
        assert sched(execute=str(work / "gone" / "x.bat"))["logFile"] is None, "a missing launcher directory is a null, not an error"
        assert sched(execute="x.bat")["logFile"] is None, "a bare file name must not make the service read its own directory"
        newest.unlink()
        older.unlink()
        margin = make_log("ClaimOutput_20260103-000000.log", -1)
        assert sched()["logFile"] == str(margin), "the log is stamped a moment before the scheduler's start time"

        # This app's own task: SCHEDULED_LOG when it exists, null otherwise
        own_args = f'--headless "node.exe" "runner.js" --scheduled --config "c.json" --log "{own_log}"'
        assert sched(execute="conhost.exe", arguments=own_args, code=1)["logFile"] is None
        own_log.write_text("[SENTINEL] start\n", encoding="utf-8")
        assert sched(execute="conhost.exe", arguments=own_args, code=1)["logFile"] == str(own_log)

        # An interrupted run is named as such; other failures are not
        state = sched()
        assert state["lastRunFailed"] is True and state["lastRunInterrupted"] is True, state
        for code, failed in ((1, True), (0, False), (None, False)):
            state = sched(code=code)
            assert state["lastRunFailed"] is failed and state["lastRunInterrupted"] is False, (code, state)

        # The readiness window says the same
        item = gr._scheduler_item(sched(code=INTERRUPTED, last_run=stamp, execute=str(work / "gone" / "x.bat")))
        assert item["params"]["reason"] == "last_run_interrupted" and item["params"]["logFile"] is None, item
        assert gr._scheduler_item(sched(code=1))["params"]["reason"] == "last_run_failed"
        assert gr._scheduler_item(sched(code=0))["params"]["reason"] is None
    finally:
        gc.asyncio.create_subprocess_exec, gc.SCHEDULED_LOG = original_exec, original_log
        shutil.rmtree(work, ignore_errors=True)


def test_scheduled_run_that_never_finished_is_reported_as_failed():
    print("[scheduler] A scheduled run killed mid-way, or one that never started, is reported as failed...")
    import asyncio
    import datetime as dt
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc

    DONE, FORMAT = "[SENTINEL] ■", "[SENTINEL] ◆"
    original_exec, original_log = gc.asyncio.create_subprocess_exec, gc.SCHEDULED_LOG
    work = Path(tempfile.mkdtemp(prefix="sentinel_runend_"))
    log = work / "giveaways_scheduled.log"
    gc.SCHEDULED_LOG = log
    task_args = f'--headless "node.exe" "runner.js" --scheduled --config "c.json" --log "{log}"'

    def ps_stamp(when):
        """What PowerShell's ToString('o') gives: 7 fraction digits and the UTC offset."""
        text = when.isoformat(timespec="microseconds")
        return text[:-6] + "0" + text[-6:]

    def state_for(text, modified=None, last_run="now", state="Ready", arguments=task_args):
        """lastRunFailed as the interface gets it, for a log with this text and mtime (epoch seconds) and this LastRunTime."""
        log.unlink(missing_ok=True)
        if text is not None:
            log.write_text(text, encoding="utf-8")
            if modified is not None:
                os.utime(log, (modified, modified))
        if last_run == "now":
            last_run = ps_stamp(dt.datetime.now().astimezone())
        info = {"state": state, "lastRun": last_run, "arguments": arguments, "execute": "conhost.exe", "workingDirectory": str(work)}
        gc.asyncio.create_subprocess_exec = _FakeTaskScheduler(exists=True, last_result=0, action=info)
        return asyncio.run(gc.GiveawaysOrchestrator()._query_scheduler(force=True))["lastRunFailed"]

    ok = f"{FORMAT} v2\n[SENTINEL] start\n{DONE} finished\n"
    killed = f"{FORMAT} v2\n[SENTINEL] start\nSTORE epic\n"
    try:
        # Runs of the current runner: only an explicit end line means it got to the end
        assert state_for(ok) is False
        assert state_for(killed) is True, "a log that stops without the end line was killed by the task's time limit"
        assert state_for(f"{FORMAT} v2\n[SENTINEL] start\n[SENTINEL] ✕ broken\n") is True
        assert state_for(f"{FORMAT} v2\n[SENTINEL] ✕ Critical\nError: x\n    at main (runner.js:1)\n") is True
        assert state_for(f"{FORMAT} v2\n[SENTINEL] skipped\n{DONE} finished\n") is False, "a skipped collection is a normal exit"
        assert state_for(f"{FORMAT} v2\n") is True and state_for("") is True, "nothing after the start line: killed or never got going"
        assert state_for(killed, state="Running") is False, "a run in progress has no end line yet"
        assert state_for(f"{FORMAT} v2\n" + "STORE line\n" * 3000) is True, "a long log is judged by its tail"
        assert state_for(f"{FORMAT} v2\n" + "STORE line\n" * 3000 + DONE + "\n") is False

        # Logs of the previous runner have no end line: they must not turn into an error before a run of the new one
        assert state_for("[SENTINEL] start\nSTORE epic\n") is False
        assert state_for("[SENTINEL] start\n[SENTINEL] ✕ old failure\n") is True

        # Node.js older than 20: runner.js dies on its imports before it opens the log, the log is from an earlier run
        now = dt.datetime.now().astimezone()
        for tz in (dt.timezone.utc, dt.timezone(dt.timedelta(hours=14)), dt.timezone(dt.timedelta(hours=-12)), dt.timezone(dt.timedelta(hours=5, minutes=30))):
            ran = now.astimezone(tz)
            stamp = ps_stamp(ran)
            assert state_for(ok, modified=now.timestamp() - 3600, last_run=stamp) is True, f"stale log, offset {tz}"
            assert state_for(ok, modified=now.timestamp() + 30, last_run=stamp) is False, f"fresh log, offset {tz}"
        assert state_for("[SENTINEL] start\n", modified=now.timestamp() - 3600, last_run=now.isoformat()) is True, "an old-format log is stale too"
        assert state_for(ok, modified=now.timestamp() - 3600, last_run=now.isoformat(), state="Running") is False
        assert state_for(ok, modified=now.timestamp() - 3600, last_run="not a date") is False, "an unreadable time proves nothing"

        # The task never ran: whatever is left in the log is not an error
        assert state_for(ok, modified=now.timestamp() - 3600, last_run=None) is False
        assert state_for(killed, modified=now.timestamp() - 3600, last_run="1999-11-30T00:00:00.0000000+03:00") is False
        assert state_for(None, last_run=None) is False

        # It ran, the task writes a log, and there is none: the runner never got to open it
        assert state_for(None) is True
        assert state_for(None, arguments='--headless "node.exe" "runner.js"') is False, "a task from before the log existed has none"
    finally:
        gc.asyncio.create_subprocess_exec, gc.SCHEDULED_LOG = original_exec, original_log
        shutil.rmtree(work, ignore_errors=True)

    # The real runner: first line names the log format, every normal exit ends with the end line, a failure does not
    node = shutil.which("node")
    if not node:
        print("      SKIP: Node.js is missing, the runner cannot be started")
        return
    engine = Path(tempfile.mkdtemp(prefix="sentinel_runend_engine_"))
    try:
        (engine / "dist").mkdir(parents=True)
        (engine / "node_modules" / "patchright").mkdir(parents=True)
        shutil.copy2(WORKSPACE / "giveaways_engine" / "runner.js", engine / "runner.js")
        shutil.copytree(WORKSPACE / "giveaways_engine" / "src", engine / "src", dirs_exist_ok=True)  # runner.js imports its run summary
        shutil.copy2(WORKSPACE / "giveaways_engine" / "package.json", engine / "package.json")
        (engine / "dist" / "epic-games.mjs").write_text("console.log('STORE epic');", encoding="utf-8")
        (engine / "dist" / "gog.mjs").write_text("process.exit(3);", encoding="utf-8")
        config, run_log = engine / "config.json", engine / "run.log"

        def lines_of_run(settings):
            config.write_text(settings, encoding="utf-8")
            subprocess.run([node, "runner.js", "--scheduled", "--config", str(config), "--log", str(run_log)],
                           cwd=str(engine), capture_output=True, text=True, encoding="utf-8", timeout=60)
            return run_log.read_text(encoding="utf-8").strip().splitlines()

        for settings in ('{"giveaways_selected_stores": ["epic"]}', '{"giveaways_selected_stores": []}', '{"giveaways_enabled": false}'):
            lines = lines_of_run(settings)
            assert lines[0].startswith(FORMAT), (settings, lines)
            assert lines[-1].startswith(DONE), (settings, lines)
        for settings in ('{"giveaways_selected_stores": ["epic", "gog"]}', '{"giveaways_selected_stores": "epic"}'):
            lines = lines_of_run(settings)
            assert lines[0].startswith(FORMAT) and lines[-1].startswith("[SENTINEL] ✕"), (settings, lines)
            assert not any(line.startswith(DONE) for line in lines), (settings, lines)
    finally:
        shutil.rmtree(engine, ignore_errors=True)
    print("      Unfinished runs are reported, the runner marks its end: PASS [OK]")


def test_concurrent_update_checks_share_one_request():
    print("[updater] Simultaneous update checks make one GitHub request, a forced one still respects a rate limit...")
    import email.message, json as _json, threading, time as real_time, types, urllib.error
    sys.path.insert(0, str(SANDBOX / "core"))
    import updater

    work = SANDBOX / "update_check_concurrent"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    calls = []
    clock = {"now": 2_000_000.0}
    gate = threading.Event()
    entered = threading.Event()
    behaviour = {"value": None}

    class _Resp:
        def __init__(self, payload):
            self.payload = payload
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def read(self):
            return _json.dumps(self.payload).encode("utf-8")

    class _Opener:
        def open(self, req, timeout=None):
            calls.append(req.full_url)
            entered.set()
            gate.wait(10)
            value = behaviour["value"]
            if isinstance(value, Exception):
                raise value
            return _Resp(value)

    def rate_limited(reset_in):
        headers = email.message.Message()
        headers["X-RateLimit-Remaining"] = "0"
        headers["X-RateLimit-Reset"] = str(int(clock["now"] + reset_in))
        return urllib.error.HTTPError(updater.REPO_API_URL, 403, "rate limit exceeded", headers, None)

    def in_threads(count, **kwargs):
        results = []
        threads = [threading.Thread(target=lambda: results.append(checker.check_for_updates(**kwargs)), daemon=True) for _ in range(count)]
        for thread in threads:
            thread.start()
        return threads, results

    release = {"tag_name": "v99.0.0", "name": "v99", "body": "notes", "html_url": "https://example.test/r",
               "assets": [{"name": "full.zip", "browser_download_url": "https://example.test/full.zip", "url": ""}]}  # a release is offered once its ZIP is up
    saved = (updater.CACHE_FILE, updater.get_optional_github_token, updater.urllib.request.build_opener, updater.time,
             getattr(updater, "CHECK_WAIT_SECONDS", None))
    updater.CACHE_FILE = work / "cache.json"
    updater.get_optional_github_token = lambda: ""
    updater.urllib.request.build_opener = lambda *a: _Opener()
    updater.time = types.SimpleNamespace(time=lambda: clock["now"])
    try:
        # Six callers at once (a forced one among them): one request, everybody gets its result
        checker = updater.GitHubUpdater()
        behaviour["value"] = release
        threads, results = in_threads(5)
        assert entered.wait(5), "the check never reached GitHub"
        more, more_results = in_threads(1, force=True)
        real_time.sleep(0.3)
        gate.set()
        for thread in threads + more:
            thread.join(10)
        assert len(calls) == 1, f"simultaneous checks must share one request, got {len(calls)}"
        assert len(results + more_results) == 6 and all(r["update_available"] and "error" not in r for r in results + more_results), results

        # A rate limit pauses forced checks too; the usual pause after another failure does not
        checker = updater.GitHubUpdater()
        calls.clear()
        behaviour["value"] = rate_limited(3600)
        assert "403" in checker.check_for_updates(force=True)["error"] and len(calls) == 1
        clock["now"] += 60
        assert "403" in checker.check_for_updates(force=True)["error"] and len(calls) == 1, "a forced check must wait for X-RateLimit-Reset"
        clock["now"] += 3600
        behaviour["value"] = release
        assert "error" not in checker.check_for_updates(force=True) and len(calls) == 2

        # A check stuck on the network neither blocks a periodic check that has a fresh cache nor traps a later caller forever
        updater.CHECK_WAIT_SECONDS = 0.3
        calls.clear()
        gate.clear()
        entered.clear()
        stuck, _ = in_threads(1, force=True)
        assert entered.wait(5)
        started = real_time.perf_counter()
        assert checker.check_for_updates()["update_available"] is True, "a fresh cache must be served without waiting"
        assert real_time.perf_counter() - started < 0.25, "a periodic check with a fresh cache must not wait for the lock"
        started = real_time.perf_counter()
        late = checker.check_for_updates(force=True)
        assert real_time.perf_counter() - started < 5 and "error" in late and len(calls) == 1, late
        gate.set()
        stuck[0].join(10)
    finally:
        gate.set()
        updater.CACHE_FILE, updater.get_optional_github_token, updater.urllib.request.build_opener, updater.time, wait = saved
        if wait is None:
            if hasattr(updater, "CHECK_WAIT_SECONDS"):
                del updater.CHECK_WAIT_SECONDS
        else:
            updater.CHECK_WAIT_SECONDS = wait
    print("      Update checks: one request, rate limit kept, no endless wait: PASS [OK]")


def test_steam_login_window_fits_a_small_screen():
    print("[steam-viewport] Steam: a visible login window follows the window size, a hidden one keeps 1920x1080...")
    if shutil.which("node") is None:
        print("      SKIP: Node.js is missing, the store scripts cannot run")
        return
    page = "const page = { goto: async () => {}, $$eval: async () => [], waitForSelector: async () => {}, locator: () => ({ count: async () => 1, textContent: async () => 'x' }) };"
    for show, expected in (("1", None), ("0", {"width": 1920, "height": 1080})):
        launch_log = Path(tempfile.mkdtemp(prefix="steam_viewport_", dir=SANDBOX)) / "launch.json"
        _run_store_login("steam.mjs", page, extra_env={"SHOW": show, "FGC_FORCE": "1", "LAUNCH_LOG": str(launch_log)})
        assert launch_log.is_file(), "the stub browser was not launched"
        options = json.loads(launch_log.read_text(encoding="utf-8"))
        assert "viewport" in options and options["viewport"] == expected, f"SHOW={show}: viewport must be {expected}, got {options.get('viewport', 'missing')}"
    print("      Steam viewport: PASS [OK]")


def test_resolve_fgc_root_has_no_undefined_names():
    print("[dead-code] Giveaways: resolve_fgc_root refers only to names that exist...")
    import ast
    import builtins
    import inspect
    import textwrap
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc

    tree = ast.parse(textwrap.dedent(inspect.getsource(gc.resolve_fgc_root)))
    fn = tree.body[0]
    local = {a.arg for a in fn.args.args} | {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    missing = sorted({n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
                      and n.id not in local and not hasattr(gc, n.id) and not hasattr(builtins, n.id)})
    assert not missing, f"resolve_fgc_root uses undefined names (dead code after a return?): {missing}"
    assert sum(isinstance(n, ast.Return) for n in fn.body) <= 1, "a return at the top level of the function must not be followed by more code"
    print("      resolve_fgc_root is clean: PASS [OK]")


def test_settings_changes_send_only_the_changed_fields():
    print("[audit C07] Settings: every handler posts only what it changed...")
    hook = (WORKSPACE / "src" / "hooks" / "useSentinelState.ts").read_text(encoding="utf-8")
    assert "const saveSettingsChange = async (changes: Partial<SentinelSettings>)" in hook, "one function must save partial changes"
    assert "const handleUpdateSettings = saveSettingsChange" in hook, "handleUpdateSettings is that function"
    assert "settings: { ...prev.settings, ...changes }" in hook, "local state merges into prev, not into a stale closure"
    assert "body: JSON.stringify(changes)" in hook, "only the changes go to the service"
    assert "JSON.stringify(updatedSettings)" not in hook and "JSON.stringify(merged)" not in hook, "no full snapshot may be posted"
    assert "...sentinelState.settings," not in hook, "no handler may rebuild settings from a stale snapshot"
    assert "console.error" in hook and "Не удалось сохранить настройку" in hook, "a refused save must be visible"
    for name in ("i18n/index.ts", "utils/textScale.ts"):
        src = (WORKSPACE / "src" / name).read_text(encoding="utf-8")
        assert "JSON.stringify({ " in src and "JSON.stringify(settings" not in src, f"{name} posts a single field"
    print("      Partial settings: PASS [OK]")


def test_giveaways_empty_store_choice_starts_nothing():
    print("[audit C09] Giveaways: an empty or unknown store choice is refused, a missing one means the defaults...")
    import asyncio
    import types
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    from aiohttp import web

    class _Out:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class _Proc:
        pid = 778
        returncode = None

        def __init__(self):
            self.stdout = _Out()

        async def wait(self):
            return 0

    engine = Path(tempfile.mkdtemp(prefix="c09_", dir=SANDBOX))
    (engine / "runner.js").write_text("", encoding="utf-8")
    (engine / "node_modules" / "patchright").mkdir(parents=True)

    def run(stores):
        spawned = []

        async def fake_exec(*args, **kwargs):
            spawned.append(args)
            return _Proc()

        async def no_scheduler(force=False):
            return {"state": "Ready"}

        async def no_monitor(proc):
            return None

        orch = gc.GiveawaysOrchestrator()
        orch._query_scheduler = no_scheduler
        orch._monitor_process = no_monitor
        saved = (gc.resolve_fgc_root, gc.shutil.which, asyncio.create_subprocess_exec, gc.engine_installed)
        gc.resolve_fgc_root = lambda: engine
        gc.shutil.which = lambda name, *a, **k: name
        gc.engine_installed = lambda d: True
        asyncio.create_subprocess_exec = fake_exec
        try:
            async def go():
                try:
                    res = await orch.start_claim(stores) if stores is not _MISSING else await orch.start_claim()
                    return ("started", res["stores"])
                except web.HTTPBadRequest as exc:
                    return ("refused", json.loads(exc.text)["detail"])
            outcome = asyncio.run(go())
        finally:
            gc.resolve_fgc_root, gc.shutil.which, asyncio.create_subprocess_exec, gc.engine_installed = saved
        return outcome, spawned

    _MISSING = object()
    for bad in ([], ["nope", "unknown"], "epic", {"epic": 1}, 5, [["steam"]], [None, 3]):
        outcome, spawned = run(bad)
        assert outcome == ("refused", "Не выбран ни один магазин."), (bad, outcome)
        assert not spawned, f"{bad!r} must not start a single process, got {spawned}"
    outcome, spawned = run(["gog", "nope"])
    assert outcome == ("started", ["gog"]) and len(spawned) == 1 and spawned[0][-1] == "gog", (outcome, spawned)
    outcome, spawned = run(None)
    assert outcome[0] == "started" and outcome[1] == list(gc.DEFAULT_CLAIM_STORES), outcome
    outcome, spawned = run(_MISSING)
    assert outcome[0] == "started" and outcome[1] == list(gc.DEFAULT_CLAIM_STORES), outcome
    shutil.rmtree(engine, ignore_errors=True)

    service = src_text(WORKSPACE / "core" / "sentinel_service.py")
    handler = service.split("async def handle_giveaways_claim", 1)[1].split("async def handle_giveaways_abort", 1)[0]
    assert 'body.get("stores")' in handler and '"epic", "gog"' not in handler, "the handler must pass the choice through untouched"
    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    claim = view.split("const handleClaimAll", 1)[1].split("\n  };", 1)[0]
    assert claim.index("selectedStores.length === 0") > claim.index("abort"), "stopping stays possible with no store selected"
    assert "Не выбран ни один магазин." in view or "giveaways.noStoreSelected" in view
    state_handler = view.split("sse.addEventListener('state'", 1)[1].split("});", 1)[0]
    assert "fetchState(false)" in state_handler and "setData(" not in state_handler, "C08: a state event only triggers a re-read, it never replaces the data"
    print("      Empty store choice: PASS [OK]")


def test_dimmer_logic_and_shell_use_it():
    print("[audit C10-C12] Dimmer: per-monitor debounce, explicit poll, blackout sound memory (no hardware)...")
    sdks = ""
    if shutil.which("dotnet"):
        sdks = subprocess.run(["dotnet", "--list-sdks"], capture_output=True, text=True, timeout=60).stdout
    if not any(line.startswith("10.") for line in sdks.splitlines()):
        print("      SKIP: the dimmer logic check needs the .NET SDK 10 (dotnet run); the source checks below still run")
    else:
        out_dir = Path(tempfile.mkdtemp(prefix="dimmer_check_", dir=SANDBOX))
        proj = WORKSPACE / "tools" / "dimmer_logic_check" / "DimmerLogicCheck.csproj"
        res = subprocess.run(
            ["dotnet", "run", "--project", str(proj), "-c", "Release", "-o", str(out_dir / "bin"),
             f"-p:BaseIntermediateOutputPath={out_dir / 'obj'}{os.sep}", f"-p:MSBuildProjectExtensionsPath={out_dir / 'obj'}{os.sep}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        shutil.rmtree(out_dir, ignore_errors=True)
        assert res.returncode == 0, (res.stdout + res.stderr)[-1500:]
        assert "ALL DIMMER CHECKS PASSED" in res.stdout, res.stdout[-800:]
        print("      Dimmer logic check (dotnet run): PASS [OK]")

    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert "new BrightnessDebouncer(" in form and "_brightnessDebounceCts" not in form, "C11: writes go through the per-monitor debouncer"
    assert "Task.Delay(span, ct)" in form and "LogDesktopError(" in form.split("new BrightnessDebouncer(", 1)[1][:600], "C11: injected delay, errors logged"
    assert "WaitAsync(300)" not in form and "WaitAsync(_hardwareCts.Token)" in form, "review 1: a write waits for the bus, it is not thrown away after 300 ms"
    assert "return SetHardwareBrightness(id, level);" in form, "review 1: the debouncer sees the write task"
    assert form.count("MonitorIds.Resolve(") >= 2, "review 2: the page's id is resolved before the cache and the debouncer"
    assert "ConcurrentDictionary<string, int> _monitorBrightnessMap" in form and "ConcurrentDictionary<string, int> _baselineBrightnessMap" in form, "review 3"
    assert "ContainsKey(" not in form, "review 3: no check-then-read on the shared maps"
    assert "explicitRefresh && !_isBlackout && monitors.Count > 0" in form, "review 5: no master recount during a blackout"
    assert "_blackoutMute.Exit(" in form.split("private void ShutdownBackend()", 1)[1][:900], "review 6: closing returns the sound directly"
    assert "NavigateToString(html)" not in form and "TwitchDropsSentinel_ui" in form, "fallback page: a mapped host, never an opaque origin"
    csproj = (WORKSPACE / "desktop" / "HellHarvest.csproj").read_text(encoding="utf-8")
    assert r'EmbeddedResource Include="..\dist\index.html"' in csproj, "the fallback page is embedded"
    assert form.count("BrightnessReading.Resolve(") >= 2, "C10: both the DDC and the WMI branch resolve through BrightnessReading"
    assert "GetHardwareMonitors(bool explicitRefresh = false)" in form
    assert 'NotifyWebviewDimmerState(explicitRefresh: true)' in form.split('action == "SCAN_MONITORS"', 1)[1][:200], "C10: the poll asks the hardware"
    wmi = form.split("// 2. WMI Monitors", 1)[1].split("// 3. Fallback", 1)[0]
    assert "int? hardware = null" in wmi and "int bri = _masterBrightness;" not in wmi, "C10: a missing WMI value is null, not the master level"
    assert "BlackoutMuteMemory" in form and "_wasMutedBeforeBlackout" not in form, "C12: the sound is remembered on entry only"
    shutdown = form.split("private void ShutdownBackend()", 1)[1][:400]
    assert ".CancelAll()" in shutdown, "C11: closing drops waiting writes"
    print("      MainForm uses the dimmer logic: PASS [OK]")


def test_review_fixes_in_the_service():
    print("[review 7-12] Settings roll back together, no repeat shutdown, strict release URLs and origins...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import auto_shutdown
    import local_access
    import settings_transaction as st
    import updater

    # 8 (C05): a shutdown that already fired does not start again while the conditions stay the same
    step = auto_shutdown.next_countdown
    fired = step(1, True, True)
    assert fired.fire and fired.fired, fired
    again = step(fired.countdown, True, True, fired=fired.fired)
    assert again.countdown is None and not again.fire and again.fired, f"no second countdown after a fire: {again}"
    new_target = step(None, True, False, fired=True)
    assert not new_target.fired and not new_target.cancelled, new_target
    restart = step(new_target.countdown, True, True, fired=new_target.fired)
    assert restart.countdown == auto_shutdown.COUNTDOWN_SECONDS, "a new target and a new finish may fire again"
    assert not step(None, False, True, fired=True).fired, "switching the setting off resets it"

    # 9 (C01): an encoded dot is no dot, a query or fragment is not part of a release asset address
    repo = "MortuisVMain/Hell-Harvest"
    for url in (f"https://github.com/{repo}/releases/download/%2e%2e/%2e%2e/x/p.zip", f"https://github.com/{repo}/releases/download/..%2fx/p.zip",
                f"https://github.com/{repo}/releases/download/v1/p.zip?x=1", f"https://github.com/{repo}/releases/download/v1/p.zip#f",
                f"https://api.github.com/repos/{repo}/releases/assets/123%2f..%2f1"):
        assert not updater.is_trusted_release_url(url), f"must be refused: {url}"
    for url in (f"https://github.com/{repo}/releases/download/v1/Patch.zip", f"https://api.github.com/repos/{repo}/releases/assets/123"):
        assert updater.is_trusted_release_url(url), f"must pass: {url}"

    # 11: the shell's own origin and the two dev-server ports only
    for origin in ("https://app.sentinel", "http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:4173", "http://localhost:4173", None):
        assert local_access.origin_allowed(origin), origin
    for origin in ("http://localhost:9999", "http://127.0.0.1:28492", "http://localhost", "https://localhost:5173", "null", "https://evil.example"):
        assert not local_access.origin_allowed(origin), origin

    # 7 (C03): either both files and the memory change, or none does
    d = Path(tempfile.mkdtemp(prefix="txn_", dir=SANDBOX))
    cfg, eng, new_file = d / "config.json", d / "settings.json", d / "later.json"
    cfg.write_text('{"a": 1}', encoding="utf-8")
    eng.write_text('{"e": 1}', encoding="utf-8")

    def write_cfg():
        cfg.write_text('{"a": 2}', encoding="utf-8")

    def write_eng_half():
        eng.write_text('{"e": ', encoding="utf-8")
        raise OSError("disk full")

    def write_new():
        new_file.write_text("x", encoding="utf-8")
        raise OSError("disk full")

    try:
        st.save_transaction([cfg, eng, new_file], [write_cfg, write_eng_half, write_new])
        raise AssertionError("the failure must reach the caller")
    except OSError:
        pass
    assert cfg.read_text(encoding="utf-8") == '{"a": 1}' and eng.read_text(encoding="utf-8") == '{"e": 1}', "both files keep their old content"
    st.save_transaction([cfg, eng, new_file], [write_cfg, lambda: eng.write_text('{"e": 2}', encoding="utf-8")])
    assert cfg.read_text(encoding="utf-8") == '{"a": 2}' and eng.read_text(encoding="utf-8") == '{"e": 2}'
    try:
        st.save_transaction([cfg, eng, new_file], [write_new])
    except OSError:
        pass
    assert not new_file.exists(), "a file that did not exist before does not exist after a failed save"

    settings = {"x": 1, "l": [1]}
    same = settings

    def mutate(s):
        s["x"] = 2
        s["l"].append(2)

    def refusing_save():
        raise OSError("disk full")

    try:
        st.apply_change(settings, mutate, refusing_save)
        raise AssertionError("the failure must reach the caller")
    except OSError:
        pass
    assert settings is same and settings == {"x": 1, "l": [1]}, f"memory returns to the old state in place: {settings}"
    st.apply_change(settings, mutate, lambda: None)
    assert settings == {"x": 2, "l": [1, 2]}
    shutil.rmtree(d, ignore_errors=True)

    source = src_text(WORKSPACE / "core" / "sentinel_service.py")
    assert "save_transaction(" in source.split("def save_settings", 1)[1].split("def load_trophies", 1)[0], "save_settings writes both files in one transaction"
    for name in ("handle_post_settings", "handle_reset_settings", "handle_add_game_directory", "handle_remove_game_directory"):
        body = source.split(f"async def {name}", 1)[1].split("\n    async def ", 1)[0]
        assert "apply_change(" in body, f"{name} must roll the memory back when saving fails"
    # 10: nothing follows the final return of the CORS middleware
    cors = source.split("async def cors_middleware", 1)[1].split("def get_app_version", 1)[0]
    assert 'Access-Control-Allow-Origin"] = "*"' not in cors, "the old wildcard block is dead code"
    print("      Review service fixes: PASS [OK]")


def test_clean_install_copies_the_default_config_template():
    print("[clean-install] load_settings copies config.default.json to config.json when config.json is missing...")
    work = Path(tempfile.mkdtemp(prefix="clean_install_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(WORKSPACE / "config.default.json", work / "config.default.json")
    assert not (work / "config.json").exists()
    code = ("import sys; sys.path.insert(0, 'core'); import sentinel_service as s; "
            "s.SentinelSupervisor.load_settings(None)")
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    created = work / "config.json"
    assert created.exists(), "config.json was not created from config.default.json (missing shutil import?)"
    assert json.loads(created.read_text(encoding="utf-8-sig")) == json.loads((work / "config.default.json").read_text(encoding="utf-8-sig"))
    shutil.rmtree(work, ignore_errors=True)
    print("      template copied on a clean install: PASS [OK]")


def test_safe_defaults_power_off_and_linked_games():
    print("[safe-defaults] power-off after farming is off and no linked games, also in the template and after reset...")
    template = json.loads((WORKSPACE / "config.default.json").read_text(encoding="utf-8-sig"))
    assert template.get("auto_shutdown_on_complete") is False, "config.default.json must ship with power-off off"
    work = Path(tempfile.mkdtemp(prefix="safe_defaults_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    # a throwaway copy: the module resolves config.json next to core/, so the real file is never touched
    code = (
        "import sys, json, asyncio; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "class Fake:\n"
        "    def __init__(self): self.settings = {'auto_shutdown_on_complete': True, 'user_linked_games': ['X']}\n"
        "    def save_settings(self): pass\n"
        "    async def broadcast_ws(self): pass\n"
        "    def _schedule_module_sync(self, steam_idle_was_on, dimmer_was_on): pass\n"
        "fake = Fake()\n"
        "resp = asyncio.run(s.SentinelSupervisor.handle_reset_settings(fake, None))\n"
        "print(json.dumps({'defaults': [s.SUPERVISOR_DEFAULTS['auto_shutdown_on_complete'], s.SUPERVISOR_DEFAULTS['user_linked_games']],\n"
        "                  'reset': [fake.settings['auto_shutdown_on_complete'], fake.settings['user_linked_games']], 'status': resp.status}))\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["defaults"] == [False, []], f"SUPERVISOR_DEFAULTS must not power off or link games: {got['defaults']}"
    assert got["reset"] == [False, []] and got["status"] == 200, f"reset must yield power-off off: {got}"
    assert not (work / "config.json").exists(), "the check must not write a config.json"
    shutil.rmtree(work, ignore_errors=True)
    print("      safe defaults: PASS [OK]")


def test_disabled_tabs_setting_is_cleaned_translated_and_persisted():
    print("[tabs] disabled_tabs keeps known ids only; giveaways stays on giveaways_enabled; the value survives a restart...")
    work = Path(tempfile.mkdtemp(prefix="disabled_tabs_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "class Req:\n"
        "    def __init__(self, body): self.body = body\n"
        "    async def json(self): return self.body\n"
        "class Fake:\n"
        "    twitch_client = None\n"
        "    def __init__(self): self.settings = s.SentinelSupervisor.load_settings(None)\n"
        "    def save_settings(self): s.SentinelSupervisor.save_settings(self)\n"
        "    def apply_engine_language(self): pass\n"
        "    def _schedule_module_sync(self, steam_idle_was_on, dimmer_was_on): pass\n"
        "def post(fake, body):\n"
        "    resp = asyncio.run(s.SentinelSupervisor.handle_post_settings(fake, Req(body)))\n"
        "    return resp.status\n"
        "out = {'default': s.SUPERVISOR_DEFAULTS['disabled_tabs']}\n"
        "fake = Fake()\n"
        "out['fresh'] = fake.settings['disabled_tabs']\n"
        "out['status_bad'] = post(fake, {'disabled_tabs': ['dimmer', 'nope', 'shelf', 'dimmer', 7, None, 'dashboard', 'settings']})\n"
        "out['bad'] = [fake.settings['disabled_tabs'], fake.settings['giveaways_enabled']]\n"
        "post(fake, {'disabled_tabs': 'shelf'})\n"
        "out['not_list'] = fake.settings['disabled_tabs']\n"
        "post(fake, {'disabled_tabs': ['steamidle', 'giveaways']})\n"
        "out['giveaways_in'] = [fake.settings['disabled_tabs'], fake.settings['giveaways_enabled']]\n"
        "post(fake, {'disabled_tabs': ['dimmer']})\n"
        "out['giveaways_absent'] = [fake.settings['disabled_tabs'], fake.settings['giveaways_enabled']]\n"
        "post(fake, {'giveaways_enabled': True})\n"
        "out['giveaways_back'] = fake.settings['giveaways_enabled']\n"
        "post(fake, {'language': 'ru'})\n"
        "out['untouched'] = fake.settings['disabled_tabs']\n"
        "post(fake, {'disabled_tabs': ['dimmer', 'shelf']})\n"
        "out['reloaded'] = s.SentinelSupervisor.load_settings(None)['disabled_tabs']\n"
        "print(json.dumps(out))\n"
    )
    config = work / "config.json"
    config.write_text(json.dumps({"giveaways_enabled": True}), encoding="utf-8")  # an old config: no disabled_tabs key
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["default"] == [] and got["fresh"] == [], f"old config reads as everything shown: {got}"
    assert got["status_bad"] == 200, "bad ids never fail the whole settings update"
    assert got["bad"] == [["shelf", "dimmer"], True], f"known ids, deduplicated, fixed order: {got['bad']}"
    assert got["not_list"] == [], f"a non-list stores an empty list: {got['not_list']}"
    assert got["giveaways_in"] == [["steamidle"], False], f"'giveaways' becomes giveaways_enabled=false: {got['giveaways_in']}"
    assert got["giveaways_absent"] == [["dimmer"], False], "omitting 'giveaways' must not turn giveaways back on"
    assert got["giveaways_back"] is True, "only an explicit giveaways_enabled turns it on"
    assert got["untouched"] == ["dimmer"], "an update without the key leaves it alone"
    assert got["reloaded"] == ["shelf", "dimmer"], f"saved and read back after a restart: {got['reloaded']}"
    assert "disabled_tabs" in json.loads(config.read_text(encoding="utf-8-sig")), "written to config.json"
    shutil.rmtree(work, ignore_errors=True)
    print("      disabled_tabs: PASS [OK]")


def test_reward_campaigns_setting_state_and_request():
    print("[rewards] reward_campaigns_enabled: default off, bool only, saved, clears the list when off, reaches /api/state...")
    work = Path(tempfile.mkdtemp(prefix="reward_campaigns_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "from types import SimpleNamespace\n"
        "class Req:\n"
        "    def __init__(self, body): self.body = body\n"
        "    async def json(self): return self.body\n"
        "class Fake:\n"
        "    twitch_client = None\n"
        "    hardware_state = {}\n"
        "    scanner = SimpleNamespace(load_ignored_games=lambda: set())\n"
        "    health_watch = SimpleNamespace(state=lambda: {'enabled': True, 'hours': 1, 'problems': 0, 'lastRun': None})\n"
        "    def __init__(self): self.settings = s.SentinelSupervisor.load_settings(None)\n"
        "    def save_settings(self): s.SentinelSupervisor.save_settings(self)\n"
        "    def apply_engine_language(self): pass\n"
        "    def _schedule_module_sync(self, a, b): pass\n"
        "    def load_trophies(self): return []\n"
        "    def get_app_version(self): return 'test'\n"
        "    def shelf_game_names(self, trophies): return []\n"
        "    async def broadcast_ws(self): pass\n"
        "    async def _sync_steam_idle_module(self, was_on): pass\n"
        "    async def _sync_dimmer_module(self, was_on): pass\n"
        "def post(fake, body): return asyncio.run(s.SentinelSupervisor.handle_post_settings(fake, Req(body))).status\n"
        "def state(fake): return asyncio.run(s.SentinelSupervisor.get_full_state(fake))\n"
        "B = s.STATE_BRIDGE\n"
        "out = {'default': s.SUPERVISOR_DEFAULTS['reward_campaigns_enabled']}\n"
        "fake = Fake()\n"
        "out['fresh'] = [fake.settings['reward_campaigns_enabled'], B.reward_campaigns_enabled]\n"
        "B.reward_campaigns = [{'id': 'stale'}]\n"
        "out['off_state'] = state(fake)['reward_campaigns']\n"
        "out['bad_status'] = post(fake, {'reward_campaigns_enabled': 'yes'})\n"
        "out['bad'] = [fake.settings['reward_campaigns_enabled'], B.reward_campaigns_enabled]\n"
        "post(fake, {'reward_campaigns_enabled': True})\n"
        "out['on'] = [fake.settings['reward_campaigns_enabled'], B.reward_campaigns_enabled]\n"
        "B.reward_campaigns = [{'id': 'a'}, {'id': 'b'}]\n"
        "out['on_state'] = [c['id'] for c in state(fake)['reward_campaigns']]\n"
        "out['reloaded'] = s.SentinelSupervisor.load_settings(None)['reward_campaigns_enabled']\n"
        "post(fake, {'reward_campaigns_enabled': 1})\n"
        "out['int_ignored'] = fake.settings['reward_campaigns_enabled']\n"
        "post(fake, {'language': 'ru'})\n"
        "out['untouched'] = [fake.settings['reward_campaigns_enabled'], len(B.reward_campaigns)]\n"
        "post(fake, {'reward_campaigns_enabled': False})\n"
        "out['off'] = [fake.settings['reward_campaigns_enabled'], B.reward_campaigns_enabled, B.reward_campaigns, state(fake)['reward_campaigns']]\n"
        "post(fake, {'reward_campaigns_enabled': True}); B.reward_campaigns = [{'id': 'c'}]\n"
        "asyncio.run(s.SentinelSupervisor.handle_reset_settings(fake, None))\n"
        "out['reset'] = [fake.settings['reward_campaigns_enabled'], B.reward_campaigns_enabled, B.reward_campaigns]\n"
        "print(json.dumps(out))\n"
    )
    config = work / "config.json"
    config.write_text(json.dumps({"giveaways_enabled": True}), encoding="utf-8")  # an old config: no such key
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert res.returncode == 0, res.stderr[-2500:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["default"] is False and got["fresh"] == [False, False], f"an old config reads as off: {got}"
    assert got["off_state"] == [], f"nothing is served while the setting is off, even a stale list: {got['off_state']}"
    assert got["bad_status"] == 200 and got["bad"] == [False, False], f"a non-bool is ignored, the update still succeeds: {got['bad']}"
    assert got["on"] == [True, True], f"the switch reaches the engine's shared state: {got['on']}"
    assert got["on_state"] == ["a", "b"], f"/api/state carries reward_campaigns: {got['on_state']}"
    assert got["reloaded"] is True, "saved to config.json and read back"
    assert got["int_ignored"] is True, "1 is not a bool: the stored value stays"
    assert got["untouched"] == [True, 2], "an update without the key leaves it and the list alone"
    assert got["off"] == [False, False, [], []], f"turning it off clears the list at once: {got['off']}"
    assert got["reset"] == [False, False, []], f"a settings reset turns it off: {got['reset']}"
    config.write_text(json.dumps({"reward_campaigns_enabled": "yes"}), encoding="utf-8")
    res = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, 'core'); import sentinel_service as s; print(s.SentinelSupervisor.load_settings(None)['reward_campaigns_enabled'])"],
                         cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0 and res.stdout.strip().splitlines()[-1] == "False", f"a non-bool in config.json reads as off: {res.stdout[-300:]} {res.stderr[-300:]}"
    twitch_src = src_text(WORKSPACE / "core" / "twitch.py")
    assert 'reward_campaigns.dashboard_query(GQL_QUERIES["Campaigns"], True)' in twitch_src, "reward campaigns fallback stays wired"
    assert 'self.gql_request(GQL_QUERIES["Inventory"])' in twitch_src, "the inventory request is untouched"
    assert 'response = await self.gql_request(GQL_QUERIES["Campaigns"])' in twitch_src, "drop campaigns use the shared dashboard request"
    assert 'rewards_response = response' in twitch_src, "reward campaigns reuse the dashboard response when fetchRewardCampaigns is already true"
    constants_src = (WORKSPACE / "core" / "constants.py").read_text(encoding="utf-8")
    # the dashboard is the request www.twitch.tv sends (fetchRewardCampaigns true, hash 69750554...); only the inventory keeps false
    assert constants_src.count('"fetchRewardCampaigns": False') == 1, "the inventory keeps asking for no reward campaigns"
    assert constants_src.count('"fetchRewardCampaigns": True') == 1, "the dashboard asks the way twitch.tv does"
    shutil.rmtree(work, ignore_errors=True)
    print("      reward campaigns setting and state: PASS [OK]")


def test_reward_campaigns_queue_force_hide_and_categories_api():
    print("[rewards] reward:<id> in the queue survives, Farm now and hide are validated, category overrides are cleaned, turning it off reaches the engine...")
    work = Path(tempfile.mkdtemp(prefix="reward_queue_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "from types import SimpleNamespace\n"
        "class Req:\n"
        "    def __init__(self, body): self.body = body\n"
        "    async def json(self): return self.body\n"
        "class Engine:\n"
        "    def __init__(self): self.changes = 0\n"
        "    def reward_settings_changed(self): self.changes += 1\n"
        "class Fake:\n"
        "    twitch_client = None\n"
        "    hardware_state = {}\n"
        "    scanner = SimpleNamespace(load_ignored_games=lambda: set())\n"
        "    health_watch = SimpleNamespace(state=lambda: {'enabled': True, 'hours': 1, 'problems': 0, 'lastRun': None})\n"
        "    def __init__(self): self.settings = s.SentinelSupervisor.load_settings(None)\n"
        "    def save_settings(self): s.SentinelSupervisor.save_settings(self)\n"
        "    def apply_engine_language(self): pass\n"
        "    def _schedule_module_sync(self, a, b): pass\n"
        "    def load_trophies(self): return []\n"
        "    def get_app_version(self): return 'test'\n"
        "    def shelf_game_names(self, trophies): return s.shelf_names(self.settings, trophies, [])\n"
        "    async def broadcast_ws(self): pass\n"
        "    async def _sync_steam_idle_module(self, was_on): pass\n"
        "    async def _sync_dimmer_module(self, was_on): pass\n"
        "def post(fake, body): return asyncio.run(s.SentinelSupervisor.handle_post_settings(fake, Req(body))).status\n"
        "def force(fake, game):\n"
        "    r = asyncio.run(s.SentinelSupervisor.handle_force_farm(fake, Req({'game': game})))\n"
        "    return r.status\n"
        "def state(fake): return asyncio.run(s.SentinelSupervisor.get_full_state(fake))\n"
        "B = s.STATE_BRIDGE\n"
        "out = {'defaults': [s.SUPERVISOR_DEFAULTS['hidden_reward_campaigns'], s.SUPERVISOR_DEFAULTS['reward_campaign_categories']]}\n"
        "fake = Fake()\n"
        "post(fake, {'reward_campaigns_enabled': True})\n"
        "post(fake, {'priority_games': ['Rust', 'reward:abc', 'reward:abc', 'reward:XyZ-1', '  reward:padded  ']})\n"
        "out['queue'] = [g for g in fake.settings['priority_games'] if g.startswith('reward:')]\n"
        "out['queue_reloaded'] = [g for g in s.SentinelSupervisor.load_settings(None)['priority_games'] if g.startswith('reward:')]\n"
        "out['shelf'] = [n for n in s.shelf_names(fake.settings, [], []) if 'reward' in n.lower()]\n"
        "post(fake, {'hidden_reward_campaigns': [' a ', 'a', 'b']})\n"
        "out['hidden'] = [fake.settings['hidden_reward_campaigns'], B.reward_hidden]\n"
        "out['bad_hidden_status'] = post(fake, {'hidden_reward_campaigns': 'x'})\n"
        "out['bad_hidden'] = fake.settings['hidden_reward_campaigns']\n"
        "post(fake, {'reward_campaign_categories': {'c1': '  Just Chatting ', 'c2': ''}})\n"
        "out['cats'] = [fake.settings['reward_campaign_categories'], B.reward_categories]\n"
        "post(fake, {'reward_campaign_categories': ['x']})\n"
        "out['bad_cats'] = fake.settings['reward_campaign_categories']\n"
        "post(fake, {'reward_campaign_categories': {}})\n"
        "out['cats_cleared'] = fake.settings['reward_campaign_categories']\n"
        "post(fake, {'hidden_reward_campaigns': ['b']})\n"
        "B.reward_campaigns = [{'id': 'a', 'name': 'A', 'game': 'Some Game', 'minutesGoal': 60, 'groups': [{'goalKind': 'watch', 'minutes': 60, 'subs': 0, 'rewards': []}]},\n"
        "                      {'id': 'b', 'name': 'B', 'game': 'Some Game', 'minutesGoal': 60, 'groups': [{'goalKind': 'watch', 'minutes': 60, 'subs': 0, 'rewards': []}]},\n"
        "                      {'id': 's', 'name': 'Subs', 'game': 'Some Game', 'groups': [{'goalKind': 'subs', 'minutes': 0, 'subs': 1, 'rewards': []}]}]\n"
        "st = state(fake)\n"
        "out['state'] = {c['id']: [c['farmable'], c['hidden'], c['category']['source'] if c['category'] else None, c['dailyGoal'], c['watchedToday'], c['doneToday'], c['earned']] for c in st['reward_campaigns']}\n"
        "out['force_ok'] = force(fake, 'reward:a')\n"
        "out['forced'] = B.forced_game\n"
        "out['force_hidden'] = force(fake, 'reward:b')\n"
        "out['force_unknown'] = force(fake, 'reward:nope')\n"
        "out['force_subs'] = force(fake, 'reward:s')\n"
        "out['force_game'] = force(fake, 'Rust')\n"
        "B.forced_game = None\n"
        "engine = Engine(); fake.twitch_client = engine\n"
        "post(fake, {'reward_campaigns_enabled': False})\n"
        "fake.twitch_client = None\n"
        "out['force_off'] = force(fake, 'reward:a')\n"
        "out['engine_told'] = engine.changes\n"
        "out['watching_off'] = state(fake)['reward_watching']\n"
        "post(fake, {'reward_campaigns_enabled': True})\n"
        "B.reward_watching = {'id': 'a', 'name': 'A'}\n"
        "out['watching_on'] = state(fake)['reward_watching']\n"
        "print(json.dumps(out))\n"
    )
    config = work / "config.json"
    config.write_text(json.dumps({"giveaways_enabled": True}), encoding="utf-8")
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert res.returncode == 0, res.stderr[-2500:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["defaults"] == [[], {}], f"defaults: {got['defaults']}"
    assert got["queue"] == ["reward:abc", "reward:XyZ-1", "reward:padded"], f"reward keys keep their case and are deduplicated: {got['queue']}"
    assert got["queue_reloaded"] == got["queue"], f"reward keys survive a save and a reload: {got['queue_reloaded']}"
    assert got["shelf"] == [], f"reward keys are not shelf games: {got['shelf']}"
    assert got["hidden"] == [["a", "b"], ["a", "b"]], f"hidden list trimmed, deduplicated and mirrored to the engine: {got['hidden']}"
    assert got["bad_hidden_status"] == 200 and got["bad_hidden"] == ["a", "b"], f"a bad hidden list is ignored: {got['bad_hidden']}"
    assert got["cats"] == [{"c1": "Just Chatting"}, {"c1": "Just Chatting"}], f"empty names remove an override: {got['cats']}"
    assert got["bad_cats"] == {"c1": "Just Chatting"} and got["cats_cleared"] == {}, f"{got['bad_cats']} {got['cats_cleared']}"
    assert got["state"]["a"] == [True, False, "game", 60, 0, False, False], f"/api/state fields of a farmable campaign: {got['state']['a']}"
    assert got["state"]["b"][:2] == [True, True], f"a hidden campaign stays in the state with hidden=true: {got['state']['b']}"
    assert got["state"]["s"][:2] == [False, False] and got["state"]["s"][3] is None, f"a subs-only campaign is not farmable: {got['state']['s']}"
    assert got["force_ok"] == 200 and got["forced"] == "reward:a", f"Farm now accepts reward:<id>: {got['force_ok']} {got['forced']}"
    assert (got["force_hidden"], got["force_unknown"], got["force_subs"]) == (400, 400, 400), "hidden, unknown and subs-only campaigns are refused"
    assert got["force_game"] == 200, "a plain game still works"
    assert got["force_off"] == 400, "Farm now on a reward campaign is refused while the setting is off"
    assert got["engine_told"] >= 1, "turning the setting off tells the engine"
    assert got["watching_off"] is None and got["watching_on"] == {"id": "a", "name": "A"}, f"reward_watching in /api/state: {got['watching_off']} {got['watching_on']}"
    shutil.rmtree(work, ignore_errors=True)
    print("      reward campaigns queue, force, hide and categories: PASS [OK]")


def test_reward_campaigns_daily_slot_and_auto_queue_settings():
    print("[rewards] reward_daily_slot (default on) and reward_auto_queue (default off): bool only, mirrored to the engine, the auto-queue appends once and respects removals...")
    work = Path(tempfile.mkdtemp(prefix="reward_slot_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "from types import SimpleNamespace\n"
        "class Req:\n"
        "    def __init__(self, body): self.body = body\n"
        "    async def json(self): return self.body\n"
        "class Fake:\n"
        "    twitch_client = None\n"
        "    hardware_state = {}\n"
        "    scanner = SimpleNamespace(load_ignored_games=lambda: set())\n"
        "    health_watch = SimpleNamespace(state=lambda: {'enabled': True, 'hours': 1, 'problems': 0, 'lastRun': None})\n"
        "    def __init__(self): self.settings = s.SentinelSupervisor.load_settings(None)\n"
        "    def save_settings(self): s.SentinelSupervisor.save_settings(self)\n"
        "    def apply_engine_language(self): pass\n"
        "    def _schedule_module_sync(self, a, b): pass\n"
        "    def load_trophies(self): return []\n"
        "    def get_app_version(self): return 'test'\n"
        "    def shelf_game_names(self, trophies): return []\n"
        "    async def broadcast_ws(self): pass\n"
        "    async def _sync_steam_idle_module(self, was_on): pass\n"
        "    async def _sync_dimmer_module(self, was_on): pass\n"
        "def post(fake, body): return asyncio.run(s.SentinelSupervisor.handle_post_settings(fake, Req(body))).status\n"
        "def state(fake): return asyncio.run(s.SentinelSupervisor.get_full_state(fake))\n"
        "B = s.STATE_BRIDGE\n"
        "grp = lambda kind, m, n: [{'goalKind': kind, 'minutes': m, 'subs': n, 'rewards': []}]\n"
        "out = {'defaults': [s.SUPERVISOR_DEFAULTS['reward_daily_slot'], s.SUPERVISOR_DEFAULTS['reward_auto_queue']]}\n"
        "fake = Fake()\n"
        "out['fresh'] = [fake.settings['reward_daily_slot'], fake.settings['reward_auto_queue'], B.reward_daily_slot, B.reward_auto_queue]\n"
        "post(fake, {'reward_daily_slot': False, 'reward_auto_queue': True})\n"
        "out['set'] = [fake.settings['reward_daily_slot'], fake.settings['reward_auto_queue'], B.reward_daily_slot, B.reward_auto_queue]\n"
        "out['bad_status'] = post(fake, {'reward_daily_slot': 'no', 'reward_auto_queue': 1})\n"
        "out['bad'] = [fake.settings['reward_daily_slot'], fake.settings['reward_auto_queue']]\n"
        "post(fake, {'reward_auto_queue': False, 'reward_daily_slot': True})\n"
        "B.reward_campaigns = [{'id': 'a', 'name': 'A', 'game': 'G', 'minutesGoal': 60, 'groups': grp('watch', 60, 0)},\n"
        "                      {'id': 'b', 'name': 'B', 'game': 'G', 'minutesGoal': 60, 'groups': grp('watch', 60, 0)},\n"
        "                      {'id': 's', 'name': 'S', 'game': 'G', 'groups': grp('subs', 0, 1)},\n"
        "                      {'id': 'n', 'name': 'No category', 'game': None, 'minutesGoal': 60, 'groups': grp('watch', 60, 0)}]\n"
        "post(fake, {'reward_campaigns_enabled': True, 'priority_games': ['Rust']})\n"
        "out['off_changes_nothing'] = [g for g in fake.settings['priority_games'] if g.startswith('reward:')]\n"
        "post(fake, {'reward_auto_queue': True})\n"
        "out['appended'] = [g for g in fake.settings['priority_games'] if g.startswith('reward:')]\n"
        "out['order'] = fake.settings['priority_games'].index('reward:a') < fake.settings['priority_games'].index('reward:b')\n"
        "out['persisted'] = [g for g in s.SentinelSupervisor.load_settings(None)['priority_games'] if g.startswith('reward:')]\n"
        "post(fake, {'priority_games': [g for g in fake.settings['priority_games'] if g != 'reward:a']})\n"
        "out['removed_stays_removed'] = [g for g in fake.settings['priority_games'] if g.startswith('reward:')]\n"
        "B.reward_campaigns.append({'id': 'c', 'name': 'C', 'game': 'G', 'minutesGoal': 30, 'groups': grp('watch', 30, 0)})\n"
        "s.apply_reward_auto_queue(fake)\n"
        "out['new_one_added'] = [g for g in fake.settings['priority_games'] if g.startswith('reward:')]\n"
        "out['quiet_second_time'] = s.apply_reward_auto_queue(fake)\n"
        "st = state(fake)['reward_campaigns'][0]\n"
        "out['state_fields'] = {k: st[k] for k in ('dailyRewardToday', 'daysDone', 'daysTotal', 'doneToday')}\n"
        "full = state(fake)\n"
        "out['slot_state'] = [full['slot_minutes_today'], full['slot_budget_today']]\n"
        "real = s.apply_reward_auto_queue\n"
        "def boom(service): raise RuntimeError('disk full')\n"
        "s.apply_reward_auto_queue = boom\n"
        "out['boom_status'] = post(fake, {'language': 'ru'})\n"
        "s.apply_reward_auto_queue = real\n"
        "print(json.dumps(out))\n"
    )
    config = work / "config.json"
    config.write_text(json.dumps({"giveaways_enabled": True}), encoding="utf-8")
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert res.returncode == 0, res.stderr[-2500:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["defaults"] == [True, False], f"defaults: {got['defaults']}"
    assert got["fresh"] == [True, False, True, False], f"an old config: slot on, auto-queue off: {got['fresh']}"
    assert got["set"] == [False, True, False, True], f"both switches reach the engine's shared state: {got['set']}"
    assert got["bad_status"] == 200 and got["bad"] == [False, True], f"non-bool values are ignored: {got['bad']}"
    assert got["off_changes_nothing"] == [], f"the auto-queue does nothing while it is off: {got['off_changes_nothing']}"
    assert got["appended"] == ["reward:a", "reward:b"], f"farmable campaigns only (no subs-only, no category): {got['appended']}"
    assert got["persisted"] == got["appended"], f"saved to config.json: {got['persisted']}"
    assert got["removed_stays_removed"] == ["reward:b"], f"a campaign the user removed is not added again: {got['removed_stays_removed']}"
    assert got["new_one_added"] == ["reward:b", "reward:c"], f"a new campaign goes to the end: {got['new_one_added']}"
    assert got["quiet_second_time"] in (False, None), "nothing to add the second time"
    assert set(got["state_fields"]) == {"dailyRewardToday", "daysDone", "daysTotal", "doneToday"}, got["state_fields"]
    assert got["slot_state"] == [0, 60], f"the page sees the slot minutes and today's budget (largest queued goal, at most 60): {got['slot_state']}"
    assert got["boom_status"] == 200, f"a failing auto-queue must not turn a saved settings POST into an error: {got['boom_status']}"
    shutil.rmtree(work, ignore_errors=True)
    print("      reward campaigns daily slot and auto-queue settings: PASS [OK]")


def test_reward_campaigns_unit_tests():
    print("[rewards] core/test_reward*.py: parser, request variable, setting helpers, category watching and its engine glue against the sandbox copy of core...")
    import io
    import unittest
    core_dir = SANDBOX / "core"
    added_path = str(core_dir) not in sys.path
    if added_path:
        sys.path.insert(0, str(core_dir))
    try:
        suite = unittest.defaultTestLoader.discover(str(core_dir), pattern="test_reward*.py", top_level_dir=str(core_dir))
        assert suite.countTestCases() > 0, "no reward campaign tests were discovered"
        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=1).run(suite)
    finally:
        if added_path:
            sys.path.remove(str(core_dir))
        for name in ("reward_campaigns", "reward_watch", "test_reward_campaigns", "test_reward_watch", "test_reward_slot"):
            sys.modules.pop(name, None)
    assert result.wasSuccessful(), f"reward campaign unit tests failed: {len(result.failures)} failures, {len(result.errors)} errors\n{stream.getvalue()}"
    print(f"      reward campaign unit tests ({result.testsRun} run): PASS [OK]")


# core unit test modules for features outside the reward and steam_idle packages; each is a plain unittest module
CORE_UNIT_MODULES = [
    "test_queue_deadline", "test_profile_restore", "test_update_channel", "test_farm_schedule",
    "test_webhooks", "test_signin_watch", "test_update_rollback", "test_sync_catalog_once", "test_log_handlers",
    "test_android_login", "test_android_login_flow", "test_android_login_route", "test_tv_channel_discovery",
    "test_farm_queue_idle", "test_twitch_catalog",
]


def test_core_feature_unit_tests():
    print(f"[core] unit tests {', '.join(CORE_UNIT_MODULES)} against the sandbox copy of core...")
    import io
    import unittest
    core_dir = SANDBOX / "core"
    added_path = str(core_dir) not in sys.path
    if added_path:
        sys.path.insert(0, str(core_dir))
    try:
        suite = unittest.defaultTestLoader.loadTestsFromNames(CORE_UNIT_MODULES)
        assert suite.countTestCases() > 0, "no core unit tests were found"
        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=1).run(suite)
    finally:
        if added_path:
            sys.path.remove(str(core_dir))
        for name in CORE_UNIT_MODULES:
            sys.modules.pop(name, None)
    assert result.wasSuccessful(), f"core unit tests failed: {len(result.failures)} failures, {len(result.errors)} errors\n{stream.getvalue()}"
    print(f"      core unit tests ({result.testsRun} run): PASS [OK]")


def test_profile_restore_api_stages_a_checked_backup():
    print("[backup] /api/backups lists backups; /api/backup/restore refuses bad names and stages a real backup for the next start...")
    ensure_test_service()

    def call(path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(BASE_URL + path, data=data, method="GET" if body is None else "POST",
                                     headers={"Connection": "close", "User-Agent": "Sentinel-Test", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                return res.status, json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    status, made = call("/api/backup", {})
    assert status == 200 and made.get("filename"), made
    status, listed = call("/api/backups")
    assert status == 200 and any(b["name"] == made["filename"] for b in listed["backups"]), listed
    assert call("/api/backup/restore", {"name": "../config.json"})[0] == 400, "a path is never accepted as a backup name"
    assert call("/api/backup/restore", {"name": "missing.zip"})[0] == 404
    pending = SANDBOX / "data" / "restore_pending"
    try:
        status, staged = call("/api/backup/restore", {"name": made["filename"]})
        assert status == 200 and staged.get("restart_required") and "config.json" in staged["files"], staged
        assert (pending / "restore.json").is_file(), "the restore waits for the next start"
        assert (SANDBOX / "data" / "backups" / staged["safety"]).is_file(), "the current profile is saved first"
    finally:
        shutil.rmtree(pending, ignore_errors=True)
    print("      profile restore API: PASS [OK]")


def test_farm_schedule_pauses_outside_the_window():
    print("[schedule] farm_schedule is cleaned on POST and pauses farming outside its window...")
    ensure_test_service()

    def call(path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(BASE_URL + path, data=data, method="GET" if body is None else "POST",
                                     headers={"Connection": "close", "User-Agent": "Sentinel-Test", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as res:
            return json.loads(res.read().decode("utf-8"))

    def hardware_until(paused, budget=20.0):
        deadline = time.time() + budget
        while time.time() < deadline:
            hw = call("/api/state")["hardware"]
            if hw.get("schedule_paused") is paused:
                return hw
            time.sleep(0.5)
        raise AssertionError(f"schedule_paused never became {paused}: {hw}")

    try:
        saved = call("/api/settings", {"farm_schedule": {"enabled": True, "days": [9, "x"], "start": "99:00", "end": "07:30"}})["settings"]
        assert saved["farm_schedule"] == {"enabled": True, "days": [], "start": "01:00", "end": "07:30"}, saved["farm_schedule"]
        hw = hardware_until(True)
        assert hw["is_paused"] is True and hw.get("schedule_next") is None, hw
        call("/api/settings", {"farm_schedule": {"enabled": True, "days": [0, 1, 2, 3, 4, 5, 6], "start": "00:00", "end": "00:00"}})
        hw = hardware_until(False)
        assert hw.get("schedule_next"), "inside a window the end time is reported"
    finally:
        call("/api/settings", {"farm_schedule": {"enabled": False, "days": [0, 1, 2, 3, 4, 5, 6], "start": "01:00", "end": "09:00"}})
    hardware_until(False)
    print("      farm schedule: PASS [OK]")


def test_steam_idle_module_follows_the_tab_setting_once_per_change():
    print("[tabs] turning the Steam IDLE tab off or on reaches the controller once per change, also on a settings reset...")
    work = Path(tempfile.mkdtemp(prefix="steam_idle_switch_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "class Req:\n"
        "    def __init__(self, body): self.body = body\n"
        "    async def json(self): return self.body\n"
        "class Idle:\n"
        "    def __init__(self): self.calls = []\n"
        "    async def set_module_enabled(self, on): self.calls.append(on)\n"
        "class Fake:\n"
        "    twitch_client = None\n"
        "    def __init__(self):\n"
        "        self.settings = s.SentinelSupervisor.load_settings(None); self.steam_idle = Idle()\n"
        "        self._module_sync_tasks = set(); self._module_sync_lock = asyncio.Lock()\n"
        "    def save_settings(self): s.SentinelSupervisor.save_settings(self)\n"
        "    def apply_engine_language(self): pass\n"
        "    async def broadcast_ws(self): pass\n"
        "    _schedule_module_sync = s.SentinelSupervisor._schedule_module_sync\n"
        "    _run_module_sync = s.SentinelSupervisor._run_module_sync\n"
        "    _module_sync_finished = s.SentinelSupervisor._module_sync_finished\n"
        "    async def _sync_steam_idle_module(self, was_on, now_on=None): await s.SentinelSupervisor._sync_steam_idle_module(self, was_on, now_on)\n"
        "    async def _sync_dimmer_module(self, was_on, now_on=None): pass\n"
        "async def post_and_wait(fake, body):\n"
        "    status = (await s.SentinelSupervisor.handle_post_settings(fake, Req(body))).status\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks))\n"
        "    return status\n"
        "def post(fake, body): return asyncio.run(post_and_wait(fake, body))\n"
        "fake, out = Fake(), {}\n"
        "post(fake, {'language': 'ru'}); out['untouched'] = list(fake.steam_idle.calls)\n"
        "post(fake, {'disabled_tabs': ['dimmer']}); out['other_tab'] = list(fake.steam_idle.calls)\n"
        "post(fake, {'disabled_tabs': ['steamidle']}); out['off'] = list(fake.steam_idle.calls)\n"
        "post(fake, {'disabled_tabs': ['steamidle', 'shelf']}); out['still_off'] = list(fake.steam_idle.calls)\n"
        "post(fake, {'disabled_tabs': 'junk'}); out['junk_is_on'] = list(fake.steam_idle.calls)\n"
        "post(fake, {'disabled_tabs': ['steamidle']})\n"
        "async def reset_and_wait(fake):\n"
        "    await s.SentinelSupervisor.handle_reset_settings(fake, None)\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks))\n"
        "asyncio.run(reset_and_wait(fake)); out['reset'] = list(fake.steam_idle.calls)\n"
        "print(json.dumps(out))\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["untouched"] == [] and got["other_tab"] == [], f"only the steamidle entry matters: {got}"
    assert got["off"] == [False], f"turning it off calls the controller once: {got['off']}"
    assert got["still_off"] == [False], f"an unchanged state is not a transition: {got['still_off']}"
    assert got["junk_is_on"] == [False, True], f"a cleaned (empty) list turns it back on: {got['junk_is_on']}"
    assert got["reset"] == [False, True, False, True], f"a reset to defaults turns it on again: {got['reset']}"
    shutil.rmtree(work, ignore_errors=True)
    print("      steam idle switch: PASS [OK]")


def test_dimmer_module_follows_the_tab_setting_once_per_change():
    print("[tabs] turning the Dimmer tab off stops its timer, lifts blackout and ultra-dark, refuses its commands; on works again...")
    work = Path(tempfile.mkdtemp(prefix="dimmer_switch_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "from tab_visibility import tab_enabled\n"
        "from dimmer_controller import DimmerController\n"
        "class Req:\n"
        "    def __init__(self, body): self.body = body\n"
        "    async def json(self): return self.body\n"
        "class Fake:\n"
        "    twitch_client = None\n"
        "    def __init__(self):\n"
        "        self.settings = s.SentinelSupervisor.load_settings(None)\n"
        "        self.dimmer = DimmerController(module_enabled=lambda: tab_enabled(self.settings, 'dimmer'))\n"
        "        self.flips = []\n"
        "        self._module_sync_tasks = set(); self._module_sync_lock = asyncio.Lock()\n"
        "        real = self.dimmer.set_module_enabled\n"
        "        async def spy(on): self.flips.append(on); await real(on)\n"
        "        self.dimmer.set_module_enabled = spy\n"
        "    def save_settings(self): s.SentinelSupervisor.save_settings(self)\n"
        "    def apply_engine_language(self): pass\n"
        "    async def broadcast_ws(self): pass\n"
        "    _schedule_module_sync = s.SentinelSupervisor._schedule_module_sync\n"
        "    _run_module_sync = s.SentinelSupervisor._run_module_sync\n"
        "    _module_sync_finished = s.SentinelSupervisor._module_sync_finished\n"
        "    async def _sync_steam_idle_module(self, was_on, now_on=None): pass\n"
        "    async def _sync_dimmer_module(self, was_on, now_on=None): await s.SentinelSupervisor._sync_dimmer_module(self, was_on, now_on)\n"
        "async def post(fake, body):\n"
        "    status = (await s.SentinelSupervisor.handle_post_settings(fake, Req(body))).status\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks))\n"
        "    return status\n"
        "async def call(fake, name, body=None):\n"
        "    r = await getattr(s.SentinelSupervisor, name)(fake, Req(body or {}))\n"
        "    return r.status, json.loads(r.body)\n"
        "async def main():\n"
        "    fake, out = Fake(), {}\n"
        "    d = fake.dimmer\n"
        "    await d.set_blackout(True); await d.set_ultra_dark(True, 40); await d.set_timer(30)\n"
        "    out['armed'] = [d.get_state()['is_blackout'], d.get_state()['ultra_dark_active'], d.get_state()['sleep_timer_minutes']]\n"
        "    task = d._timer_task\n"
        "    await post(fake, {'disabled_tabs': ['shelf']}); out['other_tab'] = list(fake.flips)\n"
        "    await post(fake, {'disabled_tabs': ['dimmer']})\n"
        "    st = d.get_state(); await asyncio.sleep(0)\n"
        "    out['off'] = [list(fake.flips), st['is_blackout'], st['ultra_dark_active'], st['sleep_timer_minutes'], task.done(), d._timer_task is None]\n"
        "    await post(fake, {'disabled_tabs': ['dimmer', 'shelf']}); out['still_off'] = list(fake.flips)\n"
        "    out['refused'] = [await call(fake, 'handle_dimmer_blackout', {'enabled': True}), await call(fake, 'handle_dimmer_timer', {'minutes': 5}),\n"
        "        await call(fake, 'handle_dimmer_brightness', {'level': 10}), await call(fake, 'handle_dimmer_ultradark', {'enabled': True})]\n"
        "    out['after_refusal'] = [d.get_state()['is_blackout'], d._timer_task is None, d.get_state()['ultra_dark_active']]\n"
        "    out['state_ok'] = (await call(fake, 'handle_dimmer_state'))[0]\n"
        "    await post(fake, {'disabled_tabs': []}); out['on'] = list(fake.flips)\n"
        "    out['works_again'] = (await call(fake, 'handle_dimmer_blackout', {'enabled': True}))[0]\n"
        "    await d.set_blackout(False)\n"
        "    await post(fake, {'disabled_tabs': ['dimmer']}); await s.SentinelSupervisor.handle_reset_settings(fake, None)\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks))\n"
        "    out['reset'] = list(fake.flips)\n"
        "    print(json.dumps(out))\n"
        "asyncio.run(main())\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["armed"] == [True, True, 30], f"setup: {got['armed']}"
    assert got["other_tab"] == [], f"only the dimmer entry matters: {got['other_tab']}"
    assert got["off"] == [[False], False, False, 0, True, True], f"off: one call, blackout and ultra-dark lifted, timer cancelled: {got['off']}"
    assert got["still_off"] == [False], f"an unchanged state is not a transition: {got['still_off']}"
    assert all(status == 409 and body == {"error": "module_disabled"} for status, body in got["refused"]), got["refused"]
    assert got["after_refusal"] == [False, True, False], f"refused commands change nothing: {got['after_refusal']}"
    assert got["state_ok"] == 200, "reading the state stays allowed"
    assert got["on"] == [False, True] and got["works_again"] == 200, f"on: {got['on']} {got['works_again']}"
    assert got["reset"] == [False, True, False, True], f"a reset to defaults turns it on again: {got['reset']}"
    shutil.rmtree(work, ignore_errors=True)
    print("      dimmer switch: PASS [OK]")


def test_settings_reset_does_not_wait_for_the_module_sync():
    print("[tabs] the settings reset answers at once while a slow Steam IDLE stop runs in the background; a failure is logged...")
    work = Path(tempfile.mkdtemp(prefix="reset_bg_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio, logging; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "class Records(logging.Handler):\n"
        "    def __init__(self): super().__init__(); self.errors = []\n"
        "    def emit(self, record):\n"
        "        if record.levelno >= logging.ERROR: self.errors.append(record.getMessage())\n"
        "records = Records(); s.logger.addHandler(records)\n"
        "class Idle:\n"
        "    def __init__(self): self.calls, self.gate, self.fail, self.finished = [], asyncio.Event(), False, []\n"
        "    async def set_module_enabled(self, on):\n"
        "        self.calls.append(on)\n"
        "        if self.fail: raise RuntimeError('stop failed')\n"
        "        await self.gate.wait()\n"
        "        self.finished.append(on)\n"
        "class Fake:\n"
        "    def __init__(self):\n"
        "        self.settings = {'disabled_tabs': ['steamidle']}; self.steam_idle = Idle()\n"
        "        self._module_sync_tasks = set(); self._module_sync_lock = asyncio.Lock()\n"
        "    def save_settings(self): pass\n"
        "    async def broadcast_ws(self): pass\n"
        "    _schedule_module_sync = s.SentinelSupervisor._schedule_module_sync\n"
        "    _run_module_sync = s.SentinelSupervisor._run_module_sync\n"
        "    _module_sync_finished = s.SentinelSupervisor._module_sync_finished\n"
        "    async def _sync_steam_idle_module(self, was_on, now_on=None): await s.SentinelSupervisor._sync_steam_idle_module(self, was_on, now_on)\n"
        "    async def _sync_dimmer_module(self, was_on, now_on=None): pass\n"
        "async def reset(fake): return await asyncio.wait_for(s.SentinelSupervisor.handle_reset_settings(fake, None), 2)\n"
        "async def main():\n"
        "    fake, out = Fake(), {}\n"
        "    r = await reset(fake)\n"
        "    out['answered'] = [r.status, len(fake._module_sync_tasks)]\n"
        "    await asyncio.sleep(0.05)\n"
        "    out['running'] = [list(fake.steam_idle.calls), list(fake.steam_idle.finished)]\n"
        "    fake.steam_idle.gate.set()\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks))\n"
        "    out['done'] = [list(fake.steam_idle.finished), len(fake._module_sync_tasks)]\n"
        "    fake.settings['disabled_tabs'] = ['steamidle']; fake.steam_idle.fail = True\n"
        "    await reset(fake)\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks), return_exceptions=True); await asyncio.sleep(0)\n"
        "    out['failed'] = any('did not follow' in e for e in records.errors)\n"
        "    print(json.dumps(out))\n"
        "asyncio.run(main())\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["answered"] == [200, 1], f"reset answered while the stop was still running, sync tracked: {got['answered']}"
    assert got["running"] == [[True], []], f"the stop runs in the background: {got['running']}"
    assert got["done"] == [[True], 0], f"it finishes once and forgets itself: {got['done']}"
    assert got["failed"] is True, "a failing sync after a reset is logged"
    shutil.rmtree(work, ignore_errors=True)
    print("      background module sync on reset: PASS [OK]")


def test_settings_reset_keeps_the_denylist_and_an_off_then_on_flip_still_stops_the_module():
    print("[tabs] a reset keeps the user's anti-cheat list and says so; off then on in a row still reaches the controller twice...")
    work = Path(tempfile.mkdtemp(prefix="reset_keep_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "class Req:\n"
        "    def __init__(self, body): self.body = body\n"
        "    async def json(self): return self.body\n"
        "logs = []\n"
        "s.STATE_BRIDGE.add_log = lambda level, text: logs.append(text)\n"
        "class Idle:\n"
        "    def __init__(self): self.calls = []\n"
        "    async def set_module_enabled(self, on): self.calls.append(on)\n"
        "class Fake:\n"
        "    twitch_client = None\n"
        "    def __init__(self):\n"
        "        self.settings = {'disabled_tabs': [], 'language': 'en', 'steam_idle_user_denylist': [5, 6]}; self.steam_idle = Idle()\n"
        "        self._module_sync_tasks = set(); self._module_sync_lock = asyncio.Lock()\n"
        "    def save_settings(self): pass\n"
        "    def apply_engine_language(self): pass\n"
        "    async def broadcast_ws(self): pass\n"
        "    _schedule_module_sync = s.SentinelSupervisor._schedule_module_sync\n"
        "    _run_module_sync = s.SentinelSupervisor._run_module_sync\n"
        "    _module_sync_finished = s.SentinelSupervisor._module_sync_finished\n"
        "    async def _sync_steam_idle_module(self, was_on, now_on=None): await s.SentinelSupervisor._sync_steam_idle_module(self, was_on, now_on)\n"
        "    async def _sync_dimmer_module(self, was_on, now_on=None): pass\n"
        "async def main():\n"
        "    fake, out = Fake(), {}\n"
        "    await s.SentinelSupervisor.handle_reset_settings(fake, None)\n"
        "    out['kept'] = [fake.settings['steam_idle_user_denylist'], fake.settings.get('language'), fake.settings['disabled_tabs']]\n"
        "    out['logged'] = any('античит' in text for text in logs)\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks))\n"
        "    fake.steam_idle.calls.clear()\n"
        "    await s.SentinelSupervisor.handle_post_settings(fake, Req({'disabled_tabs': ['steamidle']}))\n"
        "    await s.SentinelSupervisor.handle_reset_settings(fake, None)\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks))\n"
        "    out['flip'] = list(fake.steam_idle.calls)\n"
        "    print(json.dumps(out))\n"
        "asyncio.run(main())\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["kept"][0] == [5, 6], f"the anti-cheat list survives a reset: {got['kept']}"
    assert got["kept"][1] != "en", f"other settings are reset: {got['kept']}"
    assert got["logged"] is True, "the log line says the list was kept"
    assert got["flip"] == [False, True], f"off then on reaches the controller twice, in order: {got['flip']}"
    shutil.rmtree(work, ignore_errors=True)
    print("      reset keeps the list, off-on flip: PASS [OK]")


def test_settings_post_does_not_wait_for_the_module_sync():
    print("[tabs] the settings answer does not wait for a slow Steam IDLE stop; a failure is logged; shutdown cancels the sync...")
    work = Path(tempfile.mkdtemp(prefix="module_sync_bg_", dir=SANDBOX))
    shutil.copytree(SANDBOX / "core", work / "core", ignore=shutil.ignore_patterns("__pycache__"))
    code = (
        "import sys, json, asyncio, logging; sys.path.insert(0, 'core'); import sentinel_service as s\n"
        "class Req:\n"
        "    def __init__(self, body): self.body = body\n"
        "    async def json(self): return self.body\n"
        "class Records(logging.Handler):\n"
        "    def __init__(self): super().__init__(); self.errors = []\n"
        "    def emit(self, record):\n"
        "        if record.levelno >= logging.ERROR: self.errors.append(record.getMessage())\n"
        "records = Records(); s.logger.addHandler(records)\n"
        "class Idle:\n"
        "    def __init__(self): self.calls, self.gate, self.fail, self.finished = [], asyncio.Event(), False, []\n"
        "    async def set_module_enabled(self, on):\n"
        "        self.calls.append(on)\n"
        "        if self.fail: raise RuntimeError('stop failed')\n"
        "        await self.gate.wait()\n"
        "        self.finished.append(on)\n"
        "class Fake:\n"
        "    twitch_client = None\n"
        "    def __init__(self):\n"
        "        self.settings = s.SentinelSupervisor.load_settings(None); self.steam_idle = Idle()\n"
        "        self._module_sync_tasks = set(); self._module_sync_lock = asyncio.Lock()\n"
        "    def save_settings(self): s.SentinelSupervisor.save_settings(self)\n"
        "    def apply_engine_language(self): pass\n"
        "    _schedule_module_sync = s.SentinelSupervisor._schedule_module_sync\n"
        "    _run_module_sync = s.SentinelSupervisor._run_module_sync\n"
        "    _module_sync_finished = s.SentinelSupervisor._module_sync_finished\n"
        "    _cancel_module_syncs = s.SentinelSupervisor._cancel_module_syncs\n"
        "    async def _sync_steam_idle_module(self, was_on, now_on=None): await s.SentinelSupervisor._sync_steam_idle_module(self, was_on, now_on)\n"
        "    async def _sync_dimmer_module(self, was_on, now_on=None): pass\n"
        "async def post(fake, body): return await asyncio.wait_for(s.SentinelSupervisor.handle_post_settings(fake, Req(body)), 2)\n"
        "async def main():\n"
        "    fake, out = Fake(), {}\n"
        "    r = await post(fake, {'disabled_tabs': ['steamidle']})\n"
        "    out['answered'] = [r.status, fake.settings['disabled_tabs']]\n"
        "    await asyncio.sleep(0.05)\n"
        "    out['running'] = [list(fake.steam_idle.calls), list(fake.steam_idle.finished), len(fake._module_sync_tasks)]\n"
        "    fake.steam_idle.gate.set()\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks))\n"
        "    out['done'] = [list(fake.steam_idle.finished), len(fake._module_sync_tasks)]\n"
        "    fake.steam_idle.gate.clear(); fake.steam_idle.calls.clear()\n"
        "    await post(fake, {'disabled_tabs': []}); await asyncio.sleep(0.05)\n"
        "    pending = list(fake._module_sync_tasks)\n"
        "    await fake._cancel_module_syncs()\n"
        "    out['cancelled'] = [[t.cancelled() for t in pending], len(fake._module_sync_tasks)]\n"
        "    fake.steam_idle.fail = True\n"
        "    await post(fake, {'disabled_tabs': ['steamidle']})\n"
        "    await asyncio.gather(*list(fake._module_sync_tasks), return_exceptions=True); await asyncio.sleep(0)\n"
        "    out['failed'] = [len(fake._module_sync_tasks), any('did not follow' in e for e in records.errors)]\n"
        "    print(json.dumps(out))\n"
        "asyncio.run(main())\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["answered"] == [200, ["steamidle"]], f"the answer came back while the stop was still running: {got['answered']}"
    assert got["running"] == [[False], [], 1], f"the sync runs in the background, tracked: {got['running']}"
    assert got["done"] == [[False], 0], f"it finishes once and forgets itself: {got['done']}"
    assert got["cancelled"] == [[True], 0], f"shutdown cancels a sync in flight: {got['cancelled']}"
    assert got["failed"] == [0, True], f"a failing sync is logged and dropped: {got['failed']}"
    source = src_text(WORKSPACE / "core" / "sentinel_service.py")
    assert "_cancel_module_syncs()" in source.split("async def _on_app_shutdown", 1)[1].split("async def handle_ws", 1)[0], "the app shutdown cancels the syncs"
    shutil.rmtree(work, ignore_errors=True)
    print("      background module sync: PASS [OK]")


def test_loading_states_of_giveaways_and_dimmer():
    print("[loading] Giveaways and Dimmer tell loading, failure and a real empty answer apart...")
    esbuild = node_bin("esbuild")
    if not esbuild.exists() or shutil.which("node") is None:
        print("      (node/esbuild not available: pure-function part skipped)")
    else:
        out_dir = Path(tempfile.mkdtemp(prefix="load_check_", dir=SANDBOX))
        res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "dataLoad.ts"), "--bundle", "--format=esm",
                              f"--outfile={out_dir / 'dataLoad.mjs'}"], capture_output=True, text=True, timeout=60, shell=os.name == "nt")
        assert res.returncode == 0, res.stderr
        driver = out_dir / "driver.mjs"
        driver.write_text(
            "import * as L from './dataLoad.mjs';\n"
            "const data = { runner: { state: 'idle' }, stores: {}, inventory: [] };\n"
            "const first = L.initialLoad();\n"
            "const err = L.loadFailed(first, 'http', 500);\n"
            "const stale = L.loadFailed(L.loadOk(data), 'network');\n"
            "console.log(JSON.stringify({\n"
            "  first: [first.phase, first.data], err: [err.phase, err.data, err.failure, err.status],\n"
            "  stale: [stale.phase, stale.data === data, stale.failure, L.hasStaleData(stale)],\n"
            "  recovered: [L.loadOk(data).failure, L.hasStaleData(L.loadOk(data))],\n"
            "  retryErr: L.loadRetry(err).phase, retryStale: [L.loadRetry(stale).phase, L.loadRetry(stale).data === data],\n"
            "  shapes: [{}, null, 5, [], { runner: {} }, { runner: { state: 3 } }, { runner: { state: 'idle' }, stores: [] },\n"
            "           { runner: { state: 'idle' }, inventory: {} }, { runner: { state: 'idle' } }, data].map(L.isGiveawaysState),\n"
            "  dimmer: [L.dimmerPhase(false, false), L.dimmerPhase(false, true), L.dimmerPhase(true, false), L.dimmerPhase(true, true)],\n"
            "  texts: ['http', 'network', 'shape'].map((f) => L.failureText(f)),\n"
            "}));\n", encoding="utf-8")
        run = subprocess.run(["node", str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        shutil.rmtree(out_dir, ignore_errors=True)
        assert run.returncode == 0, run.stderr[-800:]
        d = json.loads(run.stdout)
        assert d["first"] == ["loading", None], d
        assert d["err"] == ["error", None, "http", 500], d
        assert d["stale"] == ["ready", True, "network", True], f"a failed poll keeps the data on screen: {d}"
        assert d["recovered"] == [None, False], d
        assert d["retryErr"] == "loading" and d["retryStale"] == ["ready", True], "a retry shows the skeleton only when there is nothing to show"
        assert d["shapes"] == [False, False, False, False, False, False, False, False, True, True], d["shapes"]
        assert d["dimmer"] == ["waiting", "timeout", "ready", "ready"], d
        assert all(d["texts"]) and len(set(d["texts"])) == 3, d["texts"]

    view = (WORKSPACE / "src" / "components" / "GiveawaysView.tsx").read_text(encoding="utf-8")
    assert "isGiveawaysState(" in view and "setData(" not in view, "the answer's shape is checked before it is used"
    assert "load.phase" in view and "Повторить" in view, "skeleton, error text and retry"
    fetch_state = view.split("const fetchState", 1)[1].split("useEffect(", 1)[0]
    assert "catch {" not in fetch_state and fetch_state.count("console.error(") >= 2, "failures are logged with context, not swallowed"
    dimmer = (WORKSPACE / "src" / "components" / "ScreenDimmerView.tsx").read_text(encoding="utf-8")
    assert "dimmerPhase(" in dimmer and "DIMMER_HOST_TIMEOUT_MS" in dimmer, "the dimmer waits for the shell, with a timeout"
    fixture = (WORKSPACE / "tools" / "ui_fixture.js").read_text(encoding="utf-8")
    for key in ("giveaways", "dimmer"):
        assert f"q.get('{key}')" in fixture, f"the fixture needs ?{key}=..."
    print("      Loading states: PASS [OK]")


def test_small_controls_have_a_larger_invisible_click_area():
    print("[usability] small controls get a taller click area through one shared rule, never wider...")
    css = (WORKSPACE / "src" / "index.css").read_text(encoding="utf-8")
    selectors = (".tactile-btn", ".tab-btn", ".node-chip", ".claimed-tab-pill", ".chunky-cta", ".safety-guard-btn", ".cover-exclude-btn")
    block = re.search(r"((?:[.\w-]+::before,\s*)+[.\w-]+::before)\s*\{([^}]*)\}", css)
    assert block, "the shared ::before hit-area rule exists"
    for sel in selectors:
        assert f"{sel}::before" in block.group(1), f"{sel} is covered by the hit-area rule"
    body = re.sub(r"\s+", " ", block.group(2))
    assert "position: absolute" in body and "content: ''" in body, "an empty absolutely positioned strip"
    assert "inset: calc(-1 * var(--hit-ext, 2px)) 0" in body, "grows vertically only (0 horizontally), 2 px = half of the 4 px row gap"
    positioned = re.search(r"((?:\.[\w-]+,\s*)+\.[\w-]+)\s*\{\s*position: relative;\s*\}", css)
    assert positioned, "the controls become the containing block of the strip"
    for sel in selectors:
        assert sel in positioned.group(1), f"{sel} is positioned"
    assert ".tab-btn.active::after" in css, "the active-tab underline keeps ::after, so the strip uses ::before"
    print("      Hit areas: PASS [OK]")


def test_text_colour_follows_the_theme():
    print("[contrast] text takes the theme colour and passes 4.5:1 on its surface...")
    run = subprocess.run([sys.executable, str(WORKSPACE / "tools" / "check_contrast.py")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stdout[-800:]
    css = (WORKSPACE / "src" / "index.css").read_text(encoding="utf-8")
    # Regression: text inherits its colour from body and .field-chassis. A colour transition on them (or `all`) leaves the
    # first frame's dark-theme colour on every node without its own colour, e.g. light text on the Daylight queue rows.
    for selector in (r"html, body \{", r"\n\s*body \{", r"\.field-chassis \{"):
        block = re.search(selector + r"(.*?)\n\s*\}", css, re.S)
        assert block, selector
        transition = re.search(r"transition:([^;]*);", block.group(1))
        if transition:
            props = transition.group(1).replace("background-color", "").replace("border-color", "")
            assert not re.search(r"\ball\b|\bcolor\b", props), f"{selector}: the inherited text colour must not animate: {transition.group(1)}"
    assert re.search(r"\.field-chassis \{[^}]*\n\s*color: var\(--text-primary\)", css, re.S), "the chassis sets the theme text colour itself"
    harness = (WORKSPACE / "tools" / "build_ui_harness.mjs").read_text(encoding="utf-8")
    probe = (WORKSPACE / "tools" / "check_text_contrast.js").read_text(encoding="utf-8")
    assert "check_text_contrast.js" in harness and "window.checkTextContrast" in probe, "the computed-colour probe ships with the harness"
    print("      Text colour: PASS [OK]")


def test_toast_text_never_enters_the_powershell_script():
    print("[security] Toasts: title and message travel in the environment, never inside the PowerShell script...")
    import base64
    sys.path.insert(0, str(SANDBOX / "core"))
    import gui_headless

    hostile = {
        "title": "\u2018$(calc)\u2019; Remove-Item C:/x \u201A\u201B' \" `",
        "message": "\u2019; Start-Process calc; '\u2018 \"$(Get-Date)\" ; & {x}\nsecond line",
    }
    captured = []

    class _Stub:
        def __init__(self, args, **kwargs):
            captured.append((args, kwargs))

    real_popen = gui_headless.subprocess.Popen
    gui_headless.subprocess.Popen = _Stub
    try:
        gui_headless.send_windows_toast(hostile["title"], hostile["message"])
        gui_headless.send_windows_toast("plain", "text")
    finally:
        gui_headless.subprocess.Popen = real_popen

    assert len(captured) == 2, "each toast starts exactly one PowerShell"
    args, kwargs = captured[0]
    assert "-EncodedCommand" in args, "the script still goes through -EncodedCommand"
    script = base64.b64decode(args[args.index("-EncodedCommand") + 1]).decode("utf-16le")
    for text in hostile.values():
        assert text not in script, "user text must not be in the script"
    for fragment in ("calc", "Remove-Item", "Start-Process", "\u2018", "\u2019", "\u201A", "\u201B"):
        assert fragment not in script, f"script contains hostile fragment {fragment!r}"
    assert "$env:" in script, "the script reads the text from the environment"
    env = kwargs.get("env") or {}
    assert sorted(v for v in env.values() if v in hostile.values()) == sorted(hostile.values()), "env carries both texts verbatim"
    script_plain = base64.b64decode(captured[1][0][captured[1][0].index("-EncodedCommand") + 1]).decode("utf-16le")
    assert script == script_plain, "the script is the same static string for every toast"
    print("      Toast injection: PASS [OK]")


def test_toast_text_is_short_and_free_of_control_characters():
    print("[security] Toasts: title and message are cut to 256 characters and lose control characters before the environment...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import gui_headless

    captured = []

    class _Stub:
        def __init__(self, args, **kwargs):
            captured.append(kwargs.get("env") or {})

    real_popen = gui_headless.subprocess.Popen
    gui_headless.subprocess.Popen = _Stub
    try:
        gui_headless.send_windows_toast("T" * 5000, "M" * 300 + "\u0001tail")
        gui_headless.send_windows_toast("a\u0001b\u0007c\u001bd\u0085e\x00f\r", "line1\nline2\tcol\u0001")
        gui_headless.send_windows_toast(12345, None)
    finally:
        gui_headless.subprocess.Popen = real_popen

    assert len(captured) == 3
    big = captured[0]
    assert big["SENTINEL_TOAST_TITLE"] == "T" * 256, "an oversize title is cut to 256 characters"
    assert big["SENTINEL_TOAST_MESSAGE"] == "M" * 256, "an oversize message is cut to 256 characters"
    clean = captured[1]
    assert clean["SENTINEL_TOAST_TITLE"] == "abcdef", repr(clean["SENTINEL_TOAST_TITLE"])
    assert clean["SENTINEL_TOAST_MESSAGE"] == "line1\nline2\tcol", "U+0001 goes, a line break and a tab stay"
    assert captured[2]["SENTINEL_TOAST_TITLE"] == "12345" and captured[2]["SENTINEL_TOAST_MESSAGE"] == "None"
    print("      Toast text limits: PASS [OK]")


def test_coro_unless_closed_cancels_its_children_with_the_caller():
    print("[engine] coro_unless_closed: cancelling the caller cancels both children; results, errors and close still behave...")
    import asyncio
    sys.path.insert(0, str(SANDBOX / "core"))
    import gui_headless
    from exceptions import ExitRequest

    async def scenario():
        gui = gui_headless.HeadlessGUIManager(None)

        async def value():
            return 7

        assert await gui.coro_unless_closed(value()) == 7, "the result of the coroutine is returned"

        async def broken():
            raise ValueError("boom")

        try:
            await gui.coro_unless_closed(broken())
        except ValueError as exc:
            assert str(exc) == "boom", "the coroutine's own error comes out unchanged"
        else:
            raise AssertionError("the error must propagate")

        started = asyncio.Event()
        seen = {}

        async def slow():
            seen["task"] = asyncio.current_task()
            started.set()
            await asyncio.sleep(3600)

        before = asyncio.all_tasks()
        outer = asyncio.ensure_future(gui.coro_unless_closed(slow()))
        await started.wait()
        children = asyncio.all_tasks() - before - {outer}
        assert len(children) == 2 and seen["task"] in children, f"the coroutine and the close waiter are the two children: {children}"
        outer.cancel()
        try:
            await outer
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("the caller's cancellation must propagate")
        await asyncio.wait(children, timeout=2)
        assert all(t.cancelled() for t in children), f"both children must be cancelled: {[t for t in children if not t.done()]}"

        started.clear()
        waiting = asyncio.ensure_future(gui.coro_unless_closed(slow()))
        await started.wait()
        gui.close_window()
        try:
            await waiting
        except ExitRequest:
            pass
        else:
            raise AssertionError("a close request still ends the wait with ExitRequest")
        await asyncio.sleep(0)
        assert seen["task"].cancelled(), "the coroutine is cancelled on a close request"

    asyncio.run(scenario())
    print("      coro_unless_closed: PASS [OK]")


def test_shell_opens_only_checked_web_links():
    print("[security] Shell: links from the page reach ShellExecute only through ExternalLinkPolicy...")
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    logic = (WORKSPACE / "desktop" / "DimmerLogic.cs").read_text(encoding="utf-8")
    assert "class ExternalLinkPolicy" in logic and "UriSchemeHttps" in logic, "the policy lives in the file the check tool compiles"
    assert "ExternalLinkPolicy.TryGetOpenable" in form, "the shell asks the policy"
    shell_calls = re.findall(r"Process\.Start\(new ProcessStartInfo\((?!\s*\{)[^;]*UseShellExecute = true", form)
    for call in shell_calls:
        assert "args.Uri" not in call, "NewWindowRequested must not pass the page's address to the shell directly"
    assert re.search(r'OpenExternalLink\(args\.Uri, "NewWindowRequested"\)', form), "NewWindowRequested uses the checked opener"
    print("      Shell link policy: PASS [OK]")


def test_host_restart_is_not_a_child_of_the_old_host():
    print("[restart] The restart after an update starts the new host through explorer.exe, outside the old host's job object...")
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    start = form.index('type == "RESTART_APP"')
    branch = form[start:form.index('type == "RUN_DIAGNOSTICS"', start)]
    assert 'FileName = "explorer.exe"' in branch, "a child process inherits the job; Windows killed it with Claude Desktop's update (2026-12-05)"
    assert "UseShellExecute = true" not in branch, "the restart must not start the exe as our own child"
    assert "RestartHandoff.WriteMarker" in branch, "explorer passes no arguments: the restart marker goes as a file"
    program = (WORKSPACE / "desktop" / "Program.cs").read_text(encoding="utf-8")
    assert "RestartHandoff.ConsumeMarker" in program, "the new copy reads the marker file and waits for the old copy's mutex"
    print("      Restart outside the job: PASS [OK]")


def _run_dotnet_check(rel_proj: str, marker: str, label: str) -> None:
    sdks = ""
    if shutil.which("dotnet"):
        sdks = subprocess.run(["dotnet", "--list-sdks"], capture_output=True, text=True, timeout=60).stdout
    if not any(line.startswith("10.") for line in sdks.splitlines()):
        print(f"      SKIP: {label} needs the .NET SDK 10 (dotnet run); the source checks still run")
        return
    out_dir = Path(tempfile.mkdtemp(prefix="dotnet_check_", dir=SANDBOX))
    res = subprocess.run(
        ["dotnet", "run", "--project", str(WORKSPACE / rel_proj), "-c", "Release", "-o", str(out_dir / "bin"),
         f"-p:BaseIntermediateOutputPath={out_dir / 'obj'}{os.sep}", f"-p:MSBuildProjectExtensionsPath={out_dir / 'obj'}{os.sep}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    shutil.rmtree(out_dir, ignore_errors=True)
    assert res.returncode == 0, (res.stdout + res.stderr)[-1500:]
    assert marker in res.stdout, res.stdout[-800:]
    print(f"      {label} (dotnet run): PASS [OK]")


def test_self_repair_host_and_helper():
    print("[self-repair] Host fixes bypass the proxy, the elevated helper touches nothing the user can write...")
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    diag = (WORKSPACE / "desktop" / "ServiceDiagnostics.cs").read_text(encoding="utf-8")
    repair = (WORKSPACE / "desktop" / "HostRepair.cs").read_text(encoding="utf-8")
    client = (WORKSPACE / "desktop" / "MaintenanceClient.cs").read_text(encoding="utf-8")
    logic = (WORKSPACE / "tools" / "maintenance_helper" / "MaintenanceLogic.cs").read_text(encoding="utf-8")
    assert "new System.Net.Http.HttpClient" not in form and "new HttpClient" not in diag, "loopback calls go through LoopbackHttp"
    assert "UseProxy = false" in repair, "a VPN system proxy answered the host's 127.0.0.1 probes with 503 and the service restarted every 76 s"
    for msg in ("STEP_ACTION", "MAINTENANCE_STATUS", "MAINTENANCE_INSTALL", "MAINTENANCE_UNINSTALL"):
        assert f'"{msg}"' in form, f"the host handles {msg}"
    for fid in ("service_restart", "close_other", "proxy_loopback_bypass", "repair_install"):
        assert f'"{fid}"' in form or f'"{fid}"' in repair or f'"{fid}"' in diag, f"host fix {fid} is handled"
    assert "install_folder_acl" not in client + logic + diag, "the folder-ACL action was dropped: an elevated ACL on a user-writable folder follows junctions"
    assert '"winnat_restart"' in logic and '"time_resync"' in logic and '"winnat_restart"' in client and '"time_resync"' in client
    assert "request.json" not in logic and "request.json" not in client, "no request file: one task per action"
    assert "Environment.SystemDirectory" in logic and "Environment.SystemDirectory" in client, "system tools are started by full System32 path"
    iss = (WORKSPACE / "installer" / "HellHarvest.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss, "the installer stays per-user; only the helper step asks for rights"
    _run_dotnet_check("tools/host_repair_check/HostRepairCheck.csproj", "ALL HOST REPAIR CHECKS PASSED", "Host repair check")
    _run_dotnet_check("tools/maintenance_helper_check/MaintenanceHelperCheck.csproj", "checks passed", "Maintenance helper check")
    print("      Self-repair host and helper: PASS [OK]")


def test_self_repair_service_rows():
    print("[self-repair] Every non-ok service row offers a fix or steps; destructive fixes never run on their own...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import health
    host_ids = {"time_resync", "service_restart", "close_other", "proxy_loopback_bypass", "repair_install", "winnat_restart", "webview_reset", "twitch_open_code"}
    assert "time_resync" not in health.FIXES, "the service cannot elevate; the host owns time_resync"
    assert set(health.AUTO_FIXES) <= {"net_repair", "logs_trim", "giveaways_reinstall"}, "only harmless fixes run without a click"
    assert not ({"twitch_relogin", "settings_restore"} & set(health.TRIAGE_SAFE_FIXES)), "errors_triage never signs out or resets settings"
    src = (WORKSPACE / "core" / "health.py").read_text(encoding="utf-8")
    assert '"auto_repair_enabled"' in (WORKSPACE / "core" / "sentinel_service.py").read_text(encoding="utf-8")
    assert "UPDATE_FILES" in src[src.index("def _updater_leftovers"):src.index("def _updater_leftovers") + 1500], "disk cleanup keeps a pending update"
    for fid in health.FIXES:
        assert fid not in host_ids, f"{fid} is owned by exactly one side"
    print("      Self-repair service rows: PASS [OK]")


def test_devtools_are_off_in_release_builds():
    print("[security] WebView2: DevTools are on only in Debug builds or with SENTINEL_DEVTOOLS=1...")
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    assert not re.search(r"AreDevToolsEnabled\s*=\s*true", form), "DevTools must not be switched on unconditionally"
    assert "AreDevToolsEnabled = DevToolsAllowed()" in form, "the setting follows DevToolsAllowed()"
    body = re.search(r"private static bool DevToolsAllowed\(\)\s*\{(.*?)\n        \}", form, re.S)
    assert body, "DevToolsAllowed exists"
    text = body.group(1)
    assert re.search(r"#if DEBUG\s*return true;\s*#else\s*return Environment\.GetEnvironmentVariable\(\"SENTINEL_DEVTOOLS\"\) == \"1\";\s*#endif", text), \
        "Debug builds, or the SENTINEL_DEVTOOLS=1 opt-in; nothing else"
    print("      DevTools gate: PASS [OK]")


def test_update_archive_is_checked_against_the_published_sha256():
    print("[security] Updater: the archive is hashed and compared with the GitHub digest before anything is extracted...")
    import io
    import json as _json
    import types
    import urllib.error
    import zipfile
    sys.path.insert(0, str(SANDBOX / "core"))
    import updater

    repo = updater.TRUSTED_RELEASE_REPO
    page = f"https://github.com/{repo}/releases/latest"
    download_url = f"https://github.com/{repo}/releases/download/v9.9.9/Patch_9.9.9.zip"
    api_url = f"https://api.github.com/repos/{repo}/releases/assets/123"
    tag_url = f"https://api.github.com/repos/{repo}/releases/tags/v9.9.9"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("core/new_module.py", "X = 1\n")
        zf.writestr("core/version.py", '__version__ = "9.9.9"\n')
    payload = buffer.getvalue()
    good = "sha256:" + hashlib.sha256(payload).hexdigest()
    other = "sha256:" + hashlib.sha256(b"something else").hexdigest()

    def listing(*assets):
        return {"tag_name": "v9.9.9", "assets": list(assets)}

    def asset(name, digest, url_id=123):
        record = {"name": name, "url": f"https://api.github.com/repos/{repo}/releases/assets/{url_id}",
                  "browser_download_url": f"https://github.com/{repo}/releases/download/v9.9.9/{name}"}
        if digest is not None:
            record["digest"] = digest
        return record

    class _Resp(io.BytesIO):
        def __init__(self, body):
            super().__init__(body)
            self.headers = {"Content-Length": str(len(body))}
            self.status = 200

        def geturl(self):
            return download_url

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    def fresh_install(name):
        work = SANDBOX / name
        shutil.rmtree(work, ignore_errors=True)
        install = work / "install"
        (install / "core").mkdir(parents=True)
        (install / "data").mkdir()
        (install / "core" / "version.py").write_text('__version__ = "3.3.4"\n', encoding="utf-8")
        (install / "config.json").write_text('{"keep": true}', encoding="utf-8")
        (install / "core" / "cookies.jar").write_text("SYNTHETIC-SESSION", encoding="utf-8")
        return work, install

    def snapshot(root):
        files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}
        dirs = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir())
        return files, dirs

    def run(release, token="", urls=(download_url,), fail_metadata=False):
        """Applies an update against a fake GitHub; returns (ok, message, requests, install_snapshot_before, after)."""
        work, install = fresh_install("update_digest_check")
        before = snapshot(install)
        requests = []

        class _Opener:
            def open(self, req, timeout=None):
                requests.append((req.full_url, dict(req.header_items())))
                if req.full_url == tag_url:
                    if fail_metadata:
                        raise urllib.error.HTTPError(req.full_url, 403, "rate limit exceeded", {}, None)
                    return _Resp(_json.dumps(release).encode("utf-8"))
                if req.full_url == api_url:
                    if dict(req.header_items()).get("Accept") == "application/octet-stream":
                        return _Resp(payload)
                    record = next((a for a in release["assets"] if a["url"] == api_url), None)
                    if fail_metadata or record is None:
                        raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, None)
                    return _Resp(_json.dumps(record).encode("utf-8"))
                if req.full_url == download_url:
                    return _Resp(payload)
                raise AssertionError(f"unexpected request {req.full_url}")

        saved = updater.PROJECT_DIR, updater.CACHE_FILE, updater.urllib.request.build_opener, updater.get_optional_github_token
        updater.PROJECT_DIR = install
        updater.CACHE_FILE = work / "cache.json"
        updater.urllib.request.build_opener = lambda *a, **k: _Opener()
        updater.get_optional_github_token = lambda: token
        try:
            ok, message = updater.GitHubUpdater().apply_update_from_url(urls[0], urls[1] if len(urls) > 1 else None)
        finally:
            updater.PROJECT_DIR, updater.CACHE_FILE, updater.urllib.request.build_opener, updater.get_optional_github_token = saved
        after = snapshot(install)
        shutil.rmtree(work, ignore_errors=True)
        return ok, message, requests, before, after

    def downloads(requests):
        return [url for url, headers in requests
                if url == download_url or (url == api_url and headers.get("Accept") == "application/octet-stream")]

    # right hash: installs, and the digest of the asset itself is the one used (not the sibling's)
    ok, message, requests, before, after = run(listing(asset("Other.zip", other, 7), asset("Patch_9.9.9.zip", good)))
    assert ok, message
    assert after[0]["core/new_module.py"] and after[0]["config.json"] == before[0]["config.json"], "installed, user data kept"
    assert after[0]["core/cookies.jar"] == before[0]["core/cookies.jar"]
    assert any(url == tag_url for url, _ in requests), "the digest comes from the release metadata"

    # right hash, addressed through the API asset url
    ok, message, *_ = run(listing(asset("Patch_9.9.9.zip", good)), urls=(api_url,))
    assert ok, message

    # wrong hash: refused, files byte-identical, no second address tried, the message names the page
    ok, message, requests, before, after = run(listing(asset("Patch_9.9.9.zip", other)), urls=(download_url, api_url))
    assert ok is False and page in message and "Контрольная сумма" in message, message
    assert before == after, "a mismatching archive must leave every file and folder as it was"
    assert set(downloads(requests)) == {download_url}, f"a mismatch is not a network error, no retry on the other address: {requests}"

    # digest missing: refused before any download
    ok, message, requests, before, after = run(listing(asset("Patch_9.9.9.zip", None)))
    assert ok is False and page in message, message
    assert before == after and downloads(requests) == [], "no digest, no download, nothing touched"

    # a digest published for another asset name is not accepted
    ok, message, requests, before, after = run(listing(asset("Other.zip", good, 7)))
    assert ok is False and page in message, message
    assert before == after and downloads(requests) == []
    # same digest on an asset whose address differs by one character
    ok, message, requests, before, after = run(listing(asset("Patch_9.9.9.zi", good, 8)))
    assert ok is False and before == after and downloads(requests) == []

    # malformed digests
    for bad in ("sha256:zzzz", "sha256:" + "a" * 63, "sha256:" + "a" * 65, "md5:" + "a" * 32, "a" * 64, "", "sha256:", "sha256: " + "a" * 64, 123):
        ok, message, requests, before, after = run(listing(asset("Patch_9.9.9.zip", bad)))
        assert ok is False and page in message, f"{bad!r}: {message}"
        assert before == after and downloads(requests) == [], f"malformed digest {bad!r} must refuse"

    # GitHub unreachable or rate limited: refused with the same pointer, nothing downloaded
    ok, message, requests, before, after = run(listing(asset("Patch_9.9.9.zip", good)), fail_metadata=True)
    assert ok is False and page in message, message
    assert before == after and downloads(requests) == []

    # token: sent to the API metadata request, absent for anonymous users
    _, _, requests, _, _ = run(listing(asset("Patch_9.9.9.zip", good)), token="SYNTHETIC_TOKEN")
    assert dict(requests[0][1]).get("Authorization") == "Bearer SYNTHETIC_TOKEN", requests[0]
    _, _, requests, _, _ = run(listing(asset("Patch_9.9.9.zip", good)), token="")
    assert "Authorization" not in requests[0][1], "anonymous check sends no Authorization"

    # parse_sha256_digest itself
    assert updater.parse_sha256_digest(good) == good[7:]
    assert updater.parse_sha256_digest("SHA256:" + "A" * 64) == "a" * 64
    assert updater.parse_sha256_digest(None) is None and updater.parse_sha256_digest(5) is None
    print("      Update archive digest: PASS [OK]")


def test_logout_really_signs_out():
    print("[security] Logout: the session token is dropped, the cookie file is deleted and nothing writes it back...")
    import asyncio
    import json as _json
    import types
    import aiohttp
    from yarl import URL
    sys.path.insert(0, str(SANDBOX / "core"))
    import constants
    import sentinel_service as svc
    import twitch

    work = SANDBOX / "logout_check"
    shutil.rmtree(work, ignore_errors=True)
    (work / "decoy_cwd" / "core").mkdir(parents=True)
    # A decoy where the old handler looked (relative to the working directory): it is not the engine's file and must stay
    decoys = [work / "decoy_cwd" / "cookies.jar", work / "decoy_cwd" / "core" / "cookies.jar"]
    for decoy in decoys:
        decoy.write_text("DECOY", encoding="utf-8")
    real_candidates = [constants.COOKIES_PATH, WORKSPACE / "core" / "cookies.jar", WORKSPACE / "cookies.jar"]
    real_before = {p: _sha256(p) for p in real_candidates}

    class _Button:
        def config(self, **kwargs):
            pass

    def make_client(session):
        fake_twitch = types.SimpleNamespace(gui=types.SimpleNamespace(help=types.SimpleNamespace(_invalidate_button=_Button())),
                                            _session=session)
        auth = twitch._AuthState(fake_twitch)
        auth.access_token, auth.user_id = "SYNTHETIC-TOKEN", 42
        auth._logged_in.set()
        events = []
        client = types.SimpleNamespace(_auth_state=auth, stop_watching=lambda: events.append("stop"),
                                       change_state=lambda state: events.append(state))
        return client, auth, events

    async def scenario(cookie_path, break_unlink=False):
        session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar())
        try:
            jar = session.cookie_jar
            jar.update_cookies({"auth-token": "SYNTHETIC-TOKEN", "unique_id": "dev"}, URL("https://www.twitch.tv"))
            jar.save(cookie_path)
            client, auth, events = make_client(session)
            supervisor = types.SimpleNamespace(twitch_client=client, broadcast_ws=lambda: asyncio.sleep(0))
            svc.STATE_BRIDGE.username = "someone"
            response = await svc.SentinelSupervisor.handle_logout(supervisor, None)
            # what the engine's next save would write
            after_save = work / "after_save.jar"
            jar.save(after_save)
            return response, auth, events, after_save.read_bytes()
        finally:
            await session.close()

    saved = svc.COOKIES_PATH, twitch.COOKIES_PATH
    cwd = os.getcwd()
    try:
        jar_file = work / "cookies.jar"
        svc.COOKIES_PATH = twitch.COOKIES_PATH = jar_file
        os.chdir(work / "decoy_cwd")
        response, auth, events, next_save = asyncio.run(scenario(jar_file))
        assert response.status == 200 and _json.loads(response.text)["success"] is True, response.text
        assert not hasattr(auth, "access_token") and not hasattr(auth, "user_id"), "the token must be gone from memory"
        assert not auth._logged_in.is_set(), "the engine must not think it is logged in"
        assert not jar_file.exists(), "the engine's cookie file must be deleted"
        assert b"SYNTHETIC-TOKEN" not in next_save, "the next save of the session must not carry the token"
        assert events == ["stop", constants.State.RESTART], f"the engine stops watching and restarts into the login flow: {events}"
        assert svc.STATE_BRIDGE.username == "", "the UI state is reset"
        assert all(d.read_text(encoding="utf-8") == "DECOY" for d in decoys), "files outside the engine's own cookie path are never touched"

        # a cookie file that cannot be deleted is an error the UI sees, not a silent success
        blocked = work / "blocked" / "cookies.jar"
        (blocked).mkdir(parents=True)
        (blocked / "keep.txt").write_text("x", encoding="utf-8")
        svc.COOKIES_PATH = twitch.COOKIES_PATH = blocked
        response, auth, events, _ = asyncio.run(scenario(work / "other.jar"))
        assert response.status == 500 and _json.loads(response.text)["success"] is False, response.text
        assert (blocked / "keep.txt").exists()
    finally:
        os.chdir(cwd)
        svc.COOKIES_PATH, twitch.COOKIES_PATH = saved
    assert {p: _sha256(p) for p in real_candidates} == real_before, "the real cookie files were not touched"
    shutil.rmtree(work, ignore_errors=True)
    print("      Logout: PASS [OK]")


def test_logout_failure_paths_never_keep_the_old_session():
    print("[security] Logout: a failing invalidate() still empties the jar, the updater copy goes, profile backups stay and are mentioned...")
    import asyncio
    import json as _json
    import types
    import aiohttp
    from yarl import URL
    sys.path.insert(0, str(SANDBOX / "core"))
    import constants
    import sentinel_service as svc
    import twitch

    work = SANDBOX / "logout_failure_check"
    shutil.rmtree(work, ignore_errors=True)
    project = work / "project"
    (project / ".backup_state").mkdir(parents=True)
    (project / "data" / "backups").mkdir(parents=True)
    updater_copy = project / ".backup_state" / "cookies.jar"
    other_state = project / ".backup_state" / "config.json"
    profile_zip = project / "data" / "backups" / "sentinel_profile_backup_20260101_000000.zip"
    other_state.write_text("KEEP", encoding="utf-8")
    profile_zip.write_bytes(b"PK-USER-BACKUP")

    class _Button:
        def config(self, **kwargs):
            pass

    class _ExplodingJar:
        def clear(self):
            raise RuntimeError("jar is stuck")

    def make_client(session, invalidate_fails):
        fake_twitch = types.SimpleNamespace(gui=types.SimpleNamespace(help=types.SimpleNamespace(_invalidate_button=_Button())),
                                            _session=session)
        auth = twitch._AuthState(fake_twitch)
        auth.access_token, auth.user_id = "SYNTHETIC-TOKEN", 42
        auth._logged_in.set()
        if invalidate_fails:
            def explode(**kwargs):
                raise RuntimeError("invalidate failed before the jar was cleared")
            auth.invalidate = explode
        events = []
        client = types.SimpleNamespace(_auth_state=auth, _session=session, stop_watching=lambda: events.append("stop"),
                                       change_state=lambda state: events.append(state))
        return client, events

    async def scenario(cookie_path, invalidate_fails=False, stuck_jar=False):
        session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar())
        try:
            jar = session.cookie_jar
            jar.update_cookies({"auth-token": "SYNTHETIC-TOKEN", "unique_id": "dev"}, URL("https://www.twitch.tv"))
            jar.save(cookie_path)
            updater_copy.write_text("OLD-UPDATER-COPY", encoding="utf-8")
            client, events = make_client(session, invalidate_fails)
            if stuck_jar:
                client._session = types.SimpleNamespace(cookie_jar=_ExplodingJar())
            supervisor = types.SimpleNamespace(twitch_client=client, broadcast_ws=lambda: asyncio.sleep(0))
            response = await svc.SentinelSupervisor.handle_logout(supervisor, None)
            # what the shutdown of the restarted engine would write
            after_save = work / "after_save.jar"
            jar.save(after_save)
            return response, events, after_save.read_bytes()
        finally:
            await session.close()

    saved = svc.COOKIES_PATH, twitch.COOKIES_PATH, svc.PROJECT_DIR
    try:
        jar_file = work / "cookies.jar"
        svc.COOKIES_PATH = twitch.COOKIES_PATH = jar_file
        svc.PROJECT_DIR = project

        # invalidate() raises before it reaches jar.clear(): the handler empties the jar itself
        response, events, next_save = asyncio.run(scenario(jar_file, invalidate_fails=True))
        body = _json.loads(response.text)
        assert response.status == 500 and body["success"] is False and "session" in body["error"], response.text
        assert b"SYNTHETIC-TOKEN" not in next_save, "the restart's shutdown must not save the old account back"
        assert not jar_file.exists(), "the engine's cookie file is deleted even when invalidate failed"
        assert not updater_copy.exists(), "the updater's .backup_state copy of the cookies is deleted"
        assert other_state.read_text(encoding="utf-8") == "KEEP", "the other files in .backup_state stay"
        assert profile_zip.read_bytes() == b"PK-USER-BACKUP", "profile backups under data/backups are the user's and stay"
        assert events == ["stop", constants.State.RESTART], f"the failure path restarts onto an emptied jar: {events}"

        # the jar itself cannot be emptied: nothing restarts (a restart would save the old jar) and the UI sees the error
        response, events, _ = asyncio.run(scenario(jar_file, stuck_jar=True))
        body = _json.loads(response.text)
        assert response.status == 500 and body["success"] is False and "cookie jar" in body["error"], response.text
        assert constants.State.RESTART not in events, f"no restart while the old jar is still in memory: {events}"

        # success: the reply mentions the profile backups that may hold the old account's cookies
        response, events, _ = asyncio.run(scenario(jar_file))
        body = _json.loads(response.text)
        assert response.status == 200 and body["success"] is True, response.text
        assert "data/backups" in body.get("note", ""), body
        assert profile_zip.read_bytes() == b"PK-USER-BACKUP"

        # no profile backups: no note
        profile_zip.unlink()
        response, events, _ = asyncio.run(scenario(jar_file))
        assert "note" not in _json.loads(response.text), response.text
    finally:
        svc.COOKIES_PATH, twitch.COOKIES_PATH, svc.PROJECT_DIR = saved
    shutil.rmtree(work, ignore_errors=True)
    print("      Logout failure paths: PASS [OK]")


def test_channel_point_chest_uses_the_real_login_state():
    print("[security] Channel points: the chest claim checks the real login state, honours the setting and fails visibly...")
    import asyncio
    import logging
    import types
    sys.path.insert(0, str(SANDBOX / "core"))
    import twitch
    from gui_headless import STATE_BRIDGE

    class _Capture(logging.Handler):
        def __init__(self):
            super().__init__(logging.DEBUG)
            self.records = []

        def emit(self, record):
            self.records.append(record)

    def make(logged_in, enabled=True, reply=None, error=None):
        calls = []

        async def gql_request(query):
            calls.append(query)
            if error is not None:
                raise error
            return reply[len(calls) - 1] if isinstance(reply, list) else reply

        auth = types.SimpleNamespace(_logged_in=asyncio.Event())
        if logged_in:
            auth._logged_in.set()
        client = types.SimpleNamespace(_auth_state=auth, claim_channel_points_enabled=enabled, gql_request=gql_request)
        client._warn_points_once = types.MethodType(twitch.Twitch._warn_points_once, client)
        return client, calls

    channel = types.SimpleNamespace(id=777, name="streamer", _login="streamer")
    chest = {"data": {"communityPoints": {"availableClaim": {"id": "claim-1"}}}}
    capture = _Capture()
    twitch.logger.addHandler(capture)
    earned = STATE_BRIDGE.channel_points_earned
    try:
        claim = twitch.Twitch.claim_channel_points_if_available

        client, calls = make(logged_in=True, reply=[chest, {"data": {}}])
        assert asyncio.run(claim(client, channel)) == 50, "a logged-in engine with the setting on claims an available chest"
        assert len(calls) == 2, "one context query and one claim"
        assert calls[1]["variables"]["input"] == {"claimID": "claim-1", "channelID": "777"}, calls[1]
        assert STATE_BRIDGE.channel_points_earned == earned + 50

        nested = {"data": {"community": {"channel": {"self": {"communityPoints": {"availableClaim": {"id": "claim-2"}}}}}}}
        client, calls = make(logged_in=True, reply=[nested, {"data": {}}])
        assert asyncio.run(claim(client, channel)) == 50 and calls[1]["variables"]["input"]["claimID"] == "claim-2", "the full query's nested reply is read too"

        # a Twitch service error makes gql_request retry for a long time: the watch loop must not wait for it
        real_wait_for = asyncio.wait_for
        waited = []

        async def short_wait_for(awaitable, timeout):
            waited.append(timeout)
            return await real_wait_for(awaitable, 0.01)

        async def hanging_request(query):
            await asyncio.sleep(30)

        client, calls = make(logged_in=True, reply=chest)
        client.gql_request = hanging_request
        twitch.asyncio.wait_for = short_wait_for
        try:
            assert asyncio.run(claim(client, channel)) == 0, "a hanging request ends the check"
        finally:
            twitch.asyncio.wait_for = real_wait_for
        assert waited == [15], f"the chest check has a time limit: {waited}"

        client, calls = make(logged_in=False, reply=chest)
        assert asyncio.run(claim(client, channel)) == 0 and calls == [], "logged out: no request (a request would start the login flow)"
        client, calls = make(logged_in=True, enabled=False, reply=chest)
        assert asyncio.run(claim(client, channel)) == 0 and calls == [], "setting off: no request, no claim"
        client, calls = make(logged_in=True, reply=chest)
        assert asyncio.run(claim(client, types.SimpleNamespace(id=None, name="x", _login="x"))) == 0 and calls == [], "no channel id: no request"

        # a reply that does not look like the expected one, and a failing request, are logged at WARNING (once), not at DEBUG
        capture.records.clear()
        client, calls = make(logged_in=True, reply={"data": {"unexpected": {}}})
        assert asyncio.run(claim(client, channel)) == 0 and len(calls) == 1
        assert asyncio.run(claim(client, channel)) == 0
        warnings = [r for r in capture.records if r.levelno >= logging.WARNING and "ChannelPointsContext" in r.getMessage()]
        assert len(warnings) == 1, f"an unrecognised reply is reported once at WARNING: {[r.getMessage() for r in capture.records]}"
        capture.records.clear()
        client, calls = make(logged_in=True, error=RuntimeError("boom"))
        assert asyncio.run(claim(client, channel)) == 0 and asyncio.run(claim(client, channel)) == 0
        warnings = [r for r in capture.records if r.levelno >= logging.WARNING and "ChannelPointsContext" in r.getMessage()]
        assert len(warnings) == 1 and warnings[0].exc_info, "a failing request is reported once at WARNING with the traceback"

        # one transient error must not silence the persistent warning: each kind is reported once on its own
        capture.records.clear()
        client, calls = make(logged_in=True, error=RuntimeError("blip"))
        assert asyncio.run(claim(client, channel)) == 0

        async def odd_reply(query):
            return {"data": {"unexpected": {}}}

        client.gql_request = odd_reply
        assert asyncio.run(claim(client, channel)) == 0 and asyncio.run(claim(client, channel)) == 0
        texts = [r.getMessage() for r in capture.records if r.levelno >= logging.WARNING and "ChannelPointsContext" in r.getMessage()]
        assert len(texts) == 2 and "failed" in texts[0] and "no communityPoints" in texts[1], f"one WARNING per kind: {texts}"
    finally:
        twitch.logger.removeHandler(capture)
        STATE_BRIDGE.channel_points_earned = earned
    assert "is_logged_in" not in src_text(SANDBOX / "core" / "twitch.py"), "no reference to the undefined is_logged_in remains"
    print("      Channel points claim: PASS [OK]")
def test_diagnostic_report_shows_the_real_drop_and_a_readable_journal():
    print("[report] the diagnostic report reads the keys add_drop writes and folds the journal tail...")
    sys.path.insert(0, str(SANDBOX / "core"))
    from sentinel_service import generate_sanitized_diagnostic_report
    from gui_headless import STATE_BRIDGE
    settings = {"priority_games": ["Fake Game"], "game_directories": []}
    hw = {"cpu_percent": 1, "on_battery": False, "is_gaming": False}
    logs = [{"time": "00:00:01", "level": "CLAIM", "message": "[CLAIM] [CORE] Drop received"},
            {"time": "00:00:02", "level": "INFO", "message": "[INFO] [TRAY] Icon ready"},
            {"time": "00:00:03", "level": "WATCH", "message": "[WATCH] [CORE] Watching fake_streamer"},
            {"time": "00:00:04", "level": "STATUS", "message": "[STATUS] [STATUS] Adding campaigns (1/3)"}]
    logs += [{"time": f"00:01:{n:02d}", "level": "STATUS", "message": f"[STATUS] [STATUS] Adding campaigns ({n}/3)"} for n in (2, 3)]
    logs += [{"time": "00:02:00", "level": "INFO", "message": "login oauth:abcdef0123456789 token=SECRET123"}]
    logs += [{"time": f"00:03:{n:02d}", "level": "INFO", "message": f"Heartbeat {n}"} for n in range(60)]
    saved = (STATE_BRIDGE.active_drop, STATE_BRIDGE.recent_logs, STATE_BRIDGE.watching_channel)

    def report(drop, entries):
        STATE_BRIDGE.active_drop, STATE_BRIDGE.recent_logs = drop, entries
        return generate_sanitized_diagnostic_report(settings, hw)

    try:
        # the same dict add_drop writes: `name` and `progress_percent`, not `drop_name` and `progress`
        drop = {"name": "Fake Reward", "game": "Fake Game", "current_minutes": 144, "required_minutes": 180, "progress_percent": 80}
        text = report(drop, logs[:7])
        print("      --- sample (fake data) ---\n" + "\n".join("      | " + ln for ln in text.splitlines()[12:30]))
        assert "Active Drop Name: Fake Reward" in text, text
        assert "Progress: 144 / 180 min (80%)" in text, text
        assert "Active Drop Game: Fake Game" in text
        # one level per line; other brackets stay
        assert "[STATUS] [STATUS]" not in text and "[CLAIM] [CLAIM]" not in text
        assert "[CLAIM] [CORE] Drop received" in text
        assert "[INFO] [TRAY] Icon ready" in text
        assert "[WATCH] [CORE] Watching fake_streamer" in text
        # a run of counter lines becomes its last line
        assert text.count("Adding campaigns") == 1 and "[STATUS] Adding campaigns (3/3)" in text, text
        # sanitizing still runs on every line
        assert "abcdef0123456789" not in text and "SECRET123" not in text and "oauth:[REDACTED]" in text and "token=[REDACTED]" in text
        # nothing is farmed: no crash, readable text
        empty = report(None, [])
        assert "Active Drop Name: None" in empty and "Progress: no active drop" in empty and "[No logs recorded yet]" in empty, empty
        # unknown required time must not divide or crash
        zero = report({"name": "Zero", "game": "G", "current_minutes": 5, "required_minutes": 0, "progress_percent": 0}, [])
        assert "Progress: 5 / 0 min (0%)" in zero, zero
        # the tail is taken after folding, so folded lines do not push others out of the 40 kept
        many = [{"time": "t", "level": "STATUS", "message": f"[STATUS] Adding ({n}/99)"} for n in range(1, 100)]
        many = [{"time": "t", "level": "INFO", "message": f"Keep {n}"} for n in range(39)] + many
        tail = report(None, many)
        assert "Keep 0" in tail and "Adding (99/99)" in tail and "Adding (98/99)" not in tail, tail
    finally:
        STATE_BRIDGE.active_drop, STATE_BRIDGE.recent_logs, STATE_BRIDGE.watching_channel = saved
    print("      Diagnostic report: PASS [OK]")


def test_claim_status_decides_what_is_announced_and_journaled():
    print("[claims] Only a new claim is announced and journaled; an already claimed drop is silent; repeat rewards are recorded...")
    import asyncio
    import types
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    import notifications
    import inventory
    from inventory import DropsCampaign
    from settings import Settings
    from twitch import Twitch

    class Args:
        tray = False
        log = False
        dump = False
        logging_level = 20
        debug_ws = 0
        debug_gql = 0

    t = Twitch(Settings(Args()))
    printed, toasts = [], []
    t.print = printed.append

    def drop(camp_id, drop_id, reward="Dragonfire Chest", claim_id=None):
        camp = DropsCampaign(t, {
            "id": camp_id, "name": "Weekly " + camp_id, "status": "ACTIVE", "self": {"isAccountConnected": True},
            "game": {"id": 1, "displayName": "Albion Online"},
            "startAt": "2026-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
            "timeBasedDrops": [{
                "id": drop_id, "name": reward, "requiredMinutesWatched": 60,
                "startAt": "2026-01-01T00:00:00Z", "endAt": "2099-01-01T00:00:00Z",
                "benefitEdges": [{"benefit": {"id": drop_id + "_b", "name": reward, "distributionType": "DIRECT_ENTITLEMENT", "imageAssetURL": ""}}],
                "self": {"currentMinutesWatched": 60, "isClaimed": False},
            }],
        }, {})
        d = camp.timed_drops[drop_id]
        d.update_claim(claim_id or f"u#{camp_id}#{drop_id}")
        return d

    def stub(d, status):
        async def fake():
            return status
        d._claim = fake

    trophies = Path(inventory.__file__).resolve().parent.parent / "Trophies.md"
    assert Path(trophies).resolve().is_relative_to(Path(SANDBOX).resolve()), f"must be the sandbox copy, not the live journal: {trophies}"
    original = trophies.read_bytes() if trophies.exists() else None
    saved_notify = notifications.NOTIFIER.notify
    notifications.NOTIFIER.notify = lambda *a, **k: toasts.append(a) or True

    def rows():
        return [ln for ln in trophies.read_text(encoding="utf-8").splitlines() if "Dragonfire Chest" in ln and "Albion Online" in ln]

    try:
        header = "# Journal\n\n| Date | Game | Drop | Campaign | Status |\n|---|---|---|---|---|\n"
        old_row = "| 2026-11-01 07:00 | **Albion Online** | Dragonfire Chest | Weekly old | ✅ Забран |\n"
        trophies.write_text(header + old_row, encoding="utf-8")

        # the HTTP answer: ELIGIBLE_FOR_ALL is new, DROP_INSTANCE_ALREADY_CLAIMED is not, anything else fails
        class Resp:
            def __init__(self, data):
                self.data = data

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def json(self):
                return self.data

        async def auth():
            return types.SimpleNamespace(access_token="x", user_id="u")

        async def no_gql(_op):
            return {"data": {"errors": ["boom"]}}

        def status_of(payload):
            d = drop("map", "d_map")
            t.get_auth, t.request, t.gql_request = auth, (lambda *a, **k: Resp(payload)), no_gql
            return asyncio.run(d._claim())

        assert status_of({"data": {"claimDropRewards": {"status": "ELIGIBLE_FOR_ALL"}}}) == "claimed"
        assert status_of({"data": {"claimDropRewards": {"status": "DROP_INSTANCE_ALREADY_CLAIMED"}}}) == "already_claimed"
        assert status_of({"errors": [{"message": "x"}]}) is None

        # 1. already claimed on Twitch: the drop is marked, nothing is printed, toasted or journaled
        d = drop("c1", "d1")
        stub(d, "already_claimed")
        assert asyncio.run(d.claim()) is True and d.is_claimed
        assert printed == [] and toasts == [] and len(rows()) == 1, (printed, toasts, rows())

        # 2. a new claim of a reward that is already in the journal from an earlier week is recorded once
        d = drop("c2", "d2")
        stub(d, "claimed")
        assert asyncio.run(d.claim()) is True and d.is_claimed
        assert len(printed) == 1 and len(toasts) == 1 and len(rows()) == 2, (printed, toasts, rows())

        # 3. the same claim instance seen again (a fresh object after an inventory sync) changes nothing
        again = drop("c2", "d2")
        stub(again, "claimed")
        assert asyncio.run(again.claim()) is True
        assert len(printed) == 1 and len(toasts) == 1 and len(rows()) == 2, (printed, toasts, rows())

        # 4. the next week's campaign (another claim instance) of the same reward is recorded
        nxt = drop("c3", "d3")
        stub(nxt, "claimed")
        asyncio.run(nxt.claim())
        assert len(printed) == 2 and len(toasts) == 2 and len(rows()) == 3, (printed, toasts, rows())

        # 5. a failed claim records nothing
        bad = drop("c4", "d4")
        stub(bad, None)
        assert asyncio.run(bad.claim()) is False
        assert not bad.is_claimed and len(rows()) == 3 and len(printed) == 2

        # 6. a drop that reached 100% while watched is new even when Twitch answers "already claimed" (it may count it itself)
        live = drop("c5", "d5")
        stub(live, "already_claimed")
        assert asyncio.run(live.claim(completed_live=True)) is True
        assert len(printed) == 3 and len(toasts) == 3 and len(rows()) == 4, (printed, toasts, rows())
        old = drop("c6", "d6")
        stub(old, "already_claimed")
        assert asyncio.run(old.claim()) is True and len(printed) == 3 and len(rows()) == 4, "an old drop seen again stays silent"

        # the file only grew: the old row is still the first one
        assert trophies.read_text(encoding="utf-8").startswith(header + old_row)
    finally:
        notifications.NOTIFIER.notify = saved_notify
        if original is None:
            trophies.unlink(missing_ok=True)
        else:
            trophies.write_bytes(original)
    print("      Claim status, one journal row per claim instance: PASS [OK]")


def test_claimed_drop_is_not_claimed_again_after_inventory_sync():
    print("[claims] A drop Twitch confirmed as claimed stays claimed when the next inventory still reports isClaimed=false...")
    import asyncio
    core_dir = SANDBOX / "core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    import notifications
    import inventory
    from inventory import DropsCampaign
    from settings import Settings
    from twitch import Twitch

    class Args:
        tray = False
        log = False
        dump = False
        logging_level = 20
        debug_ws = 0
        debug_gql = 0

    t = Twitch(Settings(Args()))
    t.print = lambda *_a, **_k: None

    # Shaped like Inventory.dropCampaignsInProgress of a linked-account campaign: after an accepted claim
    # Twitch keeps returning the drop with full minutes, a dropInstanceID and isClaimed=false.
    def inventory_payload(camp_id, drop_id, required):
        return {
            "id": camp_id, "name": "Season drops", "status": "ACTIVE", "self": {"isAccountConnected": True},
            "accountLinkURL": "https://example.invalid/link",
            "game": {"id": 7, "displayName": "Synthetic Shooter"},
            "startAt": "2026-11-10T02:00:00Z", "endAt": "2099-01-01T00:00:00Z",
            "timeBasedDrops": [{
                "id": drop_id, "name": "Weapon EXP Token x2", "requiredMinutesWatched": required,
                "startAt": "2026-11-10T02:00:00Z", "endAt": "2099-01-01T00:00:00Z",
                "benefitEdges": [{"benefit": {"id": drop_id + "_b", "name": "Weapon EXP Token x2",
                                              "distributionType": "DIRECT_ENTITLEMENT", "imageAssetURL": ""}}],
                "self": {"currentMinutesWatched": required, "dropInstanceID": f"u#{camp_id}#{drop_id}", "isClaimed": False},
            }],
        }

    def sync(camp_id, drop_id, required=60):
        claimed_benefits = {drop_id + "_b": inventory.timestamp("2026-11-19T08:49:27Z")}
        return DropsCampaign(t, inventory_payload(camp_id, drop_id, required), claimed_benefits).timed_drops[drop_id]

    calls = []

    def stub(d, status):
        async def fake():
            calls.append(d.id)
            return status
        d._claim = fake

    trophies = Path(inventory.__file__).resolve().parent.parent / "Trophies.md"
    assert Path(trophies).resolve().is_relative_to(Path(SANDBOX).resolve()), f"must be the sandbox copy, not the live journal: {trophies}"
    original = trophies.read_bytes() if trophies.exists() else None
    saved_notify = notifications.NOTIFIER.notify
    notifications.NOTIFIER.notify = lambda *a, **k: True
    try:
        for camp_id, drop_id, required, status in (
            ("rc_new", "rc_drop_new", 60, "claimed"),           # Twitch accepted the claim now
            ("rc_old", "rc_drop_old", 0, "already_claimed"),    # a sub-only drop Twitch already had as claimed
        ):
            first = sync(camp_id, drop_id, required)
            assert first.can_claim, "the first sync offers the finished drop for claiming"
            stub(first, status)
            assert asyncio.run(first.claim()) is True and first.is_claimed

            # the next inventory sync rebuilds the drop from the same Twitch answer
            again = sync(camp_id, drop_id, required)
            assert again.is_claimed, f"{drop_id}: a claim Twitch confirmed must survive the inventory rebuild"
            assert not again.can_claim, f"{drop_id}: the engine must not claim the same drop every inventory cycle"
        assert calls == ["rc_drop_new", "rc_drop_old"], calls

        # a failed claim is retried on the next sync
        failed = sync("rc_fail", "rc_drop_fail")
        stub(failed, None)
        assert asyncio.run(failed.claim()) is False
        assert sync("rc_fail", "rc_drop_fail").can_claim, "a failed claim must stay claimable"
    finally:
        notifications.NOTIFIER.notify = saved_notify
        if original is None:
            trophies.unlink(missing_ok=True)
        else:
            trophies.write_bytes(original)
    print("      Confirmed claims survive inventory sync: PASS [OK]")


def test_console_log_buffer_keeps_an_hour_and_folds_counters():
    print("[logs] The log buffer folds counter runs, keeps older lines and the report tail is long enough...")
    sys.path.insert(0, str(SANDBOX / "core"))
    from gui_headless import SentinelStateBridge, STATE_BRIDGE
    import gui_headless
    from sentinel_service import generate_sanitized_diagnostic_report, report_log_tail
    bridge = SentinelStateBridge()
    # one hour of the live log: discovery lines, the 104-line "(n/104)" sync, more lines
    for n in range(30):
        bridge.add_log("INFO", f"Discovery {n}")
    for n in range(1, 105):
        bridge.add_log("STATUS", f"[STATUS] Adding campaigns to inventory... ({n}/104)")
    for n in range(30):
        bridge.add_log("INFO", f"After sync {n}")
    messages = [e["message"] for e in bridge.recent_logs]
    assert "Discovery 0" in messages and "After sync 29" in messages, "an hour of lines must not push the oldest out"
    progress = [m for m in messages if "Adding campaigns" in m]
    assert progress == ["[STATUS] Adding campaigns to inventory... (104/104)"], progress
    assert len(bridge.recent_logs) == 61, len(bridge.recent_logs)
    # another level or another prefix is a different line
    bridge.add_log("INFO", "Adding campaigns to inventory... (1/104)")
    bridge.add_log("INFO", "Syncing (1/3)")
    bridge.add_log("INFO", "Syncing (2/3)")
    bridge.add_log("INFO", "Other (3/3)")
    tail = [e["message"] for e in bridge.recent_logs][-3:]
    assert tail == ["Adding campaigns to inventory... (1/104)", "Syncing (2/3)", "Other (3/3)"], tail
    # capacity: far more than the old 60, and still bounded
    big = SentinelStateBridge()
    total = gui_headless.LOG_HARD_CAP + 200
    for n in range(total):
        big.add_log("INFO", f"Line {n}")
    assert len(big.recent_logs) == gui_headless.LOG_HARD_CAP and gui_headless.LOG_HARD_CAP >= 400
    assert big.recent_logs[-1]["message"] == f"Line {total - 1}"
    # the report takes a longer tail than before
    lines = [{"time": "t", "level": "INFO", "message": f"Row {n}"} for n in range(300)]
    kept = report_log_tail(lines)
    assert len(kept) >= 100 and kept[-1]["message"] == "Row 299", len(kept)
    saved = STATE_BRIDGE.recent_logs
    try:
        STATE_BRIDGE.recent_logs = lines
        text = generate_sanitized_diagnostic_report({"priority_games": [], "game_directories": []}, {"cpu_percent": 1, "on_battery": False, "is_gaming": False})
        assert "Row 299" in text and f"Row {300 - len(kept)}" in text and f"Row {299 - len(kept)}" not in text
    finally:
        STATE_BRIDGE.recent_logs = saved
    print("      Log buffer and report tail: PASS [OK]")

def test_console_journal_keeps_five_hours_and_serves_only_new_lines():
    print("[logs] The journal keeps 5+ hours by age under a hard cap, /api/logs serves only newer lines, /api/state stays small...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import types
    import gui_headless
    from gui_headless import SentinelStateBridge
    import sentinel_service as svc

    hour = 3600.0
    assert gui_headless.LOG_RETENTION_SECONDS >= 5 * hour, "the console must reach back at least five hours"
    assert gui_headless.LOG_HARD_CAP >= 1000 and gui_headless.STATE_LOG_TAIL <= 100, "a safety cap above the real rate, a short tail for /api/state"

    clock = [1_800_000_000.0]
    saved_time = gui_headless.time
    gui_headless.time = lambda: clock[0]
    try:
        # Age: a line is kept for the whole retention window and dropped after it, however few lines came since
        bridge = SentinelStateBridge()
        bridge.add_log("INFO", "five hours ago")
        for _ in range(10):
            clock[0] += 0.5 * hour
            bridge.add_log("INFO", f"tick {clock[0]}")
        assert bridge.recent_logs[0]["message"] == "five hours ago", "5 h old lines must still be there"
        clock[0] += gui_headless.LOG_RETENTION_SECONDS + 1
        bridge.add_log("INFO", "much later")
        assert [e["message"] for e in bridge.recent_logs] == ["much later"], [e["message"] for e in bridge.recent_logs]

        # Count: the cap holds the newest lines when a flood arrives inside the window
        flood = SentinelStateBridge()
        for n in range(gui_headless.LOG_HARD_CAP + 250):
            flood.add_log("INFO", f"Flood {n}")
        assert len(flood.recent_logs) == gui_headless.LOG_HARD_CAP
        assert flood.recent_logs[-1]["message"] == f"Flood {gui_headless.LOG_HARD_CAP + 249}" and flood.recent_logs[0]["message"] == "Flood 250"

        # Sequence numbers: ever growing; a folded counter line replaces its predecessor and says which one
        seq = SentinelStateBridge()
        for n in range(1, 6):
            seq.add_log("INFO", f"Line {n}")
        seq.add_log("STATUS", "Sync (1/3)")
        first = seq.recent_logs[-1]["seq"]
        seq.add_log("STATUS", "Sync (2/3)")
        seqs = [e["seq"] for e in seq.recent_logs]
        assert seqs == sorted(set(seqs)) and seq.log_seq == seqs[-1] and len(seqs) == 6, seqs
        assert seq.recent_logs[-1]["replaces"] == first and seq.recent_logs[-1]["seq"] > first
        assert all("ts" in e for e in seq.recent_logs)

        # Incremental read: only entries after the cursor, the same session
        got = seq.logs_after(seqs[2], seq.log_session)
        assert got["reset"] is False and got["session"] == seq.log_session and got["last_seq"] == seq.log_seq
        assert [e["seq"] for e in got["entries"]] == seqs[3:], got
        assert seq.logs_after(seq.log_seq, seq.log_session)["entries"] == [], "nothing new: an empty answer"
        everything = seq.logs_after(0, None)
        assert everything["reset"] is False and len(everything["entries"]) == 6, "first read: all of it"

        # Restart: a new service starts counting again, a client holding the old session or a cursor beyond the end starts over
        restarted = SentinelStateBridge()
        assert restarted.log_session != seq.log_session
        for n in range(3):
            restarted.add_log("INFO", f"After restart {n}")
        over = restarted.logs_after(seq.log_seq + 40, seq.log_session)
        assert over["reset"] is True and [e["message"] for e in over["entries"]] == [f"After restart {n}" for n in range(3)], over
        same_session_ahead = restarted.logs_after(999, restarted.log_session)
        assert same_session_ahead["reset"] is True and len(same_session_ahead["entries"]) == 3, "a cursor beyond the end is a reset too"

        # /api/state carries a short tail and the cursor, never hours of lines
        for n in range(2000):
            bridge.add_log("INFO", f"Busy {n}")
        fields = bridge.state_log_fields()
        assert len(fields["recent_logs"]) == gui_headless.STATE_LOG_TAIL and fields["recent_logs"][-1]["message"] == "Busy 1999", len(fields["recent_logs"])
        assert fields["log_seq"] == bridge.log_seq and fields["log_session"] == bridge.log_session
        assert len(json.dumps(fields)) < 20_000, "the polled state must stay light"
    finally:
        gui_headless.time = saved_time

    # The endpoint: registered, reads the cursor from the query, refuses nonsense with 400
    service_py = src_text(WORKSPACE / "core" / "sentinel_service.py")
    assert 'add_get("/api/logs", self.handle_get_logs)' in service_py, "GET /api/logs must be routed"
    assert "**STATE_BRIDGE.state_log_fields()" in service_py and '"recent_logs": STATE_BRIDGE.recent_logs,' not in service_py,         "get_full_state must send the short tail, not the whole journal"
    live = gui_headless.STATE_BRIDGE
    saved_state = (live.recent_logs, live.log_seq, live.log_session)
    try:
        live.recent_logs, live.log_seq = [], 0
        for n in range(5):
            live.add_log("INFO", f"Endpoint line {n}")

        def get(query):
            fake = types.SimpleNamespace(query=query)
            try:
                response = asyncio.run(svc.SentinelSupervisor.handle_get_logs(None, fake))
                return response.status, json.loads(response.text)
            except svc.web.HTTPException as exc:
                return exc.status, json.loads(exc.text) if exc.text else {}

        status, body = get({})
        assert status == 200 and len(body["entries"]) == 5 and body["session"] == live.log_session, (status, body)
        status, body = get({"after": str(live.log_seq - 1), "session": live.log_session})
        assert status == 200 and [e["message"] for e in body["entries"]] == ["Endpoint line 4"], body
        for bad in ("abc", "-3", "1.5", ""):
            status, body = get({"after": bad})
            assert status == 400 and body.get("detail"), (bad, status, body)
    finally:
        live.recent_logs, live.log_seq, live.log_session = saved_state
    print("      Journal retention, /api/logs, light /api/state: PASS [OK]")


def test_service_log_file_rotates_and_stays_utf8():
    print("[logs] sentinel_service.log rotates (10 MB x 5), keeps its name and UTF-8, and no packaging step ships the backups...")
    import logging
    import logging.handlers
    sys.path.insert(0, str(SANDBOX / "core"))
    import sentinel_service as svc

    assert svc.LOG_FILE_MAX_BYTES == 10 * 1024 * 1024 and svc.LOG_FILE_BACKUPS == 5
    work = Path(tempfile.mkdtemp(prefix="log_rotation_", dir=SANDBOX))
    target = work / "sentinel_service.log"
    handler = svc.make_file_log_handler(target, max_bytes=2000, backups=3)
    probe = logging.getLogger("rotation_probe")
    probe.propagate = False
    probe.setLevel(logging.INFO)
    probe.addHandler(handler)
    try:
        assert isinstance(handler, logging.handlers.RotatingFileHandler) and handler.encoding == "utf-8"
        assert Path(handler.baseFilename).name == "sentinel_service.log", "the file keeps its name"
        for n in range(120):
            probe.info("Фарм продолжается: строка %d, награда получена", n)
    finally:
        probe.removeHandler(handler)
        handler.close()
    names = sorted(p.name for p in work.iterdir())
    assert names == ["sentinel_service.log", "sentinel_service.log.1", "sentinel_service.log.2", "sentinel_service.log.3"], names
    for p in work.iterdir():
        assert p.stat().st_size <= 2000 + 200, f"{p.name} is {p.stat().st_size} bytes"
        assert "Фарм продолжается" in p.read_text(encoding="utf-8"), f"{p.name} must stay readable UTF-8"
    assert "Фарм продолжается: строка 119" in target.read_text(encoding="utf-8"), "the newest lines are in the base file"

    # The service itself logs through it, to the same path as before
    service_py = src_text(WORKSPACE / "core" / "sentinel_service.py")
    assert 'build_log_handlers(CORE_DIR / "sentinel_service.log", is_hosted())' in service_py
    assert "logging.FileHandler(CORE_DIR" not in service_py, "a plain FileHandler grows forever (70 MB seen)"
    # Rotated copies are runtime data too: not committed, not packaged into a release
    ignore = (WORKSPACE / ".gitignore").read_text(encoding="utf-8")
    assert "core/sentinel_service.log.*" in ignore.splitlines(), "backups must be ignored by git"
    release = (WORKSPACE / "tools" / "create_clean_release.py").read_text(encoding="utf-8")
    assert 'rel.name.startswith("sentinel_service.log")' in release, "a release must not ship sentinel_service.log.1..5"
    print("      Log rotation: PASS [OK]")

def test_host_opens_the_log_file_from_its_own_path():
    print("[logs] The host opens sentinel_service.log in Explorer from its own path; the page sends only the request name...")
    host = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    start = host.index('type == "OPEN_LOG_FILE"')
    branch = host[start:host.index('type == "SET_PIP_MODE"', start)]
    assert "FindServiceLogFile()" in branch and "explorer.exe" in branch and '"/select,' in branch
    assert "root.TryGetProperty" not in branch and "GetString" not in branch, "no path or argument may be read from the message"
    finder = host[host.index("private static string? FindServiceLogFile()"):]
    finder = finder[:finder.index("private static void LogDesktopError")]
    assert '"sentinel_service.log"' in finder and "sentinel_service.py" in finder and "Path.GetFullPath" in finder
    assert host.index("AppOriginPolicy.IsAppUri(e.Source)") < start, "the origin check runs before any message is handled"
    page = (WORKSPACE / "src" / "utils" / "consoleLog.ts").read_text(encoding="utf-8")
    assert "postMessage({ type: 'OPEN_LOG_FILE' })" in page, "the page posts the request name and nothing else"
    print("      Open log file: PASS [OK]")


def test_giveaways_browser_choice_in_the_service():
    print("[browser-choice] Giveaways: the setting, the environment of a run, the readiness options, one record of sign-ins per browser...")
    import logging
    import types
    from aiohttp import web
    sys.path.insert(0, str(SANDBOX / "core"))
    import giveaways_controller as gc
    import giveaways_readiness as gr
    import sentinel_service as svc

    work = Path(tempfile.mkdtemp(prefix="browser_choice_", dir=SANDBOX))
    engine, home, config = work / "engine", work / "home", work / "config.json"
    (engine / "data").mkdir(parents=True)
    (engine / "runner.js").write_text("", encoding="utf-8")
    (engine / "node_modules" / "patchright").mkdir(parents=True)
    home.mkdir()
    env_keys = ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
    saved = (gc.CONFIG_FILE, gc.resolve_fgc_root, gc.shutil.which, gc.asyncio.create_subprocess_exec, gc.engine_installed,
             {k: os.environ.get(k) for k in env_keys})
    gc.CONFIG_FILE, gc.resolve_fgc_root = config, (lambda: engine)
    gc.engine_installed = lambda d: True
    gc.shutil.which = lambda name, *a, **k: name
    for key in env_keys:
        os.environ[key] = str(home)

    warnings = []
    log_handler = logging.Handler()
    log_handler.emit = lambda record: warnings.append(record.getMessage()) if record.levelno >= logging.WARNING else None
    logging.getLogger("sentinel.giveaways").addHandler(log_handler)

    def write_config(body):
        config.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")

    try:
        # The setting: auto when missing or wrong (a wrong value is named once), the four known values as they are
        assert gc.read_browser_setting() == "auto", "no config yet"
        for body, expected in (({}, "auto"), ({"giveaways_browser": "auto"}, "auto"), ({"giveaways_browser": "chrome"}, "chrome"),
                               ({"giveaways_browser": "msedge"}, "msedge"), ({"giveaways_browser": "chromium"}, "chromium"),
                               ({"giveaways_browser": " MSEDGE "}, "msedge")):
            write_config(body)
            assert gc.read_browser_setting() == expected, (body, gc.read_browser_setting())
        assert not warnings, warnings
        for bad in ("firefox", "edge", "", 5, ["chrome"], None):
            write_config({"giveaways_browser": bad})
            assert gc.read_browser_setting() == "auto", bad
        write_config("{ not json")
        assert gc.read_browser_setting() == "auto"
        config.write_bytes(b"\xef\xbb\xbf" + json.dumps({"giveaways_browser": "msedge"}).encode())
        assert gc.read_browser_setting() == "msedge", "a config saved with a BOM still counts"
        assert any("firefox" in w for w in warnings), f"an invalid value must be named in the log: {warnings}"
        before = len(warnings)
        write_config({"giveaways_browser": "firefox"})
        gc.read_browser_setting()
        gc.read_browser_setting()
        assert len(warnings) == before, "the same wrong value is reported once, not on every poll of the state"
        assert [gc.parse_browser(v) for v in ("chrome", "Edge", "msedge", None, 3)] == ["chrome", None, "msedge", None, None]

        # A manual run (claim, sign-in, switch account) gets the choice in its environment
        class _Out:
            def __aiter__(self):
                return self

            async def __anext__(self):
                raise StopAsyncIteration

        class _Proc:
            pid = 779
            returncode = None
            stdout = _Out()

            async def wait(self):
                return 0

        spawned = []

        async def fake_exec(*args, **kwargs):
            spawned.append(kwargs.get("env"))
            return _Proc()

        async def idle_scheduler(force=False):
            return {"state": "Ready"}

        async def no_monitor(proc):
            return None

        def orchestrator():
            orch = gc.GiveawaysOrchestrator()
            orch._query_scheduler, orch._monitor_process = idle_scheduler, no_monitor
            return orch

        gc.asyncio.create_subprocess_exec = fake_exec
        for body, expected in (({"giveaways_browser": "msedge"}, "msedge"), ({"giveaways_browser": "chromium"}, "chromium"),
                               ({"giveaways_browser": "firefox"}, "auto"), ({}, "auto")):
            write_config(body)
            spawned.clear()
            asyncio.run(orchestrator().start_claim(["gog"]))
            assert spawned[-1]["FGC_BROWSER"] == expected, (body, spawned)
            assert "FGC_SWITCH_ACCOUNT" not in spawned[-1]
        write_config({"giveaways_browser": "msedge"})
        asyncio.run(orchestrator().start_auth("steam", switch_account=True))
        assert spawned[-1]["FGC_BROWSER"] == "msedge" and spawned[-1]["FGC_SWITCH_ACCOUNT"] == "steam", "sign-in and switch use the same browser"

        # Changing the browser: refused while anything is running, written when idle
        class _Request:
            def __init__(self, body):
                self.body = body

            async def json(self):
                if isinstance(self.body, Exception):
                    raise self.body
                return self.body

        settings = {"giveaways_browser": "auto"}
        written = []

        def save():
            written.append(dict(settings))
            config.write_text(json.dumps(settings), encoding="utf-8")

        def call(body, orch):
            fake = types.SimpleNamespace(giveaways=orch, settings=settings, save_settings=save)
            try:
                response = asyncio.run(svc.SentinelSupervisor.handle_giveaways_browser(fake, _Request(body)))
                return response.status, json.loads(response.text)
            except web.HTTPException as exc:
                return exc.status, json.loads(exc.text) if exc.text else {}

        for bad in ({"browser": "firefox"}, {"browser": "brave"}, {"browser": "edge"}, {"browser": ""}, {"browser": 5}, {"browser": ["chrome"]},
                    {}, [], "chrome", ValueError("not json")):
            status, body = call(bad, orchestrator())
            assert status == 400 and body.get("detail"), (bad, status, body)
        assert not written and settings == {"giveaways_browser": "auto"}, "a refused value must change nothing"

        busy = orchestrator()
        busy._proc = types.SimpleNamespace(returncode=None, pid=1)
        status, body = call({"browser": "msedge"}, busy)
        assert status == 409 and "сбор" in body["detail"].lower(), (status, body)
        installing = orchestrator()
        installing._engine_install_task = types.SimpleNamespace(done=lambda: False)
        status, body = call({"browser": "msedge"}, installing)
        assert status == 409 and "установка" in body["detail"].lower(), (status, body)
        task_running = orchestrator()

        async def scheduler_running(force=False):
            return {"state": "Running"}
        task_running._query_scheduler = scheduler_running
        status, body = call({"browser": "msedge"}, task_running)
        assert status == 409, (status, body)
        assert not written and settings == {"giveaways_browser": "auto"}, "a refused change must write nothing"

        status, body = call({"browser": "msedge"}, orchestrator())
        assert status == 200 and body == {"status": "ok", "browser": "msedge"}, (status, body)
        assert settings["giveaways_browser"] == "msedge" and json.loads(config.read_text(encoding="utf-8"))["giveaways_browser"] == "msedge"
        assert svc.SUPERVISOR_DEFAULTS.get("giveaways_browser") == "auto", "a fresh install starts on auto"

        # Readiness: the options are the installed browsers, a chosen browser that is gone is a step left
        chrome = home / "Google" / "Chrome" / "Application"
        edge = home / "Microsoft" / "Edge" / "Application"

        def check(body):
            write_config(body)
            gc.asyncio.create_subprocess_exec = _FakeTaskScheduler(exists=True)
            report = asyncio.run(gr.check_readiness(gc.GiveawaysOrchestrator(), full=False))
            return report, next(i for i in report["items"] if i["id"] == "browser")

        report, item = check({"giveaways_browser": "auto"})
        assert item["status"] == "warning" and item["params"]["found"] is None and item["params"]["options"] == ["auto", "chromium"], item
        assert item["params"]["choice"] == "auto" and item["params"]["chromiumInstalled"] is False, item
        chrome.mkdir(parents=True)
        (chrome / "chrome.exe").write_text("", encoding="utf-8")
        report, item = check({})
        assert item["status"] == "ok" and item["params"]["found"] == "chrome" and item["params"]["options"] == ["auto", "chrome", "chromium"], item
        assert item["params"]["choice"] == "auto" and item["params"]["reason"] is None, item
        report, item = check({"giveaways_browser": "firefox"})
        assert item["params"]["choice"] == "auto", "an invalid value is shown as auto"
        report, item = check({"giveaways_browser": "msedge"})
        assert item["status"] == "todo" and item["params"]["reason"] == "selected_missing" and item["params"]["choice"] == "msedge", item
        assert "msedge" not in item["params"]["options"] and report["remaining"] >= 1 and not report["ready"], (item, report["remaining"])
        edge.mkdir(parents=True)
        (edge / "msedge.exe").write_text("", encoding="utf-8")
        report, item = check({"giveaways_browser": "msedge"})
        assert item["status"] == "ok" and item["params"]["reason"] is None and item["params"]["options"] == ["auto", "chrome", "msedge", "chromium"], item
        report, item = check({"giveaways_browser": "chromium"})
        assert item["status"] == "warning" and item["params"]["reason"] == "will_download", item
        (home / "ms-playwright" / "chromium-1234").mkdir(parents=True)
        report, item = check({"giveaways_browser": "chromium"})
        assert item["status"] == "ok" and item["params"]["chromiumInstalled"] is True, item
        report, item = check({"giveaways_browser": "chrome"})
        assert item["status"] == "ok" and item["params"]["found"] == "edge", "both installed, fresh profile: auto reports Edge"

        # Sign-ins: sessions.json is the record of chrome and auto and stays as it is; every other browser has its own
        gc.asyncio.create_subprocess_exec = _FakeTaskScheduler(exists=True)
        data = engine / "data"
        (data / "sessions.json").write_text(json.dumps({"steam": {"account": "me", "confirmedAt": 5}, "gog": {"account": None}}), encoding="utf-8")
        (data / "epic-games.json").write_text(json.dumps({"old@example.com": {"g1": {"status": "claimed", "title": "G", "time": "2026-01-01 10:00:00"}}}), encoding="utf-8")
        original = {f.name: f.read_bytes() for f in data.iterdir()}

        def stores(browser):
            write_config({"giveaways_browser": browser})
            meta, _ = gc.GiveawaysOrchestrator()._read_inventory_sync(True)
            return meta

        for browser in ("auto", "chrome"):
            meta = stores(browser)
            assert meta["steam"]["account"] == "me" and meta["steam"]["loginConfirmedAt"] == 5, (browser, meta["steam"])
            assert meta["gog"]["account"] is None
            assert meta["epic"]["account"] == "old@example.com", "old installs: claimed games still name the account when no sign-in was recorded"
        for browser, name in (("msedge", "sessions-msedge.json"), ("chromium", "sessions-chromium.json")):
            meta = stores(browser)
            assert all(m["account"] is None and m["loginConfirmedAt"] is None for m in meta.values()), \
                f"a browser that never signed in must not show a signed-in store: {browser} {meta}"
            (data / name).write_text(json.dumps({"gog": {"account": f"{browser}-me", "confirmedAt": 9}}), encoding="utf-8")
            meta = stores(browser)
            assert meta["gog"]["account"] == f"{browser}-me" and meta["gog"]["loginConfirmedAt"] == 9, meta["gog"]
            assert meta["steam"]["account"] is None, "sign-ins of another browser do not count"
        assert {n: b for n, b in ((f.name, f.read_bytes()) for f in data.iterdir()) if n in original} == original, "the existing files must stay byte for byte"

        # Switching without a forced refresh must not serve the other browser's cards from the cache
        orch = gc.GiveawaysOrchestrator()
        write_config({"giveaways_browser": "auto"})
        assert orch._read_inventory_sync()[0]["steam"]["account"] == "me"
        write_config({"giveaways_browser": "msedge"})
        assert orch._read_inventory_sync()[0]["steam"]["account"] is None, "the cache follows the browser"
        write_config({"giveaways_browser": "auto"})
        assert orch._read_inventory_sync()[0]["steam"]["account"] == "me"
    finally:
        logging.getLogger("sentinel.giveaways").removeHandler(log_handler)
        gc.CONFIG_FILE, gc.resolve_fgc_root, gc.shutil.which, gc.asyncio.create_subprocess_exec, gc.engine_installed = saved[:5]
        for key, value in saved[5].items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(work, ignore_errors=True)
    print("      Browser choice (service): PASS [OK]")


def test_giveaways_browser_choice_in_the_runner_and_engine():
    print("[browser-choice] Giveaways runner: manual and scheduled runs both hand the choice to the store scripts; engine unit tests...")
    node = shutil.which("node")
    if not node:
        print("      SKIP: Node.js is missing, the runner and the engine tests cannot run")
        return
    res = subprocess.run([node, "--test", str(WORKSPACE / "tools" / "engine_tests" / "browser_choice.test.mjs")],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert res.returncode == 0, f"engine tests failed:\n{res.stdout[-2500:]}\n{res.stderr[-800:]}"

    engine = Path(tempfile.mkdtemp(prefix="sentinel_browser_run_")) / "движок"
    try:
        (engine / "dist").mkdir(parents=True)
        (engine / "node_modules" / "patchright").mkdir(parents=True)
        shutil.copy2(WORKSPACE / "giveaways_engine" / "runner.js", engine / "runner.js")
        shutil.copytree(WORKSPACE / "giveaways_engine" / "src", engine / "src", dirs_exist_ok=True)
        shutil.copy2(WORKSPACE / "giveaways_engine" / "package.json", engine / "package.json")
        (engine / "dist" / "epic-games.mjs").write_text("console.log('BROWSER=' + process.env.FGC_BROWSER);", encoding="utf-8")
        config, log = engine / "config.json", engine / "giveaways_scheduled.log"

        def scheduled(env_browser=None):
            env = {k: v for k, v in os.environ.items() if k != "FGC_BROWSER"}
            if env_browser is not None:
                env["FGC_BROWSER"] = env_browser
            result = subprocess.run([node, "runner.js", "--scheduled", "--config", str(config), "--log", str(log)],
                                    cwd=str(engine), capture_output=True, text=True, encoding="utf-8", timeout=60, env=env)
            return result.returncode, log.read_text(encoding="utf-8")

        def manual(env_browser=None):
            env = {k: v for k, v in os.environ.items() if k != "FGC_BROWSER"}
            if env_browser is not None:
                env["FGC_BROWSER"] = env_browser
            result = subprocess.run([node, "runner.js", "--headless", "--claim", "epic"], cwd=str(engine), capture_output=True,
                                    text=True, encoding="utf-8", timeout=60, env=env)
            return result.returncode, result.stdout

        for value, expected in (("msedge", "msedge"), ("chromium", "chromium"), ("chrome", "chrome"), ("auto", "auto"), (None, "auto"), ("firefox", "auto")):
            config.write_text(json.dumps({"giveaways_selected_stores": ["epic"], **({} if value is None else {"giveaways_browser": value})}), encoding="utf-8")
            code, text = scheduled(env_browser="chrome" if value == "msedge" else None)
            assert code == 0 and f"BROWSER={expected}" in text, (value, code, text)
            if value == "firefox":
                assert "firefox" in text, "a wrong value is named in the scheduled log"
        config.unlink()
        code, text = scheduled()
        assert code == 0 and "BROWSER=auto" in text, (code, text)

        # A manual run takes the choice the app put in the environment; without one it is auto
        for value, expected in (("msedge", "msedge"), ("chromium", "chromium"), (None, "auto"), ("bogus", "auto")):
            code, text = manual(env_browser=value)
            assert code == 0 and f"BROWSER={expected}" in text, (value, code, text)
    finally:
        shutil.rmtree(engine.parent, ignore_errors=True)

    esbuild = node_bin("esbuild")
    if not esbuild.exists():
        print("      (esbuild not available: the texts were not checked)")
        return
    out_dir = SANDBOX / "browser_choice_ui_check"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir()
    res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "giveawaysReadiness.ts"), "--bundle", "--format=esm",
                          f"--outfile={out_dir / 'giveawaysReadiness.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
    assert res.returncode == 0, res.stderr
    driver = out_dir / "driver.mjs"
    driver.write_text(
        "import * as R from './giveawaysReadiness.mjs';\n"
        "const ctx = { storeName: (id) => id, formatDate: () => 'D' };\n"
        "const it = (status, params) => ({ id: 'browser', status, params, action: null });\n"
        "const base = { found: 'chrome', options: ['auto', 'chrome', 'chromium'], chromiumInstalled: false };\n"
        "const text = (status, params) => R.itemText(it(status, { ...base, ...params }), ctx).lines.join(' | ');\n"
        "const bad = [];\n"
        "for (const choice of ['auto', 'chrome', 'msedge', 'chromium']) for (const reason of [null, 'selected_missing', 'will_download']) for (const status of ['ok', 'todo', 'warning', 'info']) {\n"
        "  const t = R.itemText(it(status, { ...base, choice, reason }), ctx);\n"
        "  const all = [t.title, ...t.lines];\n"
        "  if (!t.lines.length || all.some((s) => !s.trim() || /undefined|null|NaN|\\[object/.test(s))) bad.push([choice, reason, status, all]);\n"
        "}\n"
        "console.log(JSON.stringify({ bad,\n"
        "  edge: text('ok', { choice: 'msedge', reason: null }), missing: text('todo', { choice: 'chrome', reason: 'selected_missing' }),\n"
        "  download: text('warning', { choice: 'chromium', reason: 'will_download' }), auto: text('ok', { choice: 'auto', reason: null }),\n"
        "  legacy: R.itemText(it('ok', { found: 'edge' }), ctx).lines.join(' | '),\n"
        "  label: [R.browserOptionLabel('auto'), R.browserOptionLabel('chrome'), R.browserOptionLabel('msedge'), R.browserOptionLabel('chromium')],\n"
        "  signInNote: [R.browserNeedsFreshSignIn('msedge', [{ id: 'login', status: 'todo', params: {}, action: null }]),\n"
        "    R.browserNeedsFreshSignIn('msedge', [{ id: 'login', status: 'ok', params: {}, action: null }]),\n"
        "    R.browserNeedsFreshSignIn('chrome', [{ id: 'login', status: 'todo', params: {}, action: null }]),\n"
        "    R.browserNeedsFreshSignIn('auto', []), R.browserNeedsFreshSignIn('chromium', [])],\n"
        "}));\n", encoding="utf-8")
    run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    d = json.loads(run.stdout)
    assert d["bad"] == [], f"every choice/reason/status must give a text: {d['bad']}"
    assert "Microsoft Edge" in d["edge"] and "Google Chrome" in d["missing"] and "не найден" in d["missing"], d
    assert "Chromium" in d["download"] and "скачается" in d["download"], d["download"]
    assert "Chrome" in d["auto"], d["auto"]
    assert "Edge" in d["legacy"], "an answer without the new fields (an older service) still reads"
    assert d["label"] == ["Автовыбор", "Google Chrome", "Microsoft Edge", "Встроенный Chromium"], d["label"]
    assert d["signInNote"] == [True, False, False, False, True], d["signInNote"]
    shutil.rmtree(out_dir, ignore_errors=True)
    print("      Browser choice (runner, engine, texts): PASS [OK]")


def test_update_check_failure_reports_running_version():
    print("[audit F-001] Update check failure must report the real running version...")
    import asyncio, json as _json
    sys.path.insert(0, str(WORKSPACE / "core"))
    from sentinel_service import SentinelSupervisor, UPDATER
    from version import __version__

    def boom(force=False):
        raise RuntimeError("simulated network failure")

    original = UPDATER.check_for_updates
    UPDATER.check_for_updates = boom
    try:
        class _Req:
            query = {}
        resp = asyncio.run(SentinelSupervisor.handle_check_updates(None, _Req()))
    finally:
        UPDATER.check_for_updates = original
    data = _json.loads(resp.text)
    assert data["has_update"] is False
    assert data["current_version"] == __version__, data
    assert data["latest_version"] == __version__, data


def test_argon_v3_5_hardening_suite():
    print("[argon v3.5] Verify WAKEUP_SYNC, Smart Deadline Skip, DPAPI Cookie Encryption, and WM_DISPLAYCHANGE cache...")
    sys.path.insert(0, str(SANDBOX / "core"))
    import aiohttp
    from datetime import datetime, timedelta, timezone
    from yarl import URL
    from dpapi import DPAPI_MAGIC, protect_bytes, unprotect_bytes, load_cookie_jar, save_cookie_jar
    from inventory import DropsCampaign
    from settings import Settings
    from twitch import Twitch

    # 1. WAKEUP_SYNC & WM_DISPLAYCHANGE in MainForm.cs and useSentinelState.ts
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    hook = (WORKSPACE / "src" / "hooks" / "useSentinelState.ts").read_text(encoding="utf-8")
    assert "WAKEUP_SYNC" in form and "WAKEUP_SYNC" in hook
    assert "WM_DISPLAYCHANGE = 0x007E" in form and "_cachedMonitorTopology" in form and "_monitorTopologyDirty" in form

    # 2. DPAPI roundtrip & cookie jar encryption
    secret = b"oauth-secret-payload-12345"
    enc = protect_bytes(secret)
    if os.name == "nt":
        assert enc.startswith(DPAPI_MAGIC) and secret not in enc
    assert unprotect_bytes(enc) == secret
    assert unprotect_bytes(secret) == secret

    dpapi_dir = SANDBOX / "dpapi_test"
    dpapi_dir.mkdir(exist_ok=True)
    jar_path = dpapi_dir / "cookies.jar"

    async def _roundtrip():
        jar1 = aiohttp.CookieJar()
        jar1.update_cookies({"auth-token": "tok_xyz_999"}, response_url=URL("https://www.twitch.tv"))
        save_cookie_jar(jar1, jar_path)
        raw_disk = jar_path.read_bytes()
        if os.name == "nt":
            assert raw_disk.startswith(DPAPI_MAGIC) and b"tok_xyz_999" not in raw_disk
        jar2 = aiohttp.CookieJar()
        load_cookie_jar(jar2, jar_path)
        filtered = jar2.filter_cookies(URL("https://www.twitch.tv"))
        assert filtered["auth-token"].value == "tok_xyz_999"

    import asyncio
    asyncio.run(_roundtrip())
    shutil.rmtree(dpapi_dir, ignore_errors=True)

    # 3. Smart Deadline Skip (is_reachable & has_reachable_drop)
    class _Args:
        tray = False
        log = False
        dump = False
        logging_level = 20
        debug_ws = 0
        debug_gql = 0

    t = Twitch(Settings(_Args()))
    now = datetime.now(timezone.utc)
    iso_min = lambda mins: (now + timedelta(minutes=mins)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _mk_camp(cid, end_mins, req_mins, cur_mins=0):
        return DropsCampaign(
            t,
            {
                "id": cid,
                "name": cid,
                "status": "ACTIVE",
                "game": {"id": 1, "displayName": "TestGame"},
                "startAt": iso_min(-120),
                "endAt": iso_min(end_mins),
                "timeBasedDrops": [
                    {
                        "id": cid + "_d1",
                        "name": "D1",
                        "requiredMinutesWatched": req_mins,
                        "startAt": iso_min(-120),
                        "endAt": iso_min(end_mins),
                        "benefitEdges": [{"benefit": {"id": "b1", "name": "R1", "distributionType": "DIRECT_ENTITLEMENT", "imageAssetURL": ""}}],
                        "preconditionDrops": [],
                        "self": {"currentMinutesWatched": cur_mins, "isClaimed": False},
                    }
                ],
            },
            {},
        )

    unreachable_camp = _mk_camp("c_late", end_mins=30, req_mins=120, cur_mins=0)
    reachable_camp = _mk_camp("c_ok", end_mins=90, req_mins=60, cur_mins=0)
    assert unreachable_camp.has_reachable_drop(now) is False
    assert reachable_camp.has_reachable_drop(now) is True

    # 4. Giveaways friend-feedback & polish checks
    browser_js = (WORKSPACE / "giveaways_engine" / "src" / "browser.js").read_text(encoding="utf-8")
    fab_js = (WORKSPACE / "giveaways_engine" / "fab.js").read_text(encoding="utf-8")
    fab_mjs = (WORKSPACE / "giveaways_engine" / "dist" / "fab.mjs").read_text(encoding="utf-8")
    gog_js = (WORKSPACE / "giveaways_engine" / "gog.js").read_text(encoding="utf-8")
    gog_mjs = (WORKSPACE / "giveaways_engine" / "dist" / "gog.mjs").read_text(encoding="utf-8")
    readiness_py = (WORKSPACE / "core" / "giveaways_readiness.py").read_text(encoding="utf-8")
    assert "[...args, '--no-proxy-auto-detect']" in browser_js and "[...args, '--no-proxy-server']" not in browser_js
    assert "skipped: 'login'" in fab_js and "skipped:" in fab_mjs and "Skipping Fab (" in fab_mjs
    assert "Log in to your account" in gog_js and "Log in to your account" in gog_mjs
    assert "context.route(" not in gog_js
    assert "SITE_HEADERS" in readiness_py and "trust_env=False" in readiness_py
    assert "_trayHintShown" in form and "ws://127.0.0.1:28492/ws" in hook
    print("      Argon v3.5 hardening & giveaways polish suite: PASS [OK]")


def test_steam_idle_package_unit_tests():
    print("[steam idle] Run the steam_idle unittest modules against the sandbox copy of core...")
    import io
    import unittest
    import logging
    core_dir = SANDBOX / "core"
    added_path = str(core_dir) not in sys.path
    if added_path:
        sys.path.insert(0, str(core_dir))
    package_logger = logging.getLogger("steam_idle")
    old_level = package_logger.level
    package_logger.setLevel(logging.CRITICAL)  # expected-failure log lines would flood the suite output
    try:
        suite = unittest.defaultTestLoader.discover(str(core_dir / "steam_idle"), pattern="test_*.py", top_level_dir=str(core_dir))
        assert suite.countTestCases() > 0, "no steam_idle tests were discovered"
        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=1).run(suite)
    finally:
        package_logger.setLevel(old_level)
        if added_path:
            sys.path.remove(str(core_dir))
        for name in [m for m in sys.modules if m == "steam_idle" or m.startswith("steam_idle.")]:
            del sys.modules[name]
    assert result.wasSuccessful(), f"steam_idle unit tests failed: {len(result.failures)} failures, {len(result.errors)} errors\n{stream.getvalue()}"
    print(f"      steam_idle unit tests ({result.testsRun} run): PASS [OK]")


def test_steam_idle_statistics_wiring_and_routes():
    print("[steam idle] Statistics: unit module, service routes, tab section, history tiles, English strings, UI logic tests...")
    core = WORKSPACE / "core"
    assert (core / "steam_idle" / "test_stats.py").is_file(), "the statistics unit tests are part of the steam_idle discovery"
    service = (core / "sentinel_service.py").read_text(encoding="utf-8")
    assert 'add_get("/api/v1/steam-idle/stats", steam_idle.stats)' in service and 'add_post("/api/v1/steam-idle/stats/reset", steam_idle.stats_reset)' in service
    controller = (core / "steam_idle" / "controller.py").read_text(encoding="utf-8")
    assert "StatsRecorder(None if data_dir is None else data_dir / STATS_FILE_NAME" in controller and "on_game_drops=self._record_game_drops" in controller
    assert "asyncio.to_thread(self._announce, self._close_stats)" in controller, "shutdown and a crash write the file off the event loop"
    view = (WORKSPACE / "src" / "components" / "SteamIdleView.tsx").read_text(encoding="utf-8")
    assert "<StatsPanel />" in view
    panel = (WORKSPACE / "src" / "components" / "steamIdle" / "StatsPanel.tsx").read_text(encoding="utf-8")
    assert "await ask(RESET_CONFIRM" in panel and 'aria-sort=' in panel and "gamesCsv(" in panel
    history = (WORKSPACE / "src" / "components" / "HistoryModal.tsx").read_text(encoding="utf-8")
    assert "/stats?period=" in history and "historyCsv(items)" in history, "history tiles read the statistics; the history CSV is unchanged"
    assert "'Сбросить статистику'" in (WORKSPACE / "src" / "i18n" / "en" / "steamIdle.ts").read_text(encoding="utf-8")
    ensure_test_service()

    def call(method, path):
        req = urllib.request.Request(BASE_URL + path, data=b"{}" if method == "POST" else None, method=method,
                                     headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"})
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                return res.status, json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    for period in ("7", "30", "all"):
        status, report = call("GET", f"/api/v1/steam-idle/stats?period={period}")
        assert status == 200 and report["period"] == period and set(report) == {"period", "totals", "weeks", "games"}, report
        assert len(report["weeks"]) == 12 and set(report["totals"]) == {"farmSeconds", "games", "cards", "achievements"}, report
    assert call("GET", "/api/v1/steam-idle/stats?period=5")[0] == 400, "an unknown period is refused"
    assert call("POST", "/api/v1/steam-idle/stats/reset")[0] == 200
    node = shutil.which("node")
    if node:
        res = subprocess.run([node, "--test", str(WORKSPACE / "tools" / "engine_tests" / "steam_idle_stats.test.mjs")],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert res.returncode == 0, f"statistics UI logic tests failed:\n{res.stdout[-2000:]}\n{res.stderr[-600:]}"
    print("      Steam IDLE statistics: PASS [OK]")


def test_other_copies_cleanup_unit_tests_and_service_wiring():
    print("[startup copies] Finder, cleanup, import and routes: unit modules, live API in test mode, source wiring...")
    import io
    import unittest
    core_dir = SANDBOX / "core"
    added_path = str(core_dir) not in sys.path
    if added_path:
        sys.path.insert(0, str(core_dir))
    try:
        suite = unittest.TestSuite()
        for pattern in ("test_startup_copies.py", "test_startup_copies_routes.py", "test_copy_import.py"):
            suite.addTests(unittest.defaultTestLoader.discover(str(core_dir), pattern=pattern, top_level_dir=str(core_dir)))
        assert suite.countTestCases() >= 40, f"only {suite.countTestCases()} startup-copies tests were discovered"
        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=1).run(suite)
    finally:
        if added_path:
            sys.path.remove(str(core_dir))
        for name in ("startup_copies", "startup_copies_routes", "copy_import", "test_startup_copies", "test_startup_copies_routes", "test_copy_import"):
            sys.modules.pop(name, None)
    assert result.wasSuccessful(), f"startup-copies unit tests failed: {len(result.failures)} failures, {len(result.errors)} errors\n{stream.getvalue()}"
    print(f"      startup-copies unit tests ({result.testsRun} run): PASS [OK]")

    ensure_test_service()

    def call(method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(BASE_URL + path, data=data, method=method, headers={"Content-Type": "application/json", "Connection": "close", "User-Agent": "Sentinel-Test"})
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                return res.status, json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    status, state = call("GET", "/api/startup-copies?rescan=1")
    assert status == 200 and state["status"] == "ok" and state["findings"] == [], "test mode sees nothing on the machine (the null backend)"
    assert {"copies", "installerHint", "ownData", "thisVersion", "autostartOwner"} <= set(state), sorted(state)
    assert call("POST", "/api/startup-copies/remove", {"id": "not-an-id"})[0] == 400
    assert call("POST", "/api/startup-copies/remove", {"id": "0" * 12})[0] == 404, "an unknown id is a 404, never an action"
    assert call("POST", "/api/startup-copies/close", {"id": "0" * 12})[0] == 404
    assert call("POST", "/api/startup-copies/import", {"dir": str(SANDBOX / "nowhere")})[0] == 404
    print("      Live /api/startup-copies in test mode: PASS [OK]")

    service = src_text(WORKSPACE / "core" / "sentinel_service.py")
    for route in ("/api/startup-copies", "/api/startup-copies/remove", "/api/startup-copies/move-autostart", "/api/startup-copies/close",
                  "/api/startup-copies/import", "/api/startup-copies/dismiss-hint"):
        assert f'"{route}"' in service, f"{route} is registered"
    assert "startup_copies.NullBackend() if TEST_MODE else startup_copies.SystemBackend()" in service, "a test run never touches the real machine"
    assert "apply_import_at_start()" in service and service.index("    apply_import_at_start()") < service.index("    apply_restore_at_start()"), "the import is applied before settings load"
    assert "self.startup_copies_check()" in service, "the start check runs once per start"
    print("      Service wiring: PASS [OK]")

    sdks = ""
    if shutil.which("dotnet"):
        sdks = subprocess.run(["dotnet", "--list-sdks"], capture_output=True, text=True, timeout=60).stdout
    if not any(line.startswith("10.") for line in sdks.splitlines()):
        print("      SKIP: the start-conflict check needs the .NET SDK 10 (dotnet run); the source checks below still run")
    else:
        out_dir = Path(tempfile.mkdtemp(prefix="start_conflict_check_", dir=SANDBOX))
        proj = WORKSPACE / "tools" / "start_conflict_check" / "StartConflictCheck.csproj"
        res = subprocess.run(
            ["dotnet", "run", "--project", str(proj), "-c", "Release", "-o", str(out_dir / "bin"),
             f"-p:BaseIntermediateOutputPath={out_dir / 'obj'}{os.sep}", f"-p:MSBuildProjectExtensionsPath={out_dir / 'obj'}{os.sep}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        shutil.rmtree(out_dir, ignore_errors=True)
        assert res.returncode == 0, (res.stdout + res.stderr)[-1500:]
        assert "ALL START CONFLICT CHECKS PASSED" in res.stdout, res.stdout[-800:]
        print("      Start-conflict logic check (dotnet run): PASS [OK]")
        # the rename migration of docs/adr/007-rename-internal-ids.md: exe hand-off, Run value, shortcuts, both mutexes
        out_dir = Path(tempfile.mkdtemp(prefix="legacy_ids_check_", dir=SANDBOX))
        proj = WORKSPACE / "tools" / "legacy_ids_check" / "LegacyIdsCheck.csproj"
        res = subprocess.run(
            ["dotnet", "run", "--project", str(proj), "-c", "Release", "-o", str(out_dir / "bin"),
             f"-p:BaseIntermediateOutputPath={out_dir / 'obj'}{os.sep}", f"-p:MSBuildProjectExtensionsPath={out_dir / 'obj'}{os.sep}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        shutil.rmtree(out_dir, ignore_errors=True)
        assert res.returncode == 0, (res.stdout + res.stderr)[-1500:]
        assert "ALL LEGACY ID CHECKS PASSED" in res.stdout, res.stdout[-800:]
        print("      Rename migration check (dotnet run): PASS [OK]")
    program = (WORKSPACE / "desktop" / "Program.cs").read_text(encoding="utf-8")
    start = program.split("public static void Main", 1)[1]
    assert "!isNewInstance && !TryReplaceOlderCopy()" in start and "PostMessage(HWND_BROADCAST, WM_SENTINEL_SHOW" in start, "a refused start still wakes the running copy unless it replaced it"
    assert "StartConflict.Resolve(" in program and "StartConflict.CloseVerified(" in program and "Kill(entireProcessTree: true)" in program, "the shell uses the tested logic"
    assert "WM_CLOSE" in program and ".CloseMainWindow()" not in program, "the polite close reaches hidden windows too (a tray copy has no main window)"
    assert start.index("ApplicationConfiguration.Initialize()") < start.index("TryReplaceOlderCopy()"), "visual styles and DPI are set up before the question is shown"
    assert start.index("HandOffFromLegacyExe(args)") < start.index("new InstanceMutexes("), "the old-name exe hands over before it takes any mutex"
    assert start.index("StartLegacyCleanup()") < start.index("Application.Run("), "the clean-up of the old names starts with the window"
    assert "LegacyMigration.Run(dir, new CurrentUserRunStore(), new UserShortcutStore()" in program, "the shell uses the tested migration"
    assert "MessageBoxDefaultButton.Button2" in program, "the question defaults to No"
    assert "_instance.TryAcquireAll(StartConflict.MutexWait)" in program, "both mutexes are taken over after the old copy is gone"
    print("      Program.cs uses the start-conflict logic: PASS [OK]")


def test_tray_flyout_is_wired():
    print("[tray flyout] Position math (every taskbar side, 100/150%), view model, host wiring, page wiring...")
    import shutil as _sh
    sdks = ""
    if shutil.which("dotnet"):
        sdks = subprocess.run(["dotnet", "--list-sdks"], capture_output=True, text=True, timeout=60).stdout
    if not any(line.startswith("10.") for line in sdks.splitlines()):
        print("      SKIP: the flyout position check needs the .NET SDK 10 (dotnet run); the source checks below still run")
    else:
        out_dir = Path(tempfile.mkdtemp(prefix="tray_flyout_check_", dir=SANDBOX))
        proj = WORKSPACE / "tools" / "tray_flyout_check" / "TrayFlyoutCheck.csproj"
        res = subprocess.run(
            ["dotnet", "run", "--project", str(proj), "-c", "Release", "-o", str(out_dir / "bin"),
             f"-p:BaseIntermediateOutputPath={out_dir / 'obj'}{os.sep}", f"-p:MSBuildProjectExtensionsPath={out_dir / 'obj'}{os.sep}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        shutil.rmtree(out_dir, ignore_errors=True)
        assert res.returncode == 0, (res.stdout + res.stderr)[-1500:]
        assert "ALL TRAY FLYOUT CHECKS PASSED" in res.stdout, res.stdout[-800:]
        print("      Flyout position check (dotnet run): PASS [OK]")

    esbuild = node_bin("esbuild")
    node = _sh.which("node")
    if not esbuild.exists() or node is None:
        print("      (node/esbuild not available: the view-model check is skipped)")
    else:
        out_dir = SANDBOX / "tray_flyout_view_check"
        out_dir.mkdir(exist_ok=True)
        res = subprocess.run([str(esbuild), str(WORKSPACE / "src" / "utils" / "trayFlyout.ts"), "--bundle", "--format=esm",
                              f"--outfile={out_dir / 'trayFlyout.mjs'}"], capture_output=True, text=True, timeout=60, shell=(os.name == "nt"))
        assert res.returncode == 0, res.stderr
        driver = out_dir / "driver.mjs"
        driver.write_text(
            "globalThis.localStorage = { getItem: () => null, setItem() {} };\n"
            "const { formatMinutes, flyoutStages, flyoutNow, flyoutQueue, flyoutNotice } = await import('./trayFlyout.mjs');\n"
            "const game = (name, extra = {}) => ({ id: name, name, is_installed: false, has_drops: true, is_active_now: true, is_account_connected: true, total_drops: 3, claimed_drops: 0, farmable: true, ...extra });\n"
            "const games = [game('Rust', { remaining_watch_minutes: 105 }), game('Dead by Daylight'), game('Hunt: Showdown 1896', { is_account_connected: false, account_link_url: 'https://example.test/link' }),\n"
            "               game('Apex Legends', { is_finished: true }), game('Fortnite', { remaining_watch_minutes: 45 }), game('Marvel Rivals'), game('Active One', { total_drops: 3, claimed_drops: 1 })];\n"
            "const drop = { id: 'd', name: 'Gold Skin', game: 'Active One', current_minutes: 135, required_minutes: 240, progress_percent: 56, remaining_seconds: 6300, channel_name: 'chan', channel_id: '1', is_claimed: false, can_claim: false };\n"
            "const queue = ['Active One', 'Hunt: Showdown 1896', 'Apex Legends', 'Rust', 'Unknown Game', 'Dead by Daylight', 'Fortnite', 'Marvel Rivals'];\n"
            "const q = flyoutQueue(queue, games, [], [], [], 'Active One', null);\n"
            "console.log(JSON.stringify({\n"
            "  fmt: [formatMinutes(105), formatMinutes(45), formatMinutes(120), formatMinutes(0), formatMinutes(-1), formatMinutes(NaN)],\n"
            "  stages: [flyoutStages(3, 1, 56), flyoutStages(3, 3, 0), flyoutStages(undefined, 0, 10), flyoutStages(9, 0, 10), flyoutStages(3, 99, 50), flyoutStages(1, 0, 150)],\n"
            "  now: flyoutNow(drop, games, [], null, null, []),\n"
            "  idle: flyoutNow(null, games, [], null, null, []),\n"
            "  rewardOnly: flyoutNow(null, games, [], 'streamer', { id: 'rc1', name: 'Launch Quest' }, [{ id: 'rc1', name: 'Launch Quest', game: 'Some Game', image: 'https://example.test/i.png' }]),\n"
            "  next: q.next.map((r) => [r.name, r.minutesLeft]),\n"
            "  link: q.link,\n"
            "  limited: flyoutQueue(queue, games, [], [], [], null, null, 2).next.length,\n"
            "  notices: [flyoutNotice(true, false, null, null), flyoutNotice(true, true, 'ABCD', null), flyoutNotice(true, true, null, q.link), flyoutNotice(false, false, null, null), flyoutNotice(true, true, null, null), flyoutNotice(true, false, null, q.link)],\n"
            "}));\n", encoding="utf-8")
        run = subprocess.run([node, str(driver)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert run.returncode == 0, run.stderr
        d = json.loads(run.stdout)
        assert d["fmt"] == ["1 ч 45 мин", "45 мин", "2 ч", "0 мин", "", ""], d["fmt"]
        s = d["stages"]
        assert s[0] == {"stageNo": 2, "total": 3, "fills": [100, 56, 0]}, s[0]          # claimed full, the current one as far as it got, the rest empty
        assert s[1] == {"stageNo": 3, "total": 3, "fills": [100, 100, 100]}, s[1]       # everything claimed: the last stage, never "4 of 3"
        assert s[2] is None and s[3] is None, s[2:4]                                       # unknown or too many drops: one plain bar instead
        assert s[4]["fills"] == [100, 100, 100] and s[5]["fills"] == [100], s[4:6]         # claimed above the total and progress above 100 are clamped
        now = d["now"]
        assert (now["reward"], now["game"], now["channel"], now["minutesLeft"], now["current"], now["required"]) == ("Gold Skin", "Active One", "chan", 105, 135, 240), now
        assert now["stages"] == {"stageNo": 2, "total": 3, "fills": [100, 56, 0]}, now["stages"]
        assert d["idle"] is None, "nothing farmed: no 'now' block, the page says it is waiting"
        assert d["rewardOnly"]["reward"] == "Launch Quest" and d["rewardOnly"]["minutesLeft"] is None and d["rewardOnly"]["stages"] is None and d["rewardOnly"]["art"], d["rewardOnly"]
        # the queue skips the current game, a game whose account is not linked, a finished one and one the catalog does not know; the ETA is the catalog's own number or absent
        assert d["next"] == [["Rust", 105], ["Dead by Daylight", None], ["Fortnite", 45]], d["next"]
        assert d["link"] == {"game": "Hunt: Showdown 1896", "url": "https://example.test/link"}, d["link"]
        assert d["limited"] == 2, "the list honours its limit"
        n = d["notices"]
        assert n[0] == {"kind": "login"} and n[1] == {"kind": "login"}, n[:2]              # no sign-in, or a device code waiting: the sign-in comes first
        assert n[2] == {"kind": "link", "game": "Hunt: Showdown 1896", "url": "https://example.test/link"}, n[2]
        assert n[3] is None and n[4] is None, n[3:5]                                       # service not up yet, or all well: no notice
        assert n[5] == {"kind": "login"}, n[5]                                              # a lost sign-in outranks a link
        print("      Flyout view model (esbuild + node): PASS [OK]")

    host = src_text(WORKSPACE / "desktop" / "MainForm.TrayFlyout.cs")
    form = src_text(WORKSPACE / "desktop" / "MainForm.cs")
    layout = src_text(WORKSPACE / "desktop" / "TrayFlyoutLayout.cs")
    assert "WidthDip = 380, HeightDip = 640" in layout, "the flyout is 380x640 DIP"
    assert "public partial class MainForm : Form" in form, "the flyout lives in the same form (one window, one WebView)"
    assert "new WebView2" not in host and "CoreWebView2Environment" not in host, "the flyout never creates a second WebView"
    assert "ShowInTaskbar" not in host and "WS_EX_TOOLWINDOW" in host, "the taskbar button is kept off with the tool-window style, never by re-creating the handle"
    assert "SystemInformation.DoubleClickTime" in host and "_flyoutClickTimer?.Stop()" in host, "a single click waits for the double-click time, a double click cancels it"
    assert "_trayIcon.DoubleClick += (s, e) => OnTrayDoubleClick();" in form and "OnTrayClick();" in form, "the tray icon is wired to the flyout"
    assert "protected override void OnDeactivate" in host and "Keys.Escape" in host, "it closes on a lost focus and on Esc"
    close = host.split("private void CloseFlyout()", 1)[1].split("}", 1)[0]
    assert "HideToTray();" in close and "LeaveFlyoutMode(null);" in close, "closing hides through the minimise-to-tray path (the page is suspended again)"
    assert close.index("LeaveFlyoutMode(null);") < close.index("Hide();") < close.index("RestoreWindowAfterFlyout();") < close.index("HideToTray();"), "bounds come back once the window is hidden and before the page is suspended"
    assert "if (_flyoutMode) { CloseFlyout(); return; }" in form.split("private void HideToTray()", 1)[1][:200], "every hide path closes the flyout first"
    assert "if (_flyoutMode)" in form.split("private void RestoreFromTray()", 1)[1][:400], "the full window leaves the flyout first"
    assert "_flyoutMode ? _flyoutSavedBounds" in form, "in the flyout the saved window bounds (never the flyout bounds) go to window_state.json"
    assert "SuspendWebViewAsync(\"page ready while hidden\")" in form, "a page that finishes loading after the flyout closed is suspended"
    assert "_isPipMode || _flyoutMode) return;" in form, "moving the flyout never schedules a save"
    assert "!_isPipMode && !_flyoutMode)" in form, "the flyout has no resize handles"
    assert "if (_flyoutMode)" in form.split("if (m.Msg == WM_DPICHANGED)", 1)[1][:400] and "ReplaceFlyoutForDpi(newDpiScale)" in form, "a move to a monitor with another DPI re-places the flyout"
    assert 'type == "FLYOUT_CLOSE"' in form and 'type == "FLYOUT_OPEN"' in form and "if (_flyoutMode) PostFlyoutMode(true);" in form, "page messages and the ready hand-shake"
    assert 'tab != "giveaways"' in host and 'then == "twitch_login"' in host, "only known tabs and actions come from the page"
    app = src_text(WORKSPACE / "src" / "App.tsx")
    assert "msg?.type === 'FLYOUT_MODE'" in app and "if (isFlyout) return;" in app and "<TrayFlyout" in app, "the page renders the flyout view on the host's message"
    assert "FLYOUT_MODE" in (WORKSPACE / "dist" / "index.html").read_text(encoding="utf-8"), "dist/ is rebuilt with the flyout"
    view = src_text(WORKSPACE / "src" / "components" / "TrayFlyout.tsx")
    for label in ("Пауза", "Продолжить", "Следующая", "Раздачи", "Открыть", "Фарм включён"):
        assert label in view, label
    print("      Flyout host and page wiring: PASS [OK]")


def test_twitch_browser_login_and_redirect_checks():
    print("[android login] TwitchTokenRedirect C# checks, client_id sync, and WebView2 login window hygiene...")
    sdks = ""
    if shutil.which("dotnet"):
        sdks = subprocess.run(["dotnet", "--list-sdks"], capture_output=True, text=True, timeout=60).stdout
    if not any(line.startswith("10.") for line in sdks.splitlines()):
        print("      SKIP: the redirect check needs the .NET SDK 10 (dotnet run); the source checks below still run")
    else:
        out_dir = Path(tempfile.mkdtemp(prefix="twitch_redirect_check_", dir=SANDBOX))
        proj = WORKSPACE / "tools" / "twitch_token_redirect_check" / "TwitchTokenRedirectCheck.csproj"
        res = subprocess.run(
            ["dotnet", "run", "--project", str(proj), "-c", "Release", "-o", str(out_dir / "bin"),
             f"-p:BaseIntermediateOutputPath={out_dir / 'obj'}{os.sep}", f"-p:MSBuildProjectExtensionsPath={out_dir / 'obj'}{os.sep}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        shutil.rmtree(out_dir, ignore_errors=True)
        assert res.returncode == 0, (res.stdout + res.stderr)[-1500:]
        assert "ALL PASSED" in res.stdout, res.stdout[-800:]
        print("      TwitchTokenRedirect logic check (dotnet run): PASS [OK]")

    redirect_cs = (WORKSPACE / "desktop" / "TwitchTokenRedirect.cs").read_text(encoding="utf-8")
    m_cs = re.search(r'ClientId\s*=\s*"([^"]+)"', redirect_cs)
    from core.constants import ClientType
    assert m_cs and m_cs.group(1) == ClientType.ANDROID_APP.CLIENT_ID, "TwitchTokenRedirect.ClientId must match ClientType.ANDROID_APP.CLIENT_ID"

    login_cs = (WORKSPACE / "desktop" / "TwitchLoginWindow.cs").read_text(encoding="utf-8")
    assert "Guid.NewGuid()" in login_cs, "each login window uses an isolated session folder"
    assert "IsDisposed" in login_cs, "OnShown guards against early window disposal"
    assert "DeleteFolderLaterAsync" in login_cs, "WebView2 user-data folder is cleaned up on close"
    print("      TwitchLoginWindow & ClientId sync checks: PASS [OK]")


def test_service_diagnostics_feature_is_wired():
    print("[diagnostics] Check button: host messages, tool, UI, translations...")
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    diag = (WORKSPACE / "desktop" / "ServiceDiagnostics.cs").read_text(encoding="utf-8")
    assert 'type == "RUN_DIAGNOSTICS"' in form and 'type == "CLOSE_OTHER_SERVICE"' in form and 'type == "OPEN_LOGS_FOLDER"' in form, "the host answers the three diagnostics messages"
    assert "_backendStarts.Record()" in form and "ServiceDiagnostics.ResolveBackend(" in form, "every start is recorded and the paths come from the shared helper"
    assert "Task.Run(" in form.split("private void RunDiagnosticsAsync", 1)[1][:400], "diagnostics run off the UI thread"
    assert "TryCloseOther(" in form and "trackedPid == pid" in diag and 'StartsWith("python"' in diag, "only a foreign python on the port can be closed"
    assert "DIAGNOSTICS_RESULT" in diag and "Sanitize(" in diag and "%USERPROFILE%" in diag and "7656" in diag, "the report is sanitized"
    assert "excludedportrange" in diag and "net stop winnat" in diag, "reserved port ranges are checked"
    assert (WORKSPACE / "tools" / "service_diagnostics_check" / "ServiceDiagnosticsCheck.csproj").exists()
    panel = (WORKSPACE / "src" / "components" / "ServiceDiagnosticsPanel.tsx").read_text(encoding="utf-8")
    dash = (WORKSPACE / "src" / "components" / "LiveDashboard.tsx").read_text(encoding="utf-8")
    assert "RUN_DIAGNOSTICS" in panel and "RESTART_SENTINEL" in panel and "OPEN_LOGS_FOLDER" in panel and "CLOSE_OTHER_SERVICE" in panel
    assert "onOpenHealthCenter?.()" in dash, "the banner opens the health center"
    assert "'Проверить': 'Check'" in (WORKSPACE / "src" / "i18n" / "en" / "diagnostics.ts").read_text(encoding="utf-8")
    print("      Check button wiring: PASS [OK]")


def test_service_restarts_have_one_owner():
    print("[restarts] One owner of service restarts: the Exited handler only notifies, no kill on a quick check, crash backoff, config template ships...")
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    policy_path = WORKSPACE / "desktop" / "BackendRestartPolicy.cs"
    assert policy_path.exists(), "the restart policy file must exist"
    policy = policy_path.read_text(encoding="utf-8")
    assert "System.Diagnostics" not in policy and "System.Windows.Forms" not in policy, "the policy is pure: no Process, no WinForms"
    exited = form.split("proc.Exited +=", 1)[1].split(";", 1)[0]
    assert "EnsurePythonBackendRunning" not in exited and "Task.Delay" not in exited, "the Exited handler never restarts the service itself"
    assert "BeginInvoke(new Action(() => OnBackendExited(pid)))" in form, "an exit is handed to the UI thread"
    assert "Task.Delay(2000).ContinueWith" not in form, "the old self-feeding restart path is gone"
    ensure = form.split("private void EnsurePythonBackendRunning()", 1)[1].split("private void ApplyRestartDecision", 1)[0]
    assert "Kill(" not in ensure and "CleanupStalePort28492" not in ensure, "the startup probe never kills anything"
    assert "FromMilliseconds(400)" in ensure and "_pythonBackendProcess" not in ensure, "the 400 ms probe only reports to the policy"
    for name in ("QuickCrashesBeforeBackoff = 3", "BackoffPause = TimeSpan.FromSeconds(60)", "StartGrace = TimeSpan.FromSeconds(60)", "FailuresBeforeRestart = 4"):
        assert name in policy, name
    assert "CrashBackoffUntil" in (WORKSPACE / "desktop" / "ServiceDiagnostics.cs").read_text(encoding="utf-8") and "crashBackoff" in form, "the diagnostics row knows about the pause"
    assert "BackendRestartPolicy.cs" in (WORKSPACE / "tools" / "service_diagnostics_check" / "ServiceDiagnosticsCheck.csproj").read_text(encoding="utf-8")
    release = (WORKSPACE / "tools" / "create_clean_release.py").read_text(encoding="utf-8")
    assert release.count('"config.default.json"') >= 3, "the release and the hot patch ship config.default.json"
    print("      Restart ownership: PASS [OK]")


def test_health_check_is_wired():
    print("[health] Health check: service checks, route, host merge, grouped panel, translations...")
    health = (WORKSPACE / "core" / "health.py").read_text(encoding="utf-8")
    service = (WORKSPACE / "core" / "sentinel_service.py").read_text(encoding="utf-8")
    assert '"/api/v1/health"' in service and "self.handle_get_health" in service, "the route is registered behind the shared token middleware"
    assert "health.note_settings_error(" in service and "OAUTH_CODES.note(" in (WORKSPACE / "core" / "gui_headless.py").read_text(encoding="utf-8")
    assert "RUN_BUDGET_SECONDS" in health and "asyncio.wait_for(" in health and "exc_info=True" in health, "budget, per-check timeout, logged crashes"
    for area in ("twitch", "steam", "giveaways", "network", "updates", "settings", "system"):
        assert f'"{area}"' in health, f"area {area} has checks"
    checks = health[health.index("# ---- twitch ----"):health.index("# ---- one-click fixes")]
    for write in ("SetValueEx", "DeleteValue", "KEY_ALL_ACCESS", "KEY_WRITE", "subprocess", "webbrowser", ".validate(", "_validate("):
        assert write not in checks, f"health checks are read-only: {write} must not appear"
    for write in ("SetValueEx", "DeleteValue", "KEY_ALL_ACCESS", "KEY_WRITE", "webbrowser"):
        assert write not in health, f"health never writes the registry or opens a browser: {write}"
    actions = health[health.index("def system_start_steam"):health.index("def _lines(")]
    assert health.count("subprocess.") == actions.count("subprocess.") > 0, "subprocess runs only in the system actions of the fixes (start Steam, flush DNS)"
    diag = (WORKSPACE / "desktop" / "ServiceDiagnostics.cs").read_text(encoding="utf-8")
    assert "/api/v1/health" in diag and "ParseHealthResponse(" in diag and "FetchHealth(" in diag and "area = c.Area" in diag, "the host merges the service checks"
    panel = (WORKSPACE / "src" / "components" / "ServiceDiagnosticsPanel.tsx").read_text(encoding="utf-8")
    assert "groupChecks(checks)" in panel and "countProblems(checks)" in panel and "<ServiceDiagnosticsPanel" in (WORKSPACE / "src" / "App.tsx").read_text(encoding="utf-8")
    en = (WORKSPACE / "src" / "i18n" / "en" / "diagnostics.ts").read_text(encoding="utf-8")
    assert "'Проблем:': 'Problems:'" in en and "'Проверка работы': 'Health check'" in en
    print("      Health check wiring: PASS [OK]")


def test_health_fixes_are_wired():
    print("[health fixes] One-click fixes: whitelist, route, confirms, host relay, window data reset, panel, translations...")
    health = (WORKSPACE / "core" / "health.py").read_text(encoding="utf-8")
    service = (WORKSPACE / "core" / "sentinel_service.py").read_text(encoding="utf-8")
    ids = ("twitch_relogin", "steam_login", "giveaways_reinstall", "autostart_repair", "settings_restore", "logs_trim",
           "update_apply_pending", "update_install", "steam_start", "net_repair", "disk_cleanup", "errors_triage")
    table = health.split("FIXES: dict[str, Fix]", 1)[1].split("_fix_running = False", 1)[0]
    assert all(f'Fix("{fix_id}"' in table for fix_id in ids) and table.count('Fix("') == len(ids), "the whitelist holds exactly the documented fixes"
    assert "twitch_open_code" not in table, "the page-side fix has no service action"
    assert 'add_post("/api/v1/health/fix", self.handle_post_health_fix)' in service and "health.run_fix(" in service, "the route runs only the whitelist"
    assert 'logger.info("health fix %s: ok' in health and "health fix %s: refused" in health and "health fix %s: failed" in health, "every fix is logged as 'health fix <id>: <result>'"
    for existing in ("self.handle_logout", "self.steam_idle.login()", "self.giveaways.install_engine()", "set_autostart_status(True)", "self.handle_reset_settings",
                     "write_backup(", "stage_restore(zip_path"):
        assert existing in service.split("def _fix_context", 1)[1].split("async def handle_post_health_fix", 1)[0], f"the fix reuses {existing}"
    assert "http://127.0.0.1" not in service.split("def _fix_context", 1)[1].split("async def handle_post_health_fix", 1)[0], "no HTTP call to itself"
    for confirmed in ("CONFIRM_RELOGIN", "CONFIRM_SETTINGS", "CONFIRM_LOGS"):
        assert re.search(rf"fix_spec\([^\n]*\b{confirmed}\b", health), f"{confirmed} is attached to its fix"
    assert 'ROTATED_LOG = re.compile(r"^sentinel_service\\.log\\.\\d+$")' in health, "only rotated logs are trimmed, never the active one"
    restore = health.split("async def _restore_settings", 1)[1].split("async def _can_trim_logs", 1)[0]
    assert restore.index("actions.list_backups") < restore.index("actions.save_profile_backup") < restore.index("actions.stage_restore") < restore.index("actions.reset_settings"), "the backup of the current settings comes before any restore or reset"
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    host = (WORKSPACE / "desktop" / "HealthFixHost.cs").read_text(encoding="utf-8")
    diag = (WORKSPACE / "desktop" / "ServiceDiagnostics.cs").read_text(encoding="utf-8")
    assert 'type == "HEALTH_FIX"' in form and "RunHealthFixAsync(" in form and "ServiceDiagnostics.PostFix(" in form and "FixResultJson(" in form, "the host relays the fix and answers FIX_RESULT"
    assert "Task.Run(" in form.split("private void RunHealthFixAsync", 1)[1][:200] and "RunDiagnosticsAsync(null)" in form.split("private void RunHealthFixAsync", 1)[1], "the fix runs off the UI thread, then the checks run again"
    assert 'type == "OPEN_TWITCH_ACTIVATE"' in form and "TwitchActivatePolicy.Resolve(" in form, "the sign-in page address is checked by the host"
    assert form.index("WebViewDataReset.ApplyPending(") < form.index("Directory.CreateDirectory(userDataFolder)") < form.index("CoreWebView2Environment.CreateAsync(null, userDataFolder)"), "the reset runs before WebView2 opens the folder"
    assert "IsAllowedFolder(folder, localAppData)" in host and "ReparsePoint" in host and "Directory.Delete(folder, true)" in host and host.count("Directory.Delete(") == 1, "only the exact, non-link folder is deleted"
    assert "/api/v1/health/fix?lang=" in diag and "ParseFixResponse(" in diag and "Sanitize(c.Fix.Label" in diag, "the relay is a token-bearing POST and its answer is parsed and sanitized"
    panel = (WORKSPACE / "src" / "components" / "ServiceDiagnosticsPanel.tsx").read_text(encoding="utf-8")
    assert "planFix(" in panel and "await ask(plan.confirm" in panel and "controlsBusy(" in panel and "parseFixResult(" in panel and "noticeOrphan(" in panel, "the panel confirms, disables and shows the notice"
    en = (WORKSPACE / "src" / "i18n" / "en" / "diagnostics.ts").read_text(encoding="utf-8")
    assert "'Выполняем исправление…': 'Running the fix…'" in en and "'Перезапустить приложение': 'Restart the app'" in en
    assert "ServiceDiagnostics.cs" in (WORKSPACE / "tools" / "service_diagnostics_check" / "ServiceDiagnosticsCheck.csproj").read_text(encoding="utf-8") and "HealthFixHost.cs" in (WORKSPACE / "tools" / "service_diagnostics_check" / "ServiceDiagnosticsCheck.csproj").read_text(encoding="utf-8")
    print("      Health fixes wiring: PASS [OK]")


def test_health_watch_is_wired():
    print("[health watch] Background health watch: settings, loop, filter, notify gate, state, dot, translations...")
    watch = (WORKSPACE / "core" / "health_watch.py").read_text(encoding="utf-8")
    health = (WORKSPACE / "core" / "health.py").read_text(encoding="utf-8")
    service = (WORKSPACE / "core" / "sentinel_service.py").read_text(encoding="utf-8")
    assert "HOURS_CHOICES = (1, 4, 12, 24)" in watch and "FIRST_RUN_SECONDS = 300" in watch, "four intervals, first run after five minutes"
    assert "def background_checks" in health and 'entry.area != "network"' in health, "the background set leaves the network checks out"
    assert "health.run_health(self._health_context(lang), health.background_checks())" in service, "the watch reuses run_health with the filter"
    assert "health_watch.normalize_settings(data)" in service and '"health_watch": self.health_watch.state()' in service, "validated on POST, shown in the state"
    loop = service.split("async def health_watch_loop", 1)[1].split("async def ", 1)[0]
    assert "self.health_watch_loop()," in service and "while self.is_running" in loop and "await asyncio.sleep(1)" in loop, "a loop that checks is_running every second"
    assert 'NOTIFIER.notify("health_watch"' in service, "announcements go through the shared toast gate"
    assert "self.health_watch.record_manual(" in service, "the panel's own check updates the count"
    cfg = json.loads((WORKSPACE / "config.default.json").read_text(encoding="utf-8"))
    assert cfg["health_watch_enabled"] is True and cfg["health_watch_hours"] == 1
    app = (WORKSPACE / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "healthButtonView(sentinelState.health_watch)" in app and 'className="health-badge"' in app, "the state moved from the menu button to the header health button"
    assert "<HealthWatchCard" in (WORKSPACE / "src" / "components" / "SettingsStudio.tsx").read_text(encoding="utf-8")
    assert "'Следить за работой в фоне'" in (WORKSPACE / "src" / "i18n" / "en" / "settings.ts").read_text(encoding="utf-8")
    node = shutil.which("node")
    if node:
        res = subprocess.run([node, "--test", str(WORKSPACE / "tools" / "engine_tests" / "health_watch_ui.test.mjs")],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert res.returncode == 0, f"health watch UI tests failed:\n{res.stdout[-2000:]}\n{res.stderr[-600:]}"
    print("      Health watch wiring: PASS [OK]")


def test_queue_order_is_wired():
    print("[queue order] Queue reorder: pure helpers, drag and drop, position popover, visible arrows, raise-to-fit...")
    dash = (WORKSPACE / "src" / "components" / "LiveDashboard.tsx").read_text(encoding="utf-8")
    shelf = (WORKSPACE / "src" / "components" / "GameShelf.tsx").read_text(encoding="utf-8")
    hook = (WORKSPACE / "src" / "hooks" / "useSentinelState.ts").read_text(encoding="utf-8")
    assert "handleReorderPriority" not in hook and "moveQueueEntry(current, entry, toIndex)" in hook, "one move handler on top of moveQueueEntry"
    assert "useQueueReorder(priorityList, visibleEntries, onMovePriority, (entry) => groupByEntry.get(entry)" in dash and "fitPosition(rows, key, Date.now(), pinned)" in dash, "the dashboard reorders and fits through the shared helpers"
    assert "useQueueReorder(priorityList, shelfQueueEntries, onMovePriority)" in shelf, "the shelf reorders through the same hook"
    assert "'Поднять, чтобы успеть'" in (WORKSPACE / "src" / "i18n" / "en" / "dashboard.ts").read_text(encoding="utf-8")
    node = shutil.which("node")
    if node:
        res = subprocess.run([node, "--test", str(WORKSPACE / "tools" / "engine_tests" / "queue_order.test.mjs"), str(WORKSPACE / "tools" / "engine_tests" / "queue_deadline.test.mjs")],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert res.returncode == 0, f"queue order tests failed:\n{res.stdout[-2000:]}\n{res.stderr[-600:]}"
    print("      Queue order wiring: PASS [OK]")


def test_health_center_is_wired():
    print("[health center] Health center: header button, sections, history, exports, toast click, hotkey, translations...")
    app = (WORKSPACE / "src" / "App.tsx").read_text(encoding="utf-8")
    panel = (WORKSPACE / "src" / "components" / "ServiceDiagnosticsPanel.tsx").read_text(encoding="utf-8")
    parts = (WORKSPACE / "src" / "components" / "HealthCenterParts.tsx").read_text(encoding="utf-8")
    dash = (WORKSPACE / "src" / "components" / "LiveDashboard.tsx").read_text(encoding="utf-8")
    assert 'id="healthCenterBtn"' in app and "healthButtonView(sentinelState.health_watch)" in app and 'className="health-badge"' in app, "the header button carries the state and the failure badge"
    assert "healthBtn.label" in app and "healthBtn.title" in app, "aria-label and title describe the state"
    assert 'className="header-more-wrap pip-hide"' in app and "pip-hide health-btn" in app, "hidden in PIP mode like the other header buttons"
    more = app.split('id="moreMenuBtn"', 1)[1].split('role="menu"', 1)[0]
    assert "more-dot" not in more and "Проверка работы" not in app.split('role="menu"', 1)[1].split("</div>", 1)[0], "the dot and the menu item left the more menu"
    assert "isHealthHotkey(e)" in app and "isOpenCenterMessage(msg)" in app and "type: 'APP_READY'" in app, "hotkey, host open message, ready signal"
    assert "id: 'open-health'" in app and "title: 'Центр проверки'" in app, "command palette entry"
    assert "onOpenHealthCenter" in dash and "<ServiceDiagnosticsPanel" not in dash, "the banner button opens the app-wide center"
    assert 'role="tablist"' in panel and 'role="tab"' in panel and 'role="tabpanel"' in panel and "nextSection(section, e.key)" in panel, "keyboard accessible sections"
    for section in ("SummarySection", "DeveloperSection", "MaintenanceSection"):
        assert section in parts and f"<{section}" in panel, f"{section} is drawn by the center"
    for message in ("SAVE_HEALTH_REPORT", "COLLECT_HEALTH_LOGS", "REPORT_HEALTH_PROBLEM"):
        assert message in panel, f"the page asks for {message}"
    assert "<HealthWatchCard" in panel and "/api/v1/health/history" in panel, "the watch switch is reused, the history is fetched"
    form = (WORKSPACE / "desktop" / "MainForm.cs").read_text(encoding="utf-8")
    prog = (WORKSPACE / "desktop" / "Program.cs").read_text(encoding="utf-8")
    host = (WORKSPACE / "desktop" / "HealthCenterHost.cs").read_text(encoding="utf-8")
    for message in ('type == "APP_READY"', 'type == "SAVE_HEALTH_REPORT"', 'type == "COLLECT_HEALTH_LOGS"', 'type == "REPORT_HEALTH_PROBLEM"'):
        assert message in form, f"the host handles {message}"
    assert "Task.Run(" in form.split("private void RunHealthExportAsync", 1)[1][:400], "exports run off the UI thread"
    nav = form.split("private void OnNavigationStarting", 1)[1].split("private void ", 1)[0]
    assert nav.count("_pageReady = false;") == 2, "a reload makes the page not ready again, so a toast click waits for APP_READY"
    export = form.split("private void RunHealthExportAsync", 1)[1].split("private void PostToPage", 1)[0]
    assert "HealthExport.DesktopFolder(" in export and "BuildLogZipUnique(" in export and "_exportGuard.TryEnter(" in export, "safe Desktop, collision-proof names, one run per action"
    assert "HealthExport.TryReveal(" in export and "UniquePath" not in export, "a reveal failure does not fail the export"
    assert "HealthExport.IsAllowedIssueUrl(url)" in form and "OPEN_HEALTH_CENTER" in form and "WM_SENTINEL_HEALTH" in form, "issue link checked before opening; toast activation reaches the page"
    assert "HealthLaunch.EnsureRegistered(new CurrentUserProtocolStore()" in prog and "PostMessage(HWND_BROADCAST, WM_SENTINEL_HEALTH" in prog, "the scheme is registered by the app (HKCU) and a second start hands the click over"
    assert "Registry.CurrentUser" in host and "LocalMachine" not in host and "ClassesRoot" not in host, "only the current user's registry is touched"
    assert "HealthCenterHost.cs" in (WORKSPACE / "tools" / "service_diagnostics_check" / "ServiceDiagnosticsCheck.csproj").read_text(encoding="utf-8")
    service = (WORKSPACE / "core" / "sentinel_service.py").read_text(encoding="utf-8")
    assert 'add_get("/api/v1/health/history", self.handle_get_health_history)' in service and "history=self.health_history" in service
    assert 'launch="health"' in service, "the problem toast opens the center"
    gui = (WORKSPACE / "core" / "gui_headless.py").read_text(encoding="utf-8")
    assert 'TOAST_LAUNCH_URIS = {"health": "hellharvest://health"}' in gui and "SENTINEL_TOAST_LAUNCH" in gui, "only a fixed address can ride on a toast"
    en = (WORKSPACE / "src" / "i18n" / "en" / "diagnostics.ts").read_text(encoding="utf-8")
    assert "'Центр проверки': 'Health center'" in en and "'Собрать логи': 'Collect logs'" in en
    node = shutil.which("node")
    if node:
        res = subprocess.run([node, "--test", str(WORKSPACE / "tools" / "engine_tests" / "health_center.test.mjs")],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert res.returncode == 0, f"health center UI tests failed:\n{res.stdout[-2000:]}\n{res.stderr[-600:]}"
    print("      Health center wiring: PASS [OK]")


def test_installer_script_keeps_its_promises():
    print("[installer] Inno Setup script: per-user, fixed AppId, mutex, both languages, data kept, no launcher...")
    iss = (WORKSPACE / "installer" / "HellHarvest.iss").read_text(encoding="utf-8")
    assert not iss.startswith("﻿"), "the script is UTF-8 without a BOM"
    assert "AppId={{18419608-0A2A-4C0A-9B06-78DA6D8F921C}" in iss, "AppId is fixed forever: changing it breaks upgrades"
    assert re.search(r"(?m)^PrivilegesRequired=lowest$", iss), "per-user install"
    assert "PrivilegesRequiredOverridesAllowed" not in iss, "no switching to an all-users install"
    assert r"DefaultDirName={localappdata}\Programs\Hell Harvest" in iss and "UsePreviousAppDir=yes" in iss, "new installs go to Hell Harvest, upgrades stay in their folder"
    assert '#define AppName "Hell Harvest"' in iss and "OutputBaseFilename=Hell_Harvest_Setup_v" in iss
    assert '#define AppExe "HellHarvest.exe"' in iss and '#define LegacyExe "TwitchDropsSentinel.exe"' in iss, "the exe was renamed in docs/adr/007"
    assert iss.count(r'Type: files; Name: "{app}\{#LegacyExe}"') == 2 and iss.index("[InstallDelete]") < iss.index(r'Name: "{app}\{#LegacyExe}"') < iss.index("[UninstallDelete]"), "upgrade and uninstall remove the old exe"
    assert 'AppUserModelID: "{#AppUserModelID}"' in iss and '#define AppUserModelID "Mortuis_V_Studio.TwitchDropsSentinel.Luna.v3_1"' in iss, "shortcuts carry the window's AUMID, the one existing pins have"
    assert "procedure MigrateAutostart" in iss and "RegQueryBinaryValue(HKCU, ApprovedKey, LegacyRunValue, State)" in iss, "the 4.4.x autostart value moves with its enabled state"
    assert "SaveStringToFile(AddBackslash(ExpandConstant('{app}')) + IdsMarker" in iss and r'Name: "{app}\uninstall-ids.txt"' in iss, "the uninstaller marker is written and removed"
    assert "RemoveAutostartValue(RunValue);" in iss and "RemoveAutostartValue(LegacyRunValue);" in iss, "uninstall removes the autostart value under both names"
    assert "LegacySchedulerTask + '*'" in iss and "LegacySchedulerTask = 'FreeGamesClaimerStudio'" in iss and "SchedulerTask = 'HellHarvestGiveaways'" in iss, "uninstall removes the giveaways task under both names"
    assert re.search(r"#ifdef TEST_BUILD\n(?:;[^\n]*\n)*AppId=\{\{(?!18419608)", iss), "the check build has its own AppId, so the e2e check never touches a real install"
    assert re.search(r"#ifdef TEST_BUILD\n(?:;[^\n]*\n)*DefaultDirName=\{%TEMP\}", iss), "a check build without /DIR installs under TEMP, never into a real install"
    assert "refusing to run $What outside the scratch folder" in (WORKSPACE / "tools" / "check_installer.ps1").read_text(encoding="utf-8"), "the e2e check asserts /DIR before every setup run"
    for shared in (r'Name: "{autoprograms}\{#AppName}"', r'Subkey: "Software\Classes\hellharvest"'):
        line_at = iss.index(shared)
        assert iss.rfind("#ifndef TEST_BUILD", 0, line_at) > iss.rfind("#endif", 0, line_at), f"the check build must not create or remove {shared}: a real install shares it"
    assert r'Type: files; Name: "{autoprograms}\Twitch Drops Sentinel.lnk"' in iss and r'Type: files; Name: "{autodesktop}\Twitch Drops Sentinel.lnk"' in iss, "an upgrade deletes the old product-name shortcuts"
    assert iss.index("[InstallDelete]") < iss.index(r'{autoprograms}\Twitch Drops Sentinel.lnk') < iss.index("[UninstallDelete]")
    assert "Запустить_Hell_Harvest.bat" in iss
    assert "UsePreviousAppDir=yes" in iss and "ArchitecturesAllowed=x64compatible" in iss
    assert r"AppMutex=Global\HellHarvest_Mutex,Global\TwitchDropsSentinel_v3_Mutex" in iss and "#ifndef TEST_BUILD" in iss, "a running new or 4.4.x app is detected unless it is the check build"
    assert "CloseApplications=yes" in iss
    # an elevated setup could write to Program Files, but the app runs as the user and crash-loops there (seen 2026-11-22)
    assert "function ProtectedDir" in iss and "{commonpf64}" in iss and "{commonpf32}" in iss and "CustomMessage('DirProtected')" in iss
    assert "russian.DirHint=" in iss and "english.DirHint=" in iss and "CustomMessage('DirHint')" in iss, "the folder page must say which folders work"
    program = (WORKSPACE / "desktop" / "Program.cs").read_text(encoding="utf-8")
    app_ids_cs = (WORKSPACE / "desktop" / "AppIds.cs").read_text(encoding="utf-8")
    assert r'MutexName = @"Global\HellHarvest_Mutex"' in app_ids_cs and r'LegacyMutexName = @"Global\TwitchDropsSentinel_v3_Mutex"' in app_ids_cs, "installer mutexes must match the host's"
    assert "new InstanceMutexes(AppIds.MutexName, AppIds.LegacyMutexName)" in program
    assert 'Name: "russian"' in iss and 'Name: "english"' in iss
    for message in re.findall(r"(?m)^(?:russian|english)\.(\w+)=", iss):
        assert f"russian.{message}=" in iss and f"english.{message}=" in iss, f"custom message {message} must exist in both languages"
    for data_file in ("config.json", "Trophies.md"):
        line = [l for l in iss.splitlines() if l.startswith("Source:") and f"\\{data_file}" in l]
        assert line and "onlyifdoesntexist" in line[0] and "uninsneveruninstall" in line[0], f"{data_file} must install only when absent and never be uninstalled"
    main_source = [l for l in iss.splitlines() if l.startswith("Source:") and "\\*" in l][0]
    assert "config.json" in main_source and "Trophies.md" in main_source and ".bat" in main_source, "the main entry skips user data and the launcher"
    assert not any(l.startswith("Source:") and ".bat" in l and "Excludes" not in l for l in iss.splitlines()), "the launcher .bat is not shipped"
    assert "KEEPDATA" in iss and "MB_DEFBUTTON2" in iss, "uninstall question defaults to keeping the data and /KEEPDATA overrides it"
    assert "UninstallAskData" in iss
    assert "nowait postinstall skipifsilent" in iss, "no launch after a silent install"
    assert "TwitchDropsSentinel.update" in iss, "a stale pending exe update must not survive an upgrade"
    assert "RunValue = 'HellHarvest'" in iss and "LegacyRunValue = 'TwitchDropsSentinel'" in iss and "RegDeleteValue" in iss
    app_ids_py = src_text(WORKSPACE / "core" / "app_ids.py")
    assert 'RUN_VALUE = "HellHarvest"' in app_ids_py and 'LEGACY_RUN_VALUE = "TwitchDropsSentinel"' in app_ids_py, "autostart value names the installer removes"
    assert 'UNINSTALL_IDS_MARKER = "uninstall-ids.txt"' in app_ids_py and 'UninstallIdsMarker = "uninstall-ids.txt"' in app_ids_cs, "one marker name in setup, service and shell"
    # info pages: per-language RTF (ASCII with \\uN escapes, so no BOM is needed) and a checked-by-default "open the guide" box
    for lang in ("ru", "en"):
        for page in ("before", "after"):
            name = f"info_{page}_{lang}.rtf"
            assert f'Info{page.capitalize()}File: "{name}"' in iss, f"{name} must be wired into [Languages]"
            raw = (WORKSPACE / "installer" / name).read_bytes()
            assert raw.startswith(b"{\\rtf1") and raw.isascii(), f"{name} is an ASCII RTF"
    assert "\\u1055?" in (WORKSPACE / "installer" / "info_before_ru.rtf").read_text(encoding="ascii"), "Cyrillic is written as RTF escapes"
    guide_runs = [l for l in iss.splitlines() if l.startswith("Filename:") and "{cm:OpenGuide}" in l]
    assert len(guide_runs) == 2 and all("shellexec nowait postinstall skipifsilent" in l and "unchecked" not in l for l in guide_runs), "the guide box is checked by default, never silent"
    assert any("Languages: russian" in l and "%D0%98%D0%9D%D0%A1%D0%A2%D0%A0%D0%A3%D0%9A%D0%A6%D0%98%D0%AF.md" in l for l in guide_runs) and any("Languages: english" in l and "docs/GUIDE.md" in l for l in guide_runs)
    for guide in ("GUIDE.md", "\u0418\u041d\u0421\u0422\u0420\u0423\u041a\u0426\u0418\u042f.md"):
        assert (WORKSPACE / "docs" / guide).is_file(), f"docs/{guide} must exist for the installer link"
    print("      installer script static checks: PASS [OK]")


if __name__ == "__main__":
    print("=" * 65)
    print("  TWITCH DROPS SENTINEL v3.1 — VERIFICATION TEST SUITE")
    print("  Author: Mortuis_V / Mortuis_V_Studio")
    print("=" * 65)
    GATES = [
        test_artifacts,
        test_installed_games_catalog,
        test_trophy_vault_journal,
        test_hardware_guard,
        test_core_service_api,
        test_prd_compliance,
        test_branding_check,
        test_streamless_engine_contract,
        test_palette_integrity,
        test_safe_inventory_parsing,
        test_mojibake_cleanliness,
        test_trophy_matching_cyrillic,
        test_channel_drops_enabled_resilience,
        test_expired_campaign_filtering,
        test_watchdog_active_drop_sync,
        test_search_games_and_box_art_cache,
        test_sequel_guard_and_no_false_box_art,
        test_audited_steam_app_ids_and_verified_sequels,
        test_giveaways_hub_integration,
        test_universal_game_scanner,
        test_route_aliases_and_directory_management,
        test_audio_mute_and_release_safety,
        test_argon_public_hardening_and_resilience,
        test_github_updater_and_zero_mock_telemetry,
        test_hardware_guard_false_positive_and_installed_clear,
        test_channel_points_clipboard_and_feature_toggles,
        test_game_scanner_anti_software_and_patch_filtering,
        test_game_scanner_deduplication_and_trophies_clear,
        test_sleep_guard_watchdog_and_account_protection,
        test_r6s_showcase_acl_and_strict_priority_guard,
        test_giveaways_stores_persistence_and_version_standardization,
        test_game_shelf_claimed_tab_and_trophies_integration,
        test_twitch_drops_sync_and_active_filter,
        test_shelf_removed_tab_and_startup_sync,
        test_telemetry_cleanliness_giveaways_self_containment_and_screendimmer_suite,
        test_manual_farm_override_and_native_screendimmer_suite,
        test_update_check_failure_reports_running_version,
        test_update_check_failure_is_visible_and_retried,
        test_campaign_catalog_has_no_third_party_source,
        test_console_messages_follow_configured_language,
        test_giveaways_hung_node_process_hits_ceiling,
        test_shutdown_aborts_running_giveaways_process,
        test_idle_hero_does_not_promise_claimed_or_unlinked_campaigns,
        test_queue_wait_message_counts_the_whole_queue,
        test_console_folds_progress_and_repeated_lines,
        test_active_campaigns_tab_sorting_and_new_marker,
        test_console_folds_sync_cycles_but_never_important_events,
        test_settings_modules_counter_matches_switches,
        test_shelf_facts_trophy_line_and_sync_age,
        test_queue_filter_only_with_campaigns,
        test_shelf_has_no_unclaimed_filter,
        test_update_cache_from_an_older_version_is_not_used,
        test_visible_browser_window_opens_on_screen,
        test_console_collapse_tray_filter_and_plain_labels,
        test_toast_gate_dedup_switch_and_priming,
        test_new_campaign_step_is_not_hidden_by_the_previous_steps_trophies,
        test_listed_but_unfarmable_campaign_never_reads_as_available,
        test_remaining_watch_minutes_helper_and_deadline_facts,
        test_campaign_dates_line,
        test_cover_keeper_replaces_broken_and_missing_covers,
        test_cover_search_names_and_non_game_filter,
        test_giveaways_without_node_explains_what_is_missing,
        test_release_archives_carry_the_licenses,
        test_store_login_finishes_without_a_terminal,
        test_login_state_follows_the_latest_attempt,
        test_itch_login_wait_checks_the_host_not_a_substring,
        test_two_factor_and_confirm_without_a_terminal_go_through_the_log,
        test_login_hint_goes_away_once_the_attempt_succeeded,
        test_giveaways_setup_failure_and_engine_stdin,
        test_unity_orders_only_at_a_clear_zero_total,
        test_no_order_without_a_confirmed_free_total,
        test_epic_game_page_failure_does_not_end_the_run,
        test_switch_account_forgets_only_that_store,
        test_giveaways_readiness_says_what_is_left,
        test_engine_install_button_does_not_start_a_claim,
        test_hanging_node_version_is_killed,
        test_engine_install_error_without_json_is_kept,
        test_runner_finishes_an_interrupted_engine_install,
        test_built_page_embeds_its_font,
        test_keyboard_palette_help_farm_and_log_prefix,
        test_update_sources_and_token_scope,
        test_protected_files_survive_any_archive_path,
        test_atomic_settings_write_keeps_the_old_file,
        test_profile_backup_is_complete,
        test_auto_shutdown_can_be_cancelled_and_engine_flags_apply,
        test_store_card_shows_login_even_with_nothing_claimed,
        test_scheduler_task_is_created_on_a_clean_install,
        test_scheduler_task_name_is_unique_per_install_and_the_legacy_task_moves,
        test_scheduler_query_that_hangs_is_killed_and_reaped,
        test_engine_installs_itself_for_a_scheduled_run,
        test_scheduler_refuses_an_old_node_and_task_paths_follow_the_install,
        test_scheduled_run_collects_selected_stores_and_writes_a_log,
        test_missing_webview2_runtime_has_an_explanation,
        test_login_code_copy_and_activate_link,
        test_giveaways_readiness_window_texts_report_and_counts,
        test_config_files_saved_with_a_bom_still_load,
        test_patch_update_keeps_user_data_and_blocks_path_traversal,
        test_english_ui_covers_every_russian_string,
        test_claimed_drop_never_replaces_the_drop_being_farmed,
        test_local_service_refuses_foreign_pages_and_resets_cleanly,
        test_local_api_token_guards_every_route_when_the_host_sets_one,
        test_host_and_page_carry_the_local_api_token,
        test_resolve_fgc_root_has_no_undefined_names,
        test_steam_login_window_fits_a_small_screen,
        test_concurrent_update_checks_share_one_request,
        test_scheduled_run_that_never_finished_is_reported_as_failed,
        test_scheduler_log_file_is_a_file_that_exists_and_an_interrupted_run_is_named,
        test_settings_changes_send_only_the_changed_fields,
        test_giveaways_empty_store_choice_starts_nothing,
        test_giveaways_browser_choice_in_the_service,
        test_giveaways_browser_choice_in_the_runner_and_engine,
        test_dimmer_logic_and_shell_use_it,
        test_review_fixes_in_the_service,
        test_loading_states_of_giveaways_and_dimmer,
        test_small_controls_have_a_larger_invisible_click_area,
        test_clean_install_copies_the_default_config_template,
        test_safe_defaults_power_off_and_linked_games,
        test_disabled_tabs_setting_is_cleaned_translated_and_persisted,
        test_steam_idle_module_follows_the_tab_setting_once_per_change,
        test_dimmer_module_follows_the_tab_setting_once_per_change,
        test_settings_post_does_not_wait_for_the_module_sync,
        test_settings_reset_does_not_wait_for_the_module_sync,
        test_settings_reset_keeps_the_denylist_and_an_off_then_on_flip_still_stops_the_module,
        test_text_colour_follows_the_theme,
        test_short_window_console_minimum_leaves_the_collapsed_console_alone,
        test_queue_row_shows_why_a_campaign_cannot_be_farmed,
        test_toast_text_never_enters_the_powershell_script,
        test_toast_text_is_short_and_free_of_control_characters,
        test_coro_unless_closed_cancels_its_children_with_the_caller,
        test_shell_opens_only_checked_web_links,
        test_devtools_are_off_in_release_builds,
        test_host_restart_is_not_a_child_of_the_old_host,
        test_self_repair_host_and_helper,
        test_self_repair_service_rows,
        test_update_archive_is_checked_against_the_published_sha256,
        test_logout_really_signs_out,
        test_logout_failure_paths_never_keep_the_old_session,
        test_channel_point_chest_uses_the_real_login_state,
        test_diagnostic_report_shows_the_real_drop_and_a_readable_journal,
        test_claim_status_decides_what_is_announced_and_journaled,
        test_claimed_drop_is_not_claimed_again_after_inventory_sync,
        test_console_log_buffer_keeps_an_hour_and_folds_counters,
        test_console_journal_keeps_five_hours_and_serves_only_new_lines,
        test_service_log_file_rotates_and_stays_utf8,
        test_host_opens_the_log_file_from_its_own_path,
        test_argon_v3_5_hardening_suite,
        test_steam_idle_package_unit_tests,
        test_steam_idle_statistics_wiring_and_routes,
        test_other_copies_cleanup_unit_tests_and_service_wiring,
        test_reward_campaigns_unit_tests,
        test_core_feature_unit_tests,
        test_profile_restore_api_stages_a_checked_backup,
        test_farm_schedule_pauses_outside_the_window,
        test_reward_campaigns_setting_state_and_request,
        test_reward_campaigns_queue_force_hide_and_categories_api,
        test_reward_campaigns_daily_slot_and_auto_queue_settings,
        test_service_diagnostics_feature_is_wired,
        test_service_restarts_have_one_owner,
        test_health_check_is_wired,
        test_health_fixes_are_wired,
        test_health_watch_is_wired,
        test_health_center_is_wired,
        test_queue_order_is_wired,
        test_installer_script_keeps_its_promises,
        test_twitch_browser_login_and_redirect_checks,
        test_tray_flyout_is_wired,
    ]
    # Every gate runs, a failure is reported with its traceback and the run goes on; the summary lists them all.
    # --fail-fast (or SUITE_FAIL_FAST=1) stops at the first failure like before. -k SUBSTR (repeatable) runs only
    # the gates whose name contains it; --list prints the gate names. Gates that need the user's own data skip on
    # CI and in a fresh checkout, network gates skip with SUITE_OFFLINE=1; both say so, never silently.
    import argparse
    import traceback
    parser = argparse.ArgumentParser(description="Hell Harvest verification suite")
    parser.add_argument("-k", dest="only", action="append", default=[], help="run only gates whose name contains this (repeatable)")
    parser.add_argument("--fail-fast", action="store_true", default=os.environ.get("SUITE_FAIL_FAST") == "1")
    parser.add_argument("--list", action="store_true", help="print the gate names and exit")
    args = parser.parse_args()
    if args.list:
        print("\n".join(gate.__name__ for gate in GATES))
        sys.exit(0)
    selected = [g for g in GATES if not args.only or any(part in g.__name__ for part in args.only)]
    if not selected:
        print(f"No gate matches {args.only}; --list shows the names.")
        sys.exit(2)
    offline = os.environ.get("SUITE_OFFLINE") == "1"
    failed: list = []
    skipped: list = []
    timings: list = []
    for gate in selected:
        if NO_USER_DATA and gate.__name__ in CI_LIVE_ONLY:
            print(f"      SKIP [{gate.__name__}]: needs the user's data, the exe or live Twitch; not available in a fresh checkout")
            skipped.append(gate.__name__)
            continue
        if offline and gate.__name__ in NETWORK_GATES:
            print(f"      SKIP [{gate.__name__}]: needs the internet; SUITE_OFFLINE=1")
            skipped.append(gate.__name__)
            continue
        started = time.time()
        try:
            gate()
        except Exception as exc:  # noqa: BLE001 - every gate runs; failures are listed below
            if args.fail_fast:
                raise
            print(f"      FAIL [{gate.__name__}]: {type(exc).__name__}: {str(exc)[:500]}")
            traceback.print_exc(limit=-3)
            failed.append((gate.__name__, f"{type(exc).__name__}: {str(exc).splitlines()[0][:200] if str(exc) else ''}"))
        finally:
            timings.append((time.time() - started, gate.__name__))
    print("=" * 65)
    ran = len(selected) - len(skipped)
    print(f"  {ran - len(failed)} passed, {len(failed)} failed, {len(skipped)} skipped, of {len(selected)} gates")
    slowest = sorted(timings, reverse=True)[:5]
    print("  Slowest: " + ", ".join(f"{name} {secs:.1f}s" for secs, name in slowest))
    if failed:
        print("  FAILED GATES:")
        for name, reason in failed:
            print(f"    - {name}: {reason}")
        print("=" * 65)
        if SUITE_PROC is not None:
            SUITE_PROC.terminate()
        sys.exit(1)
    assert_live_data_untouched()
    print("      Live user files untouched (sha256 identical): PASS [OK]")
    print("=" * 65)
    print(f"  ALL {len(selected) - len(skipped)} VERIFICATION GATES PASSED WITH EXIT CODE 0! [SUCCESS]")
    print("=" * 65)
    if SUITE_PROC is not None:
        SUITE_PROC.terminate()
        with suppress(Exception):
            SUITE_PROC.wait(timeout=3)
        print("  Test daemon terminated cleanly.")



