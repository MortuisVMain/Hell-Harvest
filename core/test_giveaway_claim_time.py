"""The giveaways engine writes claim times in local time (giveaways_engine/src/util.js `datetime`). They were read as UTC, so a
claim at 21:21 in UTC+3 showed as the next day (live 2026-11-28: Dead Age 2 claimed on the 28th listed as "29 нояб.")."""
import unittest
from datetime import datetime

import giveaways_controller as gc


class ClaimTime(unittest.TestCase):
    def test_an_engine_time_is_local_time(self):
        got = gc.claim_time("2026-11-28 21:21:45.176")
        self.assertEqual(got.timestamp(), datetime(2026, 11, 28, 21, 21, 45, 176000).timestamp())
        self.assertIsNotNone(got.tzinfo, "an aware time, so its ISO text carries the real offset")

    def test_seconds_and_date_only_forms(self):
        self.assertEqual(gc.claim_time("2026-11-28 21:21:45").timestamp(), datetime(2026, 11, 28, 21, 21, 45).timestamp())
        self.assertEqual(gc.claim_time("2026-11-28").timestamp(), datetime(2026, 11, 28).timestamp())

    def test_an_unreadable_time_is_the_epoch(self):
        self.assertEqual(gc.claim_time("").timestamp(), 0)
        self.assertEqual(gc.claim_time("yesterday").timestamp(), 0)


if __name__ == "__main__":
    unittest.main()
