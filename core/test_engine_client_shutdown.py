"""A crashed Twitch client (run() raised) is shut down before the next one is created, so its aiohttp session, websocket
pool and tasks do not leak; a failing or hanging shutdown never breaks the restart loop."""
import asyncio
from types import SimpleNamespace

import sentinel_service as s


class FakeSettings:
    def __init__(self, args):
        self.priority = []
        self.exclude = set()

    def save(self, force=False):
        pass


def make_client_class(events, shutdown_effect=None):
    created = []

    class FakeTwitch:
        def __init__(self, settings):
            self.index = len(created)
            created.append(self)
            events.append(f"create{self.index}")

        async def run(self):
            events.append(f"run{self.index}")
            if self.index == 0:
                raise RuntimeError("engine crashed")

        async def shutdown(self):
            events.append(f"shutdown{self.index}")
            if shutdown_effect is not None:
                await shutdown_effect()

    return FakeTwitch, created


def run_engine(monkeypatch, client_class):
    owner = SimpleNamespace(is_running=True, settings={}, twitch_client=None,
                            _shutdown_crashed_client=s.SentinelSupervisor._shutdown_crashed_client)

    async def no_sleep(delay):
        owner.is_running = owner.twitch_client.index < 1

    monkeypatch.setattr(s, "Settings", FakeSettings)
    monkeypatch.setattr(s, "Twitch", client_class)
    monkeypatch.setattr(s, "apply_engine_flags", lambda client, settings: None)
    monkeypatch.setattr(s.asyncio, "sleep", no_sleep)
    asyncio.run(s.SentinelSupervisor.run_twitch_engine(owner))
    return owner


def test_crashed_client_is_shut_down_before_the_next_one_is_created(monkeypatch):
    events = []
    client_class, created = make_client_class(events)
    run_engine(monkeypatch, client_class)
    assert events.index("shutdown0") < events.index("create1")
    assert "shutdown1" not in events  # a normal return is not shut down twice


def test_failing_shutdown_does_not_break_the_loop(monkeypatch, caplog):
    events = []

    async def boom():
        raise OSError("session already closed")

    client_class, created = make_client_class(events, boom)
    run_engine(monkeypatch, client_class)
    assert "shutdown0" in events and "create1" in events
    assert "Engine client shutdown failed" in caplog.text


def test_hanging_shutdown_times_out_and_loop_continues(monkeypatch):
    events = []

    async def hang():
        await asyncio.Event().wait()

    client_class, created = make_client_class(events, hang)
    monkeypatch.setattr(s, "ENGINE_SHUTDOWN_TIMEOUT", 0.05, raising=False)
    run_engine(monkeypatch, client_class)
    assert "shutdown0" in events and "create1" in events
