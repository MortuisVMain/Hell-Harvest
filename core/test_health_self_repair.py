"""4.4.12 self-repair: row steps and step actions, fix done/steps, the new fixes with fakes, the clock check, the background auto loop."""
import asyncio
import dataclasses
import inspect
import os
import time
import types
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import health
from test_health import Fakes, make_ctx, bridge, by_id, item, one, readiness_ctx, run, steam_ctx


@pytest.fixture(autouse=True)
def clean_state():
    health.OAUTH_CODES.clear()
    health.note_settings_error(None)
    health._flight = None
    health._last = None
    health._fix_running = False
    yield
    health._flight = None
    health._last = None
    health._fix_running = False


def _sparse(path, mb):
    with open(path, "wb") as f:
        f.truncate(int(mb * 1024 * 1024))


def _age(path, days=0.0, seconds=0.0):
    stamp = time.time() - days * 86400 - seconds
    os.utime(path, (stamp, stamp))


class Extra:
    """Recorders for the actions added in 4.4.12."""

    def __init__(self, update=(True, "ok"), steam=True, dns_error=None):
        self.calls, self.update, self.steam, self.dns_error = [], update, steam, dns_error

    async def apply_update(self):
        self.calls.append("apply_update")
        return self.update

    def start_steam(self):
        self.calls.append("start_steam")
        return self.steam

    def flush_dns(self):
        self.calls.append("flush_dns")
        if self.dns_error:
            raise health.FixFailed(self.dns_error)
        return "Flushed"


def fctx(tmp_path, extra=None, claim_dirs=(), engine=None, auto=False, **over):
    extra = extra or Extra()
    base = Fakes(tmp_path).actions()
    actions = dataclasses.replace(base, apply_update=extra.apply_update, start_steam=extra.start_steam, flush_dns=extra.flush_dns)
    ctx = health.FixContext(health=make_ctx(tmp_path, **over), actions=actions, claim_log_dirs=lambda: list(claim_dirs),
                            engine_root=lambda: engine, auto=auto)
    return ctx, extra


# ---- row shape ----

def test_row_steps_are_capped_trimmed_and_sanitized_and_absent_when_empty():
    steps = [f"Шаг {i}" for i in range(12)] + ["  "]
    r = health.row("x", "system", "warn", "t", steps=steps)
    assert len(r["steps"]) == 8 and r["steps"][0] == "Шаг 0"
    assert "steps" not in health.row("x", "system", "ok", "t") and "stepActions" not in health.row("x", "system", "ok", "t", steps=[" "])
    leaked = health.row("x", "system", "warn", "t", steps=["Authorization: Bearer abc.def"])["steps"][0]
    assert "abc.def" not in leaked


def test_row_step_actions_keep_only_the_types_the_host_knows():
    actions = [{"label": "ok", "type": "open_logs_folder"}, {"label": "bad", "type": "run_calc"}, {"label": "x"}, "string",
               {"label": "p", "type": "open_proxy_settings"}]
    r = health.row("x", "system", "warn", "t", step_actions=actions)
    assert r["stepActions"] == [{"label": "ok", "type": "open_logs_folder"}, {"label": "p", "type": "open_proxy_settings"}]
    assert "stepActions" not in health.row("x", "system", "warn", "t", step_actions=[{"label": "bad", "type": "calc"}])
    assert set(health.STEP_ACTION_TYPES) == {"open_proxy_settings", "open_logs_folder", "open_disk_cleanup", "open_app_folder", "open_windows_security"}


def test_fix_spec_carries_auto_and_elevated_only_when_true():
    plain = health.fix_spec("ru", "a", ("Да", "Yes"))
    assert "auto" not in plain and "elevated" not in plain
    both = health.fix_spec("ru", "a", ("Да", "Yes"), auto=True, elevated=True)
    assert both["auto"] is True and both["elevated"] is True


# ---- fix result: done and steps ----

def test_outcome_defaults_keep_old_fixes_working():
    o = health.Outcome("m")
    assert o.restart is False and o.done == () and o.steps == ()


