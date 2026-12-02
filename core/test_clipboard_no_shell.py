"""clip.exe is started without a shell, so the clipboard text path never goes through cmd.exe."""
import asyncio
from types import SimpleNamespace

import sentinel_service as s


def test_clip_exe_popen_has_no_shell(monkeypatch):
    calls = []

    class FakePopen:
        returncode = 0

        def __init__(self, *args, **kwargs):
            calls.append((args, kwargs))

        def communicate(self, input=None, timeout=None):
            return None, None

    async def body():
        return {"text": "hello"}

    monkeypatch.setattr(s, "TEST_MODE", False)
    monkeypatch.setattr(s.subprocess, "Popen", FakePopen)
    resp = asyncio.run(s.SentinelSupervisor.handle_clipboard_copy(SimpleNamespace(), SimpleNamespace(json=body)))
    assert resp.status == 200
    assert calls[0][0][0] == ["clip.exe"]
    assert not calls[0][1].get("shell")
