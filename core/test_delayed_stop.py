"""_delayed_stop shuts the Twitch client down (cookies, session) before the process exits."""
import asyncio
from types import SimpleNamespace

import sentinel_service as s


def run_stop(monkeypatch, client):
    events = []

    async def noop():
        return None

    async def abort():
        events.append("abort")

    async def steam_shutdown():
        events.append("steam")

    async def fake_sleep(delay):
        return None

    owner = SimpleNamespace(
        _cancel_module_syncs=noop,
        giveaways=SimpleNamespace(abort_claim=abort),
        steam_idle=SimpleNamespace(shutdown=steam_shutdown),
        twitch_client=client,
        _shutdown_crashed_client=s.SentinelSupervisor._shutdown_crashed_client,
    )
    monkeypatch.setattr(s.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(s.sys, "exit", lambda code=0: events.append(f"exit{code}"))
    asyncio.run(s.SentinelSupervisor._delayed_stop(owner))
    return events


def test_client_is_shut_down_before_exit(monkeypatch):
    events_ref = []

    class Client:
        async def shutdown(self):
            events_ref.append("client_shutdown")

    events = run_stop(monkeypatch, Client())
    assert events_ref == ["client_shutdown"]
    assert events[-1] == "exit0"


def test_failing_client_shutdown_still_exits(monkeypatch):
    class Client:
        async def shutdown(self):
            raise RuntimeError("boom")

    assert run_stop(monkeypatch, Client())[-1] == "exit0"


def test_no_client_still_exits(monkeypatch):
    assert run_stop(monkeypatch, None)[-1] == "exit0"
