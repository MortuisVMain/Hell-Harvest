"""A forced game goes back to the queue when there is nothing left to farm: all its drops claimed, or no campaign for it at
all. The second case had no exit: the engine watched a stream with no drops until the user cancelled by hand."""
import os as _os
_os.environ["SENTINEL_NO_BROWSER"] = "1"
import unittest
from types import SimpleNamespace

import twitch


def camp(game, finished=False):
    return SimpleNamespace(game=SimpleNamespace(name=game), finished=finished)


def engine(inventory):
    tw = object.__new__(twitch.Twitch)
    tw.inventory = inventory
    return tw


class ForcedGameExit(unittest.TestCase):
    def test_a_game_with_drops_left_stays_forced(self):
        self.assertIsNone(engine([camp("Albion Online"), camp("World of Tanks")])._forced_exit_reason("Albion Online"))

    def test_all_drops_claimed_returns_to_the_queue(self):
        reason = engine([camp("HITMAN", finished=True)])._forced_exit_reason("HITMAN")
        self.assertIn("100%", reason)

    def test_no_campaign_for_the_game_returns_to_the_queue(self):
        reason = engine([camp("Albion Online")])._forced_exit_reason("Hunt: Showdown 1896")
        self.assertIn("нет кампании", reason)

    def test_an_inventory_not_loaded_yet_keeps_the_choice(self):
        # right after start the inventory is still empty: the choice is not thrown away before it could be checked
        self.assertIsNone(engine([])._forced_exit_reason("Albion Online"))


if __name__ == "__main__":
    unittest.main()
