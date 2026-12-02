"""UNC / network paths are rejected before any filesystem call (a stat on a UNC share would send NTLM credentials)."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import game_scanner as gs
import sentinel_service as s

BS = "\\"


@pytest.mark.parametrize("value", [
    BS * 2 + "server" + BS + "share", "//server/share", "  " + BS * 2 + "server" + BS + "share ",
    '"' + BS * 2 + "server" + BS + 'share"', BS * 2 + "?" + BS + "UNC" + BS + "server" + BS + "share", "'//server/share'",
])
def test_network_paths_detected(value):
    assert gs.is_network_path(value) is True


@pytest.mark.parametrize("value", ["C:" + BS + "Games", "D:/Games/Rust", "games" + BS + "rust", "", "  ",
                                   BS * 2 + "?" + BS + "C:" + BS + "Games"])
def test_local_paths_not_network(value):
    assert gs.is_network_path(value) is False


def _guard(real):
    def wrapper(self, *a, **kw):
        if str(self).startswith(BS * 2) or str(self).startswith("//"):
            raise AssertionError("filesystem touched for a network path")
        return real(self, *a, **kw)
    return wrapper


def test_scan_custom_directories_skips_unc_without_touching_fs(monkeypatch, caplog):
    monkeypatch.setattr(Path, "exists", _guard(Path.exists))
    monkeypatch.setattr(Path, "resolve", _guard(Path.resolve))
    scanner = gs.GameScanner.__new__(gs.GameScanner)
    with caplog.at_level("WARNING"):
        assert scanner.scan_custom_directories([BS * 2 + "evil" + BS + "share", "//evil/share"]) == []
    assert "evil" in caplog.text


def test_add_game_directory_rejects_unc_with_400(monkeypatch):
    monkeypatch.setattr(Path, "exists", _guard(Path.exists))

    async def body():
        return {"path": BS * 2 + "evil" + BS + "share"}

    owner = SimpleNamespace(settings={})
    resp = asyncio.run(s.SentinelSupervisor.handle_add_game_directory(owner, SimpleNamespace(json=body)))
    assert resp.status == 400
    assert json.loads(resp.text)["status"] == "error"
