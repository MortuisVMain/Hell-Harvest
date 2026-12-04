"""A queue or exclusion entry that is the exact name of a game Twitch lists means that game only.
Live 2026-12-04: "World of Tanks" in the queue (priority only) farmed World of Tanks Console and World of Tanks: HEAT,
and excluding "World of Tanks Console" would have excluded World of Tanks too (smart_game_match is a prefix match)."""
import inspect
import unittest
from types import SimpleNamespace

import sentinel_service as s
import twitch
from utils import clean_title, known_game_titles, list_entry_matches

KNOWN = {clean_title(n) for n in ("World of Tanks", "World of Tanks Console", "World of Tanks: HEAT", "Hunt: Showdown 1896")}


class ListEntryMatch(unittest.TestCase):
    def test_a_real_game_name_takes_that_game_only(self):
        self.assertTrue(list_entry_matches("World of Tanks", "World of Tanks", KNOWN))
        for other in ("World of Tanks Console", "World of Tanks: HEAT", "World of Tanks Blitz"):
            self.assertFalse(list_entry_matches(other, "World of Tanks", KNOWN), other)

    def test_excluding_a_variant_keeps_the_main_game(self):
        self.assertFalse(list_entry_matches("World of Tanks", "World of Tanks Console", KNOWN))
        self.assertTrue(list_entry_matches("World of Tanks Console", "world of tanks console", KNOWN))

    def test_an_entry_that_names_no_listed_game_stays_fuzzy(self):
        # an older short entry still finds the full title
        self.assertTrue(list_entry_matches("Hunt: Showdown 1896", "Hunt: Showdown", KNOWN))
        self.assertFalse(list_entry_matches("Path of Exile 2", "Path of Exile", KNOWN))

    def test_without_known_games_it_is_the_old_matching(self):
        self.assertTrue(list_entry_matches("World of Tanks Console", "World of Tanks", set()))

    def test_mark_excluded_uses_it(self):
        g = {"name": "World of Tanks", "farmable": True}
        s.mark_excluded(g, ["World of Tanks Console"], KNOWN)
        self.assertEqual(g, {"name": "World of Tanks", "farmable": True})

    def test_known_titles_come_from_the_engine_inventory(self):
        # the engine and the service both use the inventory: a game only the public catalog lists is no "known" title
        inv = [SimpleNamespace(game=SimpleNamespace(name="World of Tanks Console")), SimpleNamespace(game=None)]
        titles = known_game_titles(inv)
        self.assertEqual(titles, {"world of tanks console"})
        # the exclusion "World of Tanks" then stays fuzzy and excludes the Console, the same in the UI mark
        g = {"name": "World of Tanks Console", "farmable": True}
        s.mark_excluded(g, ["World of Tanks"], titles)
        self.assertFalse(g["farmable"])

    def test_no_queue_or_exclusion_check_is_left_on_the_plain_fuzzy_match(self):
        src = inspect.getsource(twitch)
        for old in ("smart_game_match(name, p)", "smart_game_match(gname, ex)", "smart_game_match(game.name, ex)",
                    "smart_game_match(c.game.name, entry)", "smart_game_match(cg_name, p_name)"):
            self.assertNotIn(old, src)


if __name__ == "__main__":
    unittest.main()
