"""POST /api/sync builds the catalog once (it used to rebuild it twice and log "Built catalog" twice)."""
import asyncio
import json
import os as _os
_os.environ["SENTINEL_NO_BROWSER"] = "1"
import unittest
from types import SimpleNamespace
from unittest import mock

import sentinel_service as s


class SyncBuildsCatalogOnce(unittest.TestCase):
    def test_one_rebuild_and_the_same_payload(self):
        fetcher = s.CAMPAIGNS_FETCHER
        owner = SimpleNamespace(broadcast_ws=mock.AsyncMock())
        with mock.patch.object(fetcher, "_build_catalog") as build, \
                mock.patch.object(fetcher, "_load_installed_games", return_value=[]), \
                mock.patch.object(fetcher, "_cached_campaigns", [{"gameDisplayName": "A"}, {"gameDisplayName": "B"}]), \
                mock.patch.object(fetcher, "_cached_catalog", [{"has_drops": True}, {"has_drops": False}, {"has_drops": True}]):
            resp = asyncio.run(s.SentinelSupervisor.handle_sync(owner, SimpleNamespace()))
        self.assertEqual(build.call_count, 1)
        body = json.loads(resp.text)
        self.assertEqual((body["status"], body["synced"], body["active_drops_count"], body["total_catalog"]), ("ok", True, 2, 3))
        self.assertEqual(body["message"], "Синхронизировано 2 действующих раздач Twitch")
        owner.broadcast_ws.assert_awaited_once()

    def test_sync_active_drops_alone_still_rebuilds(self):
        fetcher = s.CAMPAIGNS_FETCHER
        with mock.patch.object(fetcher, "_build_catalog") as build:
            fetcher.sync_active_drops()
        self.assertEqual(build.call_count, 1)


if __name__ == "__main__":
    unittest.main()
