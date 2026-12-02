"""A page left open without the API token (an old tab, a second copy) polls every few seconds: the refusal is logged once,
then at most once per REFUSAL_LOG_EVERY with how many were skipped, not 2 lines every 5 s (live 2026-11-28: 344 lines)."""
import unittest

import sentinel_service as s


class RefusalLog(unittest.TestCase):
    def test_first_refusal_is_logged_repeats_are_counted_and_summed_later(self):
        log = s.RefusalLog()
        self.assertEqual(log.note("GET /api/state", 0.0), "Refused GET /api/state: missing or wrong API token")
        for t in range(5, 300, 5):
            self.assertIsNone(log.note("GET /api/state", float(t)))
        later = log.note("GET /api/state", s.REFUSAL_LOG_EVERY + 1.0)
        self.assertEqual(later, "Refused GET /api/state: missing or wrong API token (59 more since the last line)")
        self.assertIsNone(log.note("GET /api/state", s.REFUSAL_LOG_EVERY + 6.0))

    def test_each_path_has_its_own_first_line(self):
        log = s.RefusalLog()
        self.assertIsNotNone(log.note("GET /api/state", 0.0))
        self.assertIsNotNone(log.note("GET /ws", 0.0))

    def test_paths_are_capped_expired_entries_go_first_then_everything(self):
        log = s.RefusalLog()
        for i in range(s.REFUSAL_LOG_MAX_KEYS):
            log.note(f"GET /scan/{i}", 0.0)
        log.note("GET /new", s.REFUSAL_LOG_EVERY + 1.0)  # all old entries are past the throttle window
        self.assertEqual(set(log._last), {"GET /new"})
        for i in range(s.REFUSAL_LOG_MAX_KEYS):
            log.note(f"GET /scan/{i}", s.REFUSAL_LOG_EVERY + 2.0)  # all inside the window: cleared, not grown
        self.assertLessEqual(len(log._last), s.REFUSAL_LOG_MAX_KEYS)
        self.assertLessEqual(len(log._skipped), s.REFUSAL_LOG_MAX_KEYS)


if __name__ == "__main__":
    unittest.main()
