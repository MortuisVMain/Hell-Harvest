"""A game both queued and excluded is never farmed (the engine skips excluded games), but the queue showed it as running.
Live 2026-11-28: World of Tanks #68 "идёт · 4 дропа" while the engine farmed Albion #83 and later waited for nothing."""
import inspect
import unittest

import sentinel_service as s


class ExcludedGameIsNotFarmable(unittest.TestCase):
    def test_an_excluded_game_says_so(self):
        g = {"name": "World of Tanks", "farmable": True}
        s.mark_excluded(g, ["World of Tanks"])
        self.assertEqual((g["farmable"], g["not_farmable_reason"]), (False, "в исключениях: не фармится"))

    def test_the_same_name_matching_as_the_engine(self):
        g = {"name": "World of Tanks"}
        s.mark_excluded(g, ["world of tanks"])
        self.assertFalse(g["farmable"])

    def test_other_games_are_untouched(self):
        g = {"name": "Albion Online", "farmable": True}
        s.mark_excluded(g, ["World of Tanks"])
        self.assertEqual(g, {"name": "Albion Online", "farmable": True})

    def test_a_game_taken_out_of_the_exclusions_loses_the_mark(self):
        # the catalog dicts are cached between polls: the mark must not outlive the exclusion
        g = {"name": "World of Tanks"}
        s.mark_excluded(g, ["World of Tanks"])
        s.mark_excluded(g, [])
        self.assertNotIn("farmable", g)
        self.assertNotIn("not_farmable_reason", g)

    def test_the_state_marks_every_catalog_game(self):
        src = inspect.getsource(s.SentinelSupervisor.get_full_state)
        self.assertIn("mark_excluded(g, excluded, known_titles)", src)


if __name__ == "__main__":
    unittest.main()
