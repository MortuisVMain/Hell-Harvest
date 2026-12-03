"""Lost sign-ins: announced once when a source that had an account is now known to be signed out."""
import json
import shutil
import tempfile
import os as _os
_os.environ["SENTINEL_NO_BROWSER"] = "1"
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import sentinel_service as s
from signin_watch import SignInWatch, lost_signins, lost_text


class LostSignins(unittest.TestCase):
    def test_only_a_known_sign_out_after_an_account_counts(self):
        prev = {"twitch": "mortuis", "epic": "me@x", "gog": None, "fab": "me"}
        cur = {"twitch": None, "epic": "me@x", "gog": None}  # fab unknown now: not a loss
        self.assertEqual(lost_signins(prev, cur), [("twitch", "mortuis")])

    def test_text_names_the_service_and_the_consequence(self):
        self.assertEqual(lost_text("epic", "me@x"), "Слетел вход в Epic Games (me@x): раздачи Epic не забираются. Войдите снова.")
        self.assertIn("Steam IDLE остановлен", lost_text("steam_idle", "Steam IDLE"))


class Watch(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="signin_"))
        self.store = self.dir / "signin_state.json"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_loss_is_reported_once_and_a_new_sign_in_rearms_it(self):
        w = SignInWatch(self.store)
        self.assertEqual(w.observe({"epic": "me"}), [])
        self.assertEqual(w.observe({"epic": None}), [("epic", "me")])
        self.assertEqual(w.observe({"epic": None}), [], "still signed out: said already")
        w.observe({"epic": "me"})
        self.assertEqual(w.observe({"epic": None}), [("epic", "me")])

    def test_a_loss_while_the_app_was_closed_is_reported_at_the_next_start(self):
        SignInWatch(self.store).observe({"twitch": "mortuis", "gog": "g"})
        self.assertEqual(json.loads(self.store.read_text(encoding="utf-8")), {"twitch": "mortuis", "gog": "g"})
        restarted = SignInWatch(self.store)
        self.assertEqual(restarted.observe({"twitch": None}), [("twitch", "mortuis")])
        self.assertEqual(restarted.observe({"gog": None}), [("gog", "g")], "unknown sources keep their last value")

    def test_unreadable_state_starts_empty(self):
        self.store.write_text("{broken", encoding="utf-8")
        with self.assertLogs("TwitchDrops", level="WARNING"):
            w = SignInWatch(self.store)
        self.assertEqual(w.observe({"epic": None}), [])


class SteamIdleSignin(unittest.TestCase):
    """A Steam Community session that was signed in and then checks as signed out is a lost sign-in; never signed in is not."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="signin_steam_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.watch = SignInWatch(self.dir / "signin_state.json")

    def snapshot(self, farm_state, session):
        owner = SimpleNamespace(
            giveaways=SimpleNamespace(_read_inventory_sync=lambda: ({}, [])),
            steam_idle=SimpleNamespace(farm_state=lambda: farm_state, community_session=lambda: session))
        with mock.patch.object(s.STATE_BRIDGE, "oauth_code", None), mock.patch.object(s.STATE_BRIDGE, "username", ""):
            return s.SentinelSupervisor.signin_snapshot(owner)

    def test_signed_in_then_signed_out_is_reported_once(self):
        self.assertEqual(self.watch.observe(self.snapshot("idle", "signed_in")), [])
        self.assertEqual(self.watch.observe(self.snapshot("idle", "signed_out")), [("steam_idle", "Steam IDLE")])
        self.assertEqual(self.watch.observe(self.snapshot("idle", "signed_out")), [])

    def test_never_signed_in_is_not_reported(self):
        for session in ("unknown", "signed_out", "signed_out", "checking", "error"):
            self.assertEqual(self.watch.observe(self.snapshot("idle", session)), [])

    def test_a_check_in_progress_or_failing_is_not_a_sign_out(self):
        self.watch.observe(self.snapshot("idle", "signed_in"))
        for session in ("checking", "error", "login_open", "unknown"):
            self.assertEqual(self.watch.observe(self.snapshot("idle", session)), [])

    def test_the_farm_needing_login_still_counts(self):
        self.watch.observe(self.snapshot("farming", "signed_in"))
        self.assertEqual(self.watch.observe(self.snapshot("needs_login", "signed_in")), [("steam_idle", "Steam IDLE")])


if __name__ == "__main__":
    unittest.main()
