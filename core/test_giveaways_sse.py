"""The giveaways SSE handler ends when its client is gone (a ping write fails) or when broadcast dropped its full queue,
instead of waiting for the next broadcast forever."""
import asyncio

import giveaways_controller as g


class FakeResponse:
    def __init__(self, fail_after=None):
        self.writes = []
        self.fail_after = fail_after

    async def prepare(self, request):
        return self

    async def write(self, data):
        if self.fail_after is not None and len(self.writes) >= self.fail_after:
            raise ConnectionResetError("client gone")
        self.writes.append(data)


def make_controller():
    ctrl = g.GiveawaysOrchestrator.__new__(g.GiveawaysOrchestrator)
    ctrl._sse_queues = set()
    ctrl._log_buffer = []

    async def get_state():
        return {"runner": {}}

    ctrl.get_state = get_state
    return ctrl


def run_handler(monkeypatch, ctrl, resp):
    monkeypatch.setattr(g.web, "StreamResponse", lambda **kw: resp)
    monkeypatch.setattr(g, "SSE_PING_EVERY", 0.05, raising=False)

    async def scenario():
        task = asyncio.create_task(ctrl.handle_stream(None))
        done, _pending = await asyncio.wait({task}, timeout=2)
        task.cancel()  # cleanup only: the handler must have ended by itself
        assert done, "handler kept waiting although the client is gone"

    asyncio.run(scenario())


def test_handler_ends_and_discards_queue_when_client_is_gone_on_ping(monkeypatch):
    ctrl = make_controller()
    resp = FakeResponse(fail_after=1)  # the initial state is written, the first ping fails
    run_handler(monkeypatch, ctrl, resp)
    assert ctrl._sse_queues == set()


def test_idle_handler_writes_ping_comments(monkeypatch):
    ctrl = make_controller()
    resp = FakeResponse(fail_after=3)
    run_handler(monkeypatch, ctrl, resp)
    assert b": ping\n\n" in resp.writes


def test_handler_ends_when_broadcast_dropped_its_full_queue(monkeypatch):
    ctrl = make_controller()
    resp = FakeResponse()

    async def scenario():
        monkeypatch.setattr(g.web, "StreamResponse", lambda **kw: resp)
        monkeypatch.setattr(g, "SSE_PING_EVERY", 0.05, raising=False)
        task = asyncio.create_task(ctrl.handle_stream(None))
        await asyncio.sleep(0.02)
        (queue,) = ctrl._sse_queues
        for _ in range(queue.maxsize):
            queue.put_nowait("event: x\ndata: {}\n\n")
        ctrl._broadcast("x", {})  # queue is full: dropped from the set
        assert ctrl._sse_queues == set()
        done, _pending = await asyncio.wait({task}, timeout=2)
        task.cancel()
        assert done, "handler kept waiting after broadcast dropped its queue"

    asyncio.run(scenario())


def test_replay_survives_the_log_buffer_growing_during_a_write(monkeypatch):
    from collections import deque

    ctrl = make_controller()
    ctrl._log_buffer = deque([{"line": "a"}, {"line": "b"}], maxlen=500)

    class AppendingResponse(FakeResponse):
        async def write(self, data):
            if not self.writes:
                ctrl._log_buffer.append({"line": "new"})  # the engine logs while the replay is being written
            await super().write(data)

    resp = AppendingResponse(fail_after=4)  # replay (2) + state + first ping, then the client is gone
    run_handler(monkeypatch, ctrl, resp)
    assert sum(b"event: log" in w for w in resp.writes) == 2