def test_the_fix_body_always_has_done_and_steps_lists(tmp_path):
    ctx, _ = fctx(tmp_path)
    for fix_id, expect in (("nope", 400), ("update_install", 409)):
        status, body = run(health.run_fix(fix_id, ctx))
        assert status == expect and body["done"] == [] and body["steps"] == []
    (ctx.health.log_dir / "sentinel_service.log.1").write_bytes(b"xx")
    status, body = run(health.run_fix("logs_trim", ctx))
    assert status == 200 and isinstance(body["done"], list) and body["done"] and isinstance(body["steps"], list)


def test_a_failed_fix_returns_its_steps(tmp_path):
    extra = Extra(steam=False)
    ctx, _ = fctx(tmp_path, extra, steam_state=lambda: {"available": True, "steam": {"running": False}, "community": {}})
    status, body = run(health.run_fix("steam_start", ctx))
    assert status == 500 and body["ok"] is False and body["steps"] and body["done"] == []


# ---- update_apply_pending / update_install ----

def test_update_apply_pending_needs_the_file_and_asks_for_a_restart(tmp_path):
    ctx, _ = fctx(tmp_path)
    status, body = run(health.run_fix("update_apply_pending", ctx))
    assert status == 409
    (tmp_path / "TwitchDropsSentinel.update").write_bytes(b"x")
    status, body = run(health.run_fix("update_apply_pending", ctx))
    assert status == 200 and body["restart"] is True and body["done"] and body["steps"]


def test_update_install_runs_the_updater_only_when_a_newer_version_is_known(tmp_path):
    ctx, extra = fctx(tmp_path)
    assert run(health.run_fix("update_install", ctx))[0] == 409 and extra.calls == []
    ctx, extra = fctx(tmp_path, cached_update=lambda: {"update_available": True, "latest_version": "9.9.9"})
    status, body = run(health.run_fix("update_install", ctx))
    assert status == 200 and body["restart"] is True and extra.calls == ["apply_update"] and body["done"]


def test_update_install_failure_is_a_500_with_manual_steps(tmp_path):
    ctx, _ = fctx(tmp_path, Extra(update=(False, "hash mismatch")), cached_update=lambda: {"update_available": True})
    status, body = run(health.run_fix("update_install", ctx))
    assert status == 500 and "hash mismatch" in body["message"] and body["steps"] and body["restart"] is False


# ---- steam_start ----

def test_steam_start_refuses_when_steam_runs_or_the_module_is_off(tmp_path):
    ctx, extra = fctx(tmp_path)
    assert run(health.run_fix("steam_start", ctx))[0] == 409
    ctx, extra = fctx(tmp_path, steam_state=lambda: {"available": False, "unavailableReason": "module_disabled"})
    assert run(health.run_fix("steam_start", ctx))[0] == 409 and extra.calls == []


def test_steam_start_starts_the_client_and_rechecks(tmp_path):
    state = {"available": True, "steam": {"running": False}, "community": {"session": "ok"}, "farm": {}}
    ctx, extra = fctx(tmp_path, steam_state=lambda: state)
    status, body = run(health.run_fix("steam_start", ctx))
    assert status == 200 and extra.calls == ["start_steam"] and body["done"] and body["checks"]


# ---- net_repair ----

def _probe(monkeypatch, fail_hosts=(), slow=False):
    async def fake(url, timeout):
        if any(h in url for h in fail_hosts):
            raise OSError("no route")
        return 5000 if slow else 20
    monkeypatch.setattr(health, "_http_probe", fake)


def test_net_repair_refuses_when_every_site_answers(tmp_path, monkeypatch):
    _probe(monkeypatch)
    ctx, extra = fctx(tmp_path)
    assert run(health.run_fix("net_repair", ctx))[0] == 409 and extra.calls == []


