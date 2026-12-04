"""Campaigns whose rewards include Twitch badges or emotes. The engine skipped them all (enable_badges_emotes, off by
default, with no switch in the app), and the queue said "requires linking". Live 2026-12-04: The Witcher 3 Wild Hunt
Remastered, "TW3WHR Winter Drops Fest" (Geralt and Ciri chat badges, nothing to link) was queued #1 and never farmed.
Now: a badge campaign of a queued game is farmed; the "farm_badge_campaigns" switch farms them for every game."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from engine_flags import apply_engine_flags
from inventory import DropsCampaign
from utils import campaign_farmability


class _Campaign(DropsCampaign):
    finished = False  # a running campaign with drops left; no drop objects needed


def campaign(game: str, *, badge: bool, priority=(), farm_badges=False, linked=False):
    camp = _Campaign.__new__(_Campaign)
    inventory = [SimpleNamespace(game=SimpleNamespace(name=game))]
    settings = SimpleNamespace(enable_badges_emotes=farm_badges, priority=list(priority))
    camp._twitch = SimpleNamespace(settings=settings, inventory=inventory)
    camp.__dict__["has_badge_or_emote"] = badge
    camp.game = SimpleNamespace(name=game)
    camp.linked = linked
    now = datetime.now(timezone.utc)
    camp.starts_at, camp.ends_at, camp._valid = now - timedelta(days=1), now + timedelta(days=5), True
    camp.can_earn_within = lambda _stamp: camp.eligible
    return camp


class BadgeCampaignEligibility(unittest.TestCase):
    def test_a_queued_game_farms_its_badge_campaign(self):
        self.assertTrue(campaign("The Witcher 3: Wild Hunt Remastered", badge=True,
                                 priority=["The Witcher 3: Wild Hunt Remastered"]).eligible)

    def test_a_badge_campaign_outside_the_queue_stays_skipped(self):
        self.assertFalse(campaign("Chess", badge=True, priority=["Rust"]).eligible)

    def test_the_switch_farms_badge_campaigns_of_every_game(self):
        self.assertTrue(campaign("Chess", badge=True, priority=["Rust"], farm_badges=True).eligible)

    def test_campaigns_without_badges_are_unchanged(self):
        self.assertTrue(campaign("Chess", badge=False).eligible)

    def test_the_queue_match_is_the_exact_one(self):
        # "World of Tanks" in the queue does not open a World of Tanks Console badge campaign
        camp = campaign("World of Tanks Console", badge=True, priority=["World of Tanks"])
        camp._twitch.inventory.append(SimpleNamespace(game=SimpleNamespace(name="World of Tanks")))
        self.assertFalse(camp.eligible)


class BadgeCampaignReason(unittest.TestCase):
    def test_a_skipped_badge_campaign_says_why_and_not_linking(self):
        ok, reason = campaign_farmability(campaign("Chess", badge=True))
        self.assertFalse(ok)
        self.assertIn("значки", reason)
        self.assertNotIn("привязк", reason)


class BadgeSwitchReachesTheEngine(unittest.TestCase):
    def test_the_saved_switch_is_applied_to_the_client(self):
        client = SimpleNamespace(settings=SimpleNamespace(enable_badges_emotes=False))
        apply_engine_flags(client, {"farm_badge_campaigns": True})
        self.assertTrue(client.settings.enable_badges_emotes)
        apply_engine_flags(client, {})
        self.assertFalse(client.settings.enable_badges_emotes, "off by default")


if __name__ == "__main__":
    unittest.main()
