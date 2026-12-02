"""_backoff_connect: a server that accepts and closes at once does not cause a tight redial loop; the backoff resets only
after a connection that stayed open long enough."""
import asyncio
from types import SimpleNamespace

import websocket as w


class FakeConnect:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        self.session.opened += 1
        return SimpleNamespace(n=self.session.opened)

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self):
        self.opened = 0

    def ws_connect(self, url, proxy=None):
        return FakeConnect(self)


def make_ws():
    session = FakeSession()

    async def get_session():
        return session

    twitch = SimpleNamespace(get_session=get_session, settings=SimpleNamespace(proxy=None))
    return SimpleNamespace(_twitch=twitch, _idx=0, _closed=asyncio.Event()), session


def run_connections(monkeypatch, lifetimes):
    """Each connection lives lifetimes[i] fake seconds; returns the recorded sleeps."""
    clock = [1000.0]
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(w.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(w, "monotonic", lambda: clock[0], raising=False)
    ws, _session = make_ws()

    async def scenario():
        gen = w.Websocket._backoff_connect(ws, "wss://x", maximum=180)
        count = 0
        async for _conn in gen:
            clock[0] += lifetimes[count]
            count += 1
            if count == len(lifetimes):
                break
        await gen.aclose()

    asyncio.run(scenario())
    return sleeps


def test_instant_closes_sleep_with_growing_delay(monkeypatch):
    sleeps = run_connections(monkeypatch, [0, 0, 0, 0])
    assert len(sleeps) == 3
    assert all(d > 0 for d in sleeps)
    assert sleeps[2] > sleeps[0]


def test_backoff_resets_only_after_a_stable_connection(monkeypatch):
    sleeps = run_connections(monkeypatch, [0, 0, 0, 120, 0])
    assert len(sleeps) == 4
    assert sleeps[2] > 3.0  # grown after three instant closes
    assert sleeps[3] < sleeps[2]  # reset after the 120 s connection