@pytest.mark.parametrize("kw", [dict(fail_hosts=("twitch.tv",)), dict(slow=True)])
def test_net_repair_flushes_dns_when_a_site_fails_or_is_slow(tmp_path, monkeypatch, kw):
    _probe(monkeypatch, **kw)
    ctx, extra = fctx(tmp_path)
    status, body = run(health.run_fix("net_repair", ctx))
    assert status == 200 and extra.calls == ["flush_dns"] and body["done"] and body["steps"]


def test_net_repair_failure_is_reported(tmp_path, monkeypatch):
    _probe(monkeypatch, fail_hosts=("github",))
    ctx, _ = fctx(tmp_path, Extra(dns_error="ipconfig exited with 1"))
    status, body = run(health.run_fix("net_repair", ctx))
    assert status == 500 and "ipconfig" in body["message"]


# ---- logs_trim extension ----

def test_logs_trim_removes_old_files_but_never_the_active_log(tmp_path):
    ctx, _ = fctx(tmp_path)
    core = ctx.health.log_dir
    active = core / "sentinel_service.log"
    active.write_bytes(b"live")
    (core / "sentinel_service.log.2").write_bytes(b"r")
    old_out, old_err = tmp_path / "sentinel_stdout.log.old", core / "sentinel_service.log.old"
    old_out.write_bytes(b"o")
    old_err.write_bytes(b"o")
    current = tmp_path / "sentinel_stdout.log"
    current.write_bytes(b"c")
    for auto in (True, False):
        ctx.auto = auto
        run(health.run_fix("logs_trim", ctx))
    assert active.read_bytes() == b"live" and current.exists()
    assert not old_out.exists() and not old_err.exists() and not (core / "sentinel_service.log.2").exists()


def test_a_big_stdout_log_is_a_candidate_only_for_a_confirmed_run(tmp_path):
    ctx, _ = fctx(tmp_path)
    _sparse(tmp_path / "sentinel_stderr.log", 51)
    now = datetime.now()
    assert health._trim_candidates(ctx.health.log_dir, [], now, tmp_path, include_big=False) == []
    assert health._trim_candidates(ctx.health.log_dir, [], now, tmp_path, include_big=True) == [tmp_path / "sentinel_stderr.log"]
    ctx.auto = True
    assert run(health.run_fix("logs_trim", ctx))[0] == 409, "nothing safe to delete in an automatic run"


# ---- disk_cleanup ----

def _disk_tree(tmp_path):
    engine = tmp_path / "giveaways_engine"
    profile = engine / "data" / "browser" / "Default"
    for name in ("Cache", "Code Cache", "GPUCache"):
        (profile / name).mkdir(parents=True)
        (profile / name / "blob").write_bytes(b"x" * 1000)
    for keep in ("Cookies", "Login Data", "Preferences"):
        (profile / keep).write_bytes(b"secret")
    (engine / "data" / "browser" / "Local State").write_bytes(b"s")
    (engine / "data" / "epic-games.json").write_bytes(b"{}")
    (tmp_path / "config.json").write_bytes(b"{}")
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "cookies.jar").write_bytes(b"c")
    (tmp_path / "data" / "health_history.json").write_bytes(b"[]")
    roll = tmp_path / "data" / "rollback"
    (roll / "files").mkdir(parents=True)
    (roll / "manifest.json").write_bytes(b"{}" * 500)
    for p in (roll / "files", roll / "manifest.json", roll):
        _age(p, days=45)
    return engine, profile


