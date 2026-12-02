"""_monitor_process: an unexpected error while reading the engine output kills the node process instead of leaking it."""
import asyncio

import giveaways_controller as g


class FailingStdout:
    def __aiter__(self):
        return self

    async def __anext__(self):
        raise RuntimeError("pipe broke")


class StubProc:
    pid = 4242

    def __init__(self):
        self.returncode = None
        self.stdout = FailingStdout()

    async def wait(self):
        if self.returncode is None:
            await asyncio.sleep(3600)
        return self.returncode


def make_controller(proc, abort):
    ctrl = g.GiveawaysOrchestrator.__new__(g.GiveawaysOrchestrator)
    ctrl._log_buffer = []
    ctrl._proc = proc
    ctrl._aborting = False
    ctrl._broadcast = lambda *a, **k: None
    ctrl._read_inventory_sync = lambda force=False: None
    ctrl.abort_claim = abort
    return ctrl


def test_generic_error_aborts_the_running_process(monkeypatch):
    proc = StubProc()
    aborted = []

    async def abort():
        aborted.append(ctrl._proc)  # _proc must still be set while aborting
        proc.returncode = 1
        return {"status": "aborted"}

    ctrl = make_controller(proc, abort)
    asyncio.run(ctrl._monitor_process(proc))
    assert aborted == [proc]
    assert ctrl._proc is None


def test_failed_abort_keeps_the_running_process_reference(monkeypatch):
    monkeypatch.setattr(g, "FGC_ABORT_WAIT_SECONDS", 0.05, raising=False)
    proc = StubProc()

    async def abort():
        raise OSError("taskkill failed")

    ctrl = make_controller(proc, abort)
    asyncio.run(ctrl._monitor_process(proc))
    assert ctrl._proc is proc
