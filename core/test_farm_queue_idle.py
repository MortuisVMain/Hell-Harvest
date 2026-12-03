"""Farm queue fixes: a drop that hit the extra-minutes cap stays out across inventory reloads, a drop that cannot finish
before its campaign ends is not picked, the deadline line is logged even with toasts off, idle polling backs off, and an
unchanged catalog is not rebuilt. Synthetic data; real engine objects built from GQL-shaped dicts."""
import os as _os
_os.environ["SENTINEL_NO_BROWSER"] = "1"
import asyncio
import copy
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import twitch
import twitch_catalog as tc
from constants import CAPPED_DROP_MEMORY, MAX_EXTRA_MINUTES
import inventory
from inventory import DropsCampaign
from settings import Settings
from test_reward_progress import Args
from utils import IdleBackoff


def iso(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def payload(camp_id="c1", drop_id="d1", required=60, current=10, ends_hours=240, game="G", game_id=7):
    return {
        "id": camp_id, "name": camp_id, "status": "ACTIVE", "self": {"isAccountConnected": True},
        "game": {"id": game_id, "displayName": game},
        "startAt": iso(-48), "endAt": iso(ends_hours),
        "timeBasedDrops": [{
            "id": drop_id, "name": drop_id, "requiredMinutesWatched": required,
            "startAt": iso(-48), "endAt": iso(ends_hours),
            "benefitEdges": [{"benefit": {"id": drop_id + "_b", "name": drop_id, "distributionType": "DIRECT_ENTITLEMENT"}}],
            "self": {"currentMinutesWatched": current, "isClaimed": False},
        }],
    }


class EngineCase(unittest.TestCase):
    def setUp(self):
        patches = [mock.patch.object(inventory, "_CONFIRMED_CLAIMED_DROPS", set()),   # not the user's saved claims
                   mock.patch.object(inventory, "_RECORDED_CLAIMS", set())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.engine = twitch.Twitch(Settings(Args()))
        self.engine.print = lambda *a, **k: None
        self.engine.change_state = mock.Mock()

    def camp(self, **kw):
        return DropsCampaign(self.engine, payload(**kw), {})


class CappedDropsSurviveReloads(EngineCase):
    def cap(self, **kw):
        camp = self.camp(**kw)
        drop = next(iter(camp.drops))
        drop.extra_current_minutes = MAX_EXTRA_MINUTES - 1
        self.assertTrue(drop._bump_minutes(None), "the 15th extra minute reaches the cap")
        return drop

    def test_a_reloaded_capped_drop_is_not_earnable_and_the_campaign_is_not_picked(self):
        self.cap()
        reloaded = self.camp()   # the hourly inventory fetch builds fresh objects: extra_current_minutes is 0 again
        self.assertFalse(reloaded.can_earn())
        self.assertFalse(reloaded.can_earn_within(datetime.now(timezone.utc) + timedelta(hours=1)))

    def test_real_progress_makes_the_drop_earnable_again(self):
        self.cap()
        self.assertTrue(self.camp(current=11).can_earn(), "Twitch reported new minutes")

    def test_the_cap_is_forgotten_after_six_hours(self):
        self.cap()
        later = twitch.time() + 6 * 3600 + 1
        with mock.patch.object(twitch, "time", return_value=later):
            self.assertTrue(self.camp().can_earn())

    def test_still_remembered_just_before_six_hours(self):
        self.cap()
        almost = twitch.time() + 6 * 3600 - 60
        with mock.patch.object(twitch, "time", return_value=almost):
            self.assertFalse(self.camp().can_earn())

    def test_a_claim_forgets_the_cap(self):
        drop = self.cap()
        drop._claim = mock.AsyncMock(return_value=1)
        with mock.patch("notifications.NOTIFIER.notify", return_value=True), mock.patch("builtins.open", mock.mock_open()):
            asyncio.run(drop.claim())
        self.assertNotIn(drop.id, self.engine.capped_drops)

    def test_another_drop_is_not_affected(self):
        self.cap()
        self.assertTrue(self.camp(camp_id="c2", drop_id="d2").can_earn())


class UnreachableDrops(EngineCase):
    def channel_for(self, camp):
        return SimpleNamespace(game=camp.game, id=1, available_campaign_ids=set(), drops_enabled=True)

    def setUp(self):
        super().setUp()
        # A: 30 minutes to watch but the campaign closes in 10 minutes. B: 120 minutes, plenty of time.
        self.a = self.camp(camp_id="a", drop_id="da", required=30, current=0, ends_hours=10 / 60)
        self.b = self.camp(camp_id="b", drop_id="db", required=120, current=0, ends_hours=240)
        self.engine.inventory = [self.a, self.b]
        self.engine.wanted_games = [self.a.game]

    def test_the_unreachable_campaign_is_skipped_for_the_next_one(self):
        self.assertIs(self.engine.get_active_campaign(self.channel_for(self.a)), self.b)

    def test_a_forced_game_is_still_farmed(self):
        self.engine.forced_game = "G"
        self.assertIs(self.engine.get_active_campaign(self.channel_for(self.a)), self.a)

    def test_an_only_unreachable_campaign_gives_nothing(self):
        self.engine.inventory = [self.a]
        self.assertIsNone(self.engine.get_active_campaign(self.channel_for(self.a)))


class QueueDeadlineLine(EngineCase):
    def test_logged_once_per_campaign_even_when_the_toast_is_not_sent(self):
        late = self.camp(camp_id="late", required=120, current=0, ends_hours=1)
        with mock.patch("notifications.NOTIFIER.notify", return_value=False) as notify:
            with self.assertLogs("TwitchDrops", level="INFO") as first:
                self.engine._notify_queue_deadlines(["G"], [late])
            self.assertTrue(any("Queue deadline" in line for line in first.output), first.output)
            with self.assertLogs("TwitchDrops", level="INFO") as second:
                self.engine._notify_queue_deadlines(["G"], [late])
                twitch.logger.info("sentinel")
            self.assertFalse(any("Queue deadline" in line for line in second.output), "no spam on the next cycle")
            self.assertEqual(notify.call_count, 2)


class IdleBackoffSteps(unittest.TestCase):
    def test_waits_back_off_and_stay_at_the_top(self):
        b = IdleBackoff()
        got = []
        for _ in range(6):
            got.append(b.current())
            b.advance()
        self.assertEqual(got, [120, 300, 600, 900, 900, 900])

    def test_reset_starts_over(self):
        b = IdleBackoff()
        b.advance(); b.advance()
        b.reset()
        self.assertEqual(b.current(), 120)

    def test_the_engine_has_one(self):
        self.assertIsInstance(twitch.Twitch(Settings(Args()))._idle_backoff, IdleBackoff)

    def test_the_idle_wait_does_not_reset_on_its_own_state_change(self):
        # change_state(IDLE) sets _state_change, so the first wait after it returns at once: a reset there kept the
        # backoff at 120 s forever. Only GAMES_UPDATE (something farmable) may reset it.
        import inspect
        src = inspect.getsource(twitch.Twitch._run)
        wait_block = src[src.index("timeout=self._idle_backoff.current()"):]
        wait_block = wait_block[:wait_block.index("await self._state_change.wait()")]
        self.assertNotIn("_idle_backoff.reset()", wait_block)
        self.assertIn("_idle_backoff.reset()", src[:src.index("timeout=self._idle_backoff.current()")])


class CappedDropsPrune(unittest.TestCase):
    def test_old_entries_go_when_a_new_drop_is_capped(self):
        t = twitch.Twitch(Settings(Args()))
        t.capped_drops = {"old": (0.0, 5)}
        with mock.patch.object(twitch, "time", return_value=CAPPED_DROP_MEMORY + 10.0):
            t.mark_drop_capped(SimpleNamespace(id="new", real_current_minutes=3))
        self.assertEqual(set(t.capped_drops), {"new"})


class CatalogPublishSkipsUnchanged(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.checked = 0

        class Fetcher:
            def set_first_party(inner, campaigns):
                self.calls.append(campaigns)
                return True

            def mark_checked(inner):
                self.checked += 1

        self.refresher = tc.CatalogRefresher(Fetcher())

    def note(self, campaigns):
        self.refresher.note_inventory(campaigns, now=0.0)

    @staticmethod
    def c(cid="a", status="ACTIVE", end=5):
        d = (datetime.now(timezone.utc) + timedelta(days=end)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"id": cid, "name": cid, "status": status, "startAt": "2026-01-01T00:00:00Z", "endAt": d,
                "game": {"id": "1", "displayName": "G"}, "self": {"isAccountConnected": True}, "timeBasedDrops": []}

    def test_an_unchanged_catalog_is_published_once(self):
        data = {"a": self.c()}
        self.note(copy.deepcopy(data)); self.refresher.publish()
        self.note(copy.deepcopy(data)); self.refresher.publish()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.checked, 1, "an unchanged check still refreshes the catalog time the UI shows")

    def test_an_added_drop_is_published(self):
        a = self.c()
        self.note({"a": a}); self.refresher.publish()
        b = copy.deepcopy(a); b["timeBasedDrops"] = [{"id": "d9", "requiredMinutesWatched": 60}]
        self.note({"a": b}); self.refresher.publish()
        self.assertEqual(len(self.calls), 2)

    def test_the_fetcher_moves_only_its_time_on_mark_checked(self):
        import campaigns_fetcher as cf
        f = cf.CampaignsFetcher.__new__(cf.CampaignsFetcher)
        f._cached_campaigns, f._last_fetch_time = [], 0
        f.mark_checked()
        self.assertEqual(f._last_fetch_time, 0, "no catalog yet: nothing to call fresh")
        f._cached_campaigns = [{"id": "x"}]
        f.mark_checked()
        self.assertGreater(f._last_fetch_time, 0)

    def test_a_changed_status_end_or_id_set_is_published(self):
        self.note({"a": self.c()}); self.refresher.publish()
        self.note({"a": self.c(end=6)}); self.refresher.publish()
        self.note({"a": self.c(end=6, status="EXPIRED")}); self.refresher.publish()
        self.note({"a": self.c(end=6), "b": self.c("b")}); self.refresher.publish()
        self.assertEqual(len(self.calls), 4)

    def test_a_failed_publish_is_retried(self):
        class Failing:
            def set_first_party(inner, campaigns):
                return False
        r = tc.CatalogRefresher(Failing())
        r.note_inventory({"a": self.c()}, now=0.0)
        with mock.patch.object(tc, "publish_first_party", wraps=tc.publish_first_party) as pub:
            r.publish(); r.publish()
        self.assertEqual(pub.call_count, 2)


if __name__ == "__main__":
    unittest.main()