def test_disk_cleanup_deletes_only_our_caches_and_reports_what_it_freed(tmp_path):
    engine, profile = _disk_tree(tmp_path)
    ctx, _ = fctx(tmp_path, engine=engine, claim_dirs=[tmp_path, engine])
    (ctx.health.log_dir / "sentinel_service.log.1").write_bytes(b"x" * 100)
    stale_tmp, fresh_tmp = tmp_path / "x.tmp", tmp_path / "y.tmp"
    stale_tmp.write_bytes(b"t")
    fresh_tmp.write_bytes(b"t")
    _age(stale_tmp, seconds=7200)
    pending = tmp_path / "HellHarvest.update"
    pending.write_bytes(b"u")  # a fresh pending update is still wanted
    status, body = run(health.run_fix("disk_cleanup", ctx))
    assert status == 200 and len(body["done"]) >= 4, body
    for gone in (profile / "Cache", profile / "Code Cache", profile / "GPUCache", tmp_path / "data" / "rollback", stale_tmp,
                 ctx.health.log_dir / "sentinel_service.log.1"):
        assert not gone.exists(), gone
    for kept in (profile / "Cookies", profile / "Login Data", profile / "Preferences", engine / "data" / "browser" / "Local State",
                 engine / "data" / "epic-games.json", tmp_path / "config.json", tmp_path / "data" / "cookies.jar",
                 tmp_path / "data" / "health_history.json", fresh_tmp, pending):
        assert kept.exists(), kept
    assert "МБ" in body["message"]


def test_disk_cleanup_leaves_a_recent_rollback_and_refuses_when_there_is_nothing(tmp_path):
    ctx, _ = fctx(tmp_path)
    roll = tmp_path / "data" / "rollback"
    roll.mkdir(parents=True)
    (roll / "manifest.json").write_bytes(b"{}")
    assert run(health.run_fix("disk_cleanup", ctx))[0] == 409 and roll.exists()


def test_disk_cleanup_adds_manual_steps_when_space_stays_low(tmp_path, monkeypatch):
    engine, _ = _disk_tree(tmp_path)
    monkeypatch.setattr(health, "disk_free_bytes", lambda p: 1024 ** 3)
    ctx, _ = fctx(tmp_path, engine=engine)
    status, body = run(health.run_fix("disk_cleanup", ctx))
    assert status == 200 and body["steps"]
    monkeypatch.setattr(health, "disk_free_bytes", lambda p: 100 * 1024 ** 3)
    engine2, _ = _disk_tree(tmp_path / "again") if (tmp_path / "again").mkdir() is None else (None, None)
    ctx2, _ = fctx(tmp_path / "again", engine=engine2)
    assert run(health.run_fix("disk_cleanup", ctx2))[1]["steps"] == []


def test_disk_cleanup_does_not_follow_a_link_out_of_the_profile(tmp_path):
    engine = tmp_path / "giveaways_engine"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_bytes(b"p")
    prof = engine / "data" / "browser" / "Default"
    prof.mkdir(parents=True)
    try:
        os.symlink(outside, prof / "Cache", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not allowed here")
    assert health._browser_caches(engine) == []
    assert (outside / "precious.txt").exists()


# ---- errors_triage ----

def _log(ctx, *messages):
    stamp = (datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    log_dir = getattr(ctx, "health", ctx).log_dir
    (log_dir / "sentinel_service.log").write_text("\n".join(f"{stamp},000 [ERROR] {m}" for m in messages) + "\n", encoding="utf-8")


@pytest.mark.parametrize("line,fix_id", [
    ("Twitch GQL request failed: HTTP 401 Unauthorized", "twitch_relogin"),
    ("giveaways engine not found at C:/x", "giveaways_reinstall"),
    ("config.json is corrupt: JSONDecodeError", "settings_restore"),
    ("OSError: [Errno 28] No space left on device", "disk_cleanup"),
    ("ClientConnectorError: Cannot connect to host gql.twitch.tv:443", "net_repair"),
    ("Steam is not running", "steam_start"),
])
def test_error_signatures_map_to_one_existing_fix(line, fix_id):
    assert health._triage_targets([line]) == [fix_id]
    assert fix_id in health.FIXES and fix_id != "errors_triage"


def test_unknown_lines_map_to_nothing_and_each_fix_is_listed_once():
    assert health._triage_targets(["Something odd happened"]) == []
    assert health._triage_targets(["getaddrinfo failed", "Cannot connect to host x"]) == ["net_repair"]


def test_errors_triage_refuses_without_recent_errors(tmp_path):
    ctx, _ = fctx(tmp_path)
    assert run(health.run_fix("errors_triage", ctx))[0] == 409


def test_errors_triage_runs_the_fix_a_signature_names(tmp_path, monkeypatch):
    _probe(monkeypatch, fail_hosts=("github",))
    ctx, extra = fctx(tmp_path)
    _log(ctx, "ClientConnectorError: Cannot connect to host api.github.com:443")
    status, body = run(health.run_fix("errors_triage", ctx))
    assert status == 200 and extra.calls == ["flush_dns"] and any("DNS" in d for d in body["done"])
    assert not (tmp_path / "data" / "reports").exists(), "no report when a fix answered it"


def test_errors_triage_writes_a_sanitized_report_when_nothing_matches(tmp_path):
    ctx, _ = fctx(tmp_path)
    _log(ctx, "Strange failure Authorization: Bearer SECRETTOKEN123 in " + str(Path.home()))
    status, body = run(health.run_fix("errors_triage", ctx))
    reports = list((tmp_path / "data" / "reports").glob("hell_harvest_report_*.zip"))
    assert status == 200 and len(reports) == 1 and "reports" in body["message"] and body["steps"]
    text = zipfile.ZipFile(reports[0]).read("report.txt").decode("utf-8")
    assert "Strange failure" in text and "SECRETTOKEN123" not in text and str(Path.home()) not in text


def test_errors_triage_skips_a_mapped_fix_that_does_not_apply_and_writes_the_report(tmp_path, monkeypatch):
    _probe(monkeypatch)  # the network is fine now
    ctx, extra = fctx(tmp_path)
    _log(ctx, "getaddrinfo failed")
    status, body = run(health.run_fix("errors_triage", ctx))
    assert status == 200 and extra.calls == [] and list((tmp_path / "data" / "reports").glob("*.zip"))


def _triage_ctx(tmp_path, monkeypatch, *lines):
    _probe(monkeypatch)
    ctx, extra = fctx(tmp_path)
    _log(ctx, *lines)
    return ctx, extra


def test_errors_triage_never_runs_destructive_fixes_and_names_the_button(tmp_path, monkeypatch):
    ctx, extra = _triage_ctx(tmp_path, monkeypatch, "Twitch GQL request failed: HTTP 401 Unauthorized", "config.json is corrupt: JSONDecodeError")
    status, body = run(health.run_fix("errors_triage", ctx))
    assert status == 200 and extra.calls == [], "no sign-out, no settings reset"
    assert "Нажмите «Войти в Twitch заново» в строке «Вход в Twitch»." in body["steps"]
    assert "Нажмите «Восстановить настройки» в строке «Файл настроек config.json»." in body["steps"]
    assert not body["restart"]


def test_errors_triage_destructive_fix_set_is_not_in_the_safe_set():
    assert health.TRIAGE_SAFE_FIXES == {"net_repair", "disk_cleanup", "steam_start", "giveaways_reinstall", "logs_trim"}
    assert not {"twitch_relogin", "settings_restore"} & health.TRIAGE_SAFE_FIXES


def test_errors_triage_accumulates_restart_from_the_inner_outcomes(tmp_path, monkeypatch):
    ctx, _ = _triage_ctx(tmp_path, monkeypatch, "giveaways engine not found")

    async def fake_run(fc):
        return health.Outcome("reinstalled", restart=True, done=("Reinstalled",))

    async def ok(fc):
        return None

    monkeypatch.setitem(health.FIXES, "giveaways_reinstall", health.Fix("giveaways_reinstall", (), ok, fake_run))
    status, body = run(health.run_fix("errors_triage", ctx))
    assert status == 200 and body["restart"] is True and body["done"] == ["Reinstalled"]


def test_errors_triage_runs_the_safe_fix_in_automatic_mode(tmp_path, monkeypatch):
    ctx, _ = _triage_ctx(tmp_path, monkeypatch, "giveaways engine not found")
    seen = []

    async def ok(fc):
        return None

    async def fake_run(fc):
        seen.append(fc.auto)
        return health.Outcome("x", done=("d",))

    monkeypatch.setitem(health.FIXES, "giveaways_reinstall", health.Fix("giveaways_reinstall", (), ok, fake_run))
    run(health.run_fix("errors_triage", ctx))
    assert seen == [True]


# ---- updater leftovers ----

def test_updater_leftovers_never_take_a_pending_update_whatever_its_age(tmp_path):
    pending = [tmp_path / name for name in health.UPDATE_FILES]
    stale = tmp_path / "old_build.update"
    for f in (*pending, stale):
        f.write_bytes(b"x")
        _age(f, days=365)
    found = health._updater_leftovers(tmp_path, datetime.now())
    assert found == [stale]


# ---- auto repair cooldown ----

def test_auto_repair_refusal_does_not_start_the_hourly_cooldown():
    now = [1_700_000_000.0]
    statuses = [409, 200]
    calls = []

    async def checks():
        return {"checks": [{"status": "warn", "fix": {"id": "net_repair", "auto": True}}]}

    async def run_one(fix_id):
        calls.append(fix_id)
        status = statuses.pop(0)
        return status, {"ok": status == 200, "message": "m", "done": ["d"]}

    repair = health.AutoRepair(checks, run_one, lambda: True, lambda *_: None, lambda: "en", lambda: now[0])
    now[0] += health.AUTO_FIRST_DELAY_SECONDS
    assert run(repair.tick()) == []
    now[0] += health.AUTO_INTERVAL_SECONDS
    assert len(run(repair.tick())) == 1 and calls == ["net_repair", "net_repair"], "the second pass is not blocked by the refusal"
    now[0] += health.AUTO_INTERVAL_SECONDS
    run(repair.tick())
    assert len(calls) == 2, "a fix that ran waits out the cooldown"


# ---- clock_skew ----

def _server(monkeypatch, seconds):
    async def fake(url, timeout):
        return None if seconds is None else datetime.now(timezone.utc) + timedelta(seconds=seconds)
    monkeypatch.setattr(health, "_server_date", fake)


@pytest.mark.parametrize("seconds,status", [(0, "ok"), (60, "ok"), (-60, "ok"), (300, "warn"), (-300, "warn"), (900, "fail"), (-900, "fail")])
def test_clock_skew_thresholds(tmp_path, monkeypatch, seconds, status):
    _server(monkeypatch, seconds)
    r = one(run(health.check_clock(make_ctx(tmp_path))))
    assert r["id"] == "clock_skew" and r["status"] == status
    if status != "ok":
        assert r["fix"]["id"] == "time_resync" and r["fix"]["elevated"] is True and r["steps"]
        assert "auto" not in r["fix"]
    else:
        assert "fix" not in r


def test_clock_skew_is_ok_when_no_server_gives_a_date(tmp_path, monkeypatch):
    _server(monkeypatch, None)
    assert one(run(health.check_clock(make_ctx(tmp_path))))["status"] == "ok"


def test_the_clock_check_is_a_network_check_and_its_fix_belongs_to_the_host():
    entry = next(c for c in health.CATALOG if c.id == "clock_skew")
    assert entry.area == "network" and entry.timeout > health.NET_PROBE_SECONDS
    assert "time_resync" not in health.FIXES
    assert run(health.run_fix("time_resync", fctx(Path("."))[0]))[0] == 400


# ---- every non-ok row has a fix or steps ----

def test_every_row_that_can_be_non_ok_offers_a_fix_or_steps(tmp_path, monkeypatch):
    _probe(monkeypatch, fail_hosts=("twitch.tv", "gql", "steamcommunity", "github"))
    _server(monkeypatch, 900)
    monkeypatch.setattr(health, "disk_free_bytes", lambda p: 1)
    monkeypatch.setattr(health, "read_autostart", lambda: (True, r'"C:\elsewhere\HellHarvest.exe"'))
    health.note_settings_error("bad json")
    (tmp_path / "HellHarvest.update").write_bytes(b"u")
    _sparse(tmp_path / "sentinel_stdout.log", 250)
    items = [item("module", "todo"), item("node", "todo"), item("engine", "todo"), item("browser", "todo"), item("selection", "todo"),
             item("scheduler", "todo"), item("login", "todo", store="epic")]
    ctx = readiness_ctx(tmp_path, items, marker=True)
    ctx.cached_update = lambda: {"update_available": True, "latest_version": "9"}
    ctx.bridge = bridge()
    ctx.steam_state = lambda: {"available": True, "steam": {"running": False}, "community": {"session": "signed_out"}, "farm": {"lastError": "x"}}
    _log(ctx, "something")
    ids = {c.id for c in health.CATALOG}
    rows = run(health.run_health(ctx, budget=20))["checks"]
    bad = [r for r in rows if r["status"] != "ok" and "fix" not in r and "steps" not in r]
    assert not bad, [r["id"] for r in bad]
    seen = {r["id"] for r in rows if r["status"] != "ok"}
    assert {"twitch_login", "steam_client", "steam_session", "steam_farm", "giveaways_node", "giveaways_engine", "giveaways_login", "net_twitch",
            "clock_skew", "updates_version", "updates_pending", "settings_config", "system_disk", "system_logs", "system_autostart", "system_errors"} <= seen
    fix_ids = {r["fix"]["id"] for r in rows if "fix" in r}
    assert {"update_install", "update_apply_pending", "steam_start", "net_repair", "disk_cleanup", "errors_triage", "time_resync", "giveaways_reinstall"} <= fix_ids
    assert ids  # the catalog itself is unchanged


def test_the_engine_marker_row_is_auto_but_a_missing_engine_is_not(tmp_path):
    marker = by_id(run(health.check_giveaways(readiness_ctx(tmp_path, [item("engine", "todo")], marker=True))))["giveaways_engine"]
    missing = by_id(run(health.check_giveaways(readiness_ctx(tmp_path, [item("engine", "todo")]))))["giveaways_engine"]
    assert marker["fix"]["auto"] is True and "auto" not in missing["fix"]


def test_net_rows_carry_an_auto_dns_fix_steps_and_the_proxy_button(tmp_path, monkeypatch):
    _probe(monkeypatch, fail_hosts=("twitch.tv",))
    r = one(run(health._net_check(make_ctx(tmp_path), "net_twitch", "https://www.twitch.tv", "twitch.tv")))
    assert r["fix"] == dict(r["fix"], id="net_repair", auto=True) and r["steps"]
    assert r["stepActions"] == [{"label": "Настройки прокси", "type": "open_proxy_settings"}]


# ---- the background self-repair ----

class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def make_auto(rows, enabled=True, fix_status=(200, None)):
    clock, notes, ran = Clock(), [], []
    flag = {"on": enabled}

    async def checks():
        return {"checks": rows() if callable(rows) else rows}

    async def run_one(fix_id):
        ran.append(fix_id)
        status, body = fix_status
        return status, body or {"ok": True, "message": f"{fix_id} ok", "done": [f"{fix_id} done"], "steps": []}

    auto = health.AutoRepair(checks, run_one, lambda: flag["on"], lambda key, msg: notes.append((key, msg)), lambda: "ru", clock)
    return auto, clock, notes, ran, flag


def _row(fix_id="net_repair", auto=True, status="fail"):
    return {"id": "r", "status": status, "fix": {"id": fix_id, "auto": auto} if fix_id else None}


def test_nothing_runs_in_the_first_minute_then_the_pass_runs():
    auto, clock, notes, ran, _ = make_auto([_row()])
    assert run(auto.tick()) == [] and ran == []
    clock.now += 59
    assert run(auto.tick()) == [] and ran == []
    clock.now += 2
    added = run(auto.tick())
    assert ran == ["net_repair"] and len(added) == 1 and added[0]["ok"] is True
    assert set(added[0]) == {"at", "id", "ok", "message", "done"} and added[0]["done"] == ["net_repair done"]
    assert notes and notes[0][1].startswith("Исправлено автоматически: ")


def test_only_auto_fixes_of_non_ok_rows_on_the_whitelist_run():
    rows = [_row("net_repair", auto=False), _row("logs_trim", status="ok"), _row("twitch_relogin", auto=True), _row("settings_restore", auto=True),
            _row("disk_cleanup", auto=True), _row(None), _row("giveaways_reinstall", auto=True)]
    auto, clock, _, ran, _ = make_auto(rows)
    clock.now += 61
    run(auto.tick())
    assert ran == ["giveaways_reinstall"]


def test_each_fix_runs_at_most_once_per_hour_even_with_several_rows():
    auto, clock, _, ran, _ = make_auto([_row(), _row()])
    clock.now += 61
    run(auto.tick())
    for _ in range(5):  # passes every 10 minutes for the next 50
        clock.now += 600
        run(auto.tick())
    assert ran == ["net_repair"]
    clock.now += 3600
    run(auto.tick())
    assert ran == ["net_repair", "net_repair"]


def test_the_setting_switches_it_off_and_back_on():
    auto, clock, _, ran, flag = make_auto([_row()], enabled=False)
    clock.now += 61
    assert run(auto.tick()) == [] and ran == [] and auto.results() == []
    flag["on"] = True
    clock.now += 600
    run(auto.tick())
    assert ran == ["net_repair"]


def test_only_the_last_twenty_results_are_kept_newest_last():
    auto, clock, _, ran, _ = make_auto([_row()])
    clock.now += 61
    for i in range(25):
        run(auto.tick())
        clock.now += 3601
    assert len(ran) == 25 and len(auto.results()) == 20
    assert auto.results()[-1]["at"] >= auto.results()[0]["at"]


def test_a_refused_fix_is_not_recorded_and_a_crash_is():
    auto, clock, notes, _, _ = make_auto([_row()], fix_status=(409, {"ok": False, "message": "no", "done": []}))
    clock.now += 61
    assert run(auto.tick()) == [] and auto.results() == []

    async def boom(fix_id):
        raise RuntimeError("boom")
    crashing = health.AutoRepair(lambda: _async({"checks": [_row()]}), boom, lambda: True, lambda k, m: notes.append(m), lambda: "ru", clock)
    clock.now += 61 + 600
    run(crashing.tick())
    clock.now += 0
    assert crashing.results()[0]["ok"] is False and "boom" in crashing.results()[0]["message"] and notes == []


async def _async(value):
    return value


def test_a_failed_catalog_run_does_not_kill_the_loop():
    clock = Clock()

    async def bad():
        raise RuntimeError("catalog")
    auto = health.AutoRepair(bad, lambda f: _async((200, {})), lambda: True, lambda k, m: None, lambda: "ru", clock)
    clock.now += 61
    assert run(auto.tick()) == []


def test_a_result_without_done_lines_sends_no_notification():
    auto, clock, notes, _, _ = make_auto([_row()], fix_status=(200, {"ok": True, "message": "already", "done": [], "steps": ["wait"]}))
    clock.now += 61
    run(auto.tick())
    assert notes == [] and auto.results()[0]["ok"] is True


# ---- the service wiring ----

def test_the_service_defaults_enable_auto_repair_and_hand_the_new_actions_to_fixes():
    import sentinel_service as s
    assert s.SUPERVISOR_DEFAULTS["auto_repair_enabled"] is True
    fake = types.SimpleNamespace(_health_context=lambda lang: None, handle_logout=None, handle_reset_settings=None)
    ctx = s.SentinelSupervisor._fix_context(fake, "ru", None, auto=True)
    assert ctx.auto is True and callable(ctx.engine_root)
    assert ctx.actions.start_steam is health.system_start_steam and ctx.actions.flush_dns is health.system_flush_dns
    assert inspect.iscoroutinefunction(ctx.actions.apply_update)
    with pytest.raises(health.FixFailed):  # an automatic pass has no page request: the fixes that need one refuse
        run(ctx.actions.sign_out_twitch())
