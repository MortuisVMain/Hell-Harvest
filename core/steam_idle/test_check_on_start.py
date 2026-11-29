"""After every start the Steam IDLE tab said "Community session: not checked yet" until the user pressed "Check" (live
2026-11-28). The service now asks once by itself; Steam may still be starting, so a refusal is retried for a while."""
import unittest

from steam_idle.controller import RESUME_RETRY, RESUME_WINDOW, SteamClient
from steam_idle.test_controller import ACCOUNT, Env


class CheckOnStart(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await self.env.ctl.shutdown()

    async def test_the_session_is_checked_once_at_start(self):
        self.env = Env()
        self.assertTrue(await self.env.ctl.check_on_start())
        await self.env.ctl._check_task
        self.assertEqual(self.env.ctl._session, "signed_in")
        self.assertEqual(len(self.env.status_calls), 1)

    async def test_steam_still_starting_is_waited_for(self):
        self.env = Env(client=SteamClient(False, 0))

        def steam_up():
            if len(self.env.sleeps) == 2:
                self.env.client = SteamClient(True, ACCOUNT)
        self.env.on_sleep = steam_up
        self.assertTrue(await self.env.ctl.check_on_start())
        self.assertEqual(self.env.sleeps, [RESUME_RETRY, RESUME_RETRY])

    async def test_steam_never_up_gives_up_after_the_window(self):
        self.env = Env(client=SteamClient(False, 0))
        self.assertFalse(await self.env.ctl.check_on_start())
        self.assertLessEqual(len(self.env.sleeps), int(RESUME_WINDOW // RESUME_RETRY))
        self.assertEqual(self.env.status_calls, [])

    async def test_a_module_turned_off_checks_nothing(self):
        self.env = Env(module_enabled=False)
        self.assertFalse(await self.env.ctl.check_on_start())
        self.assertEqual((self.env.sleeps, self.env.status_calls), ([], []))

    async def test_a_known_session_is_not_asked_again(self):
        # the resumed farm (or the user) checked it already
        self.env = Env()
        self.env.signed_in()
        self.assertFalse(await self.env.ctl.check_on_start())
        self.assertEqual(self.env.status_calls, [])


if __name__ == "__main__":
    unittest.main()
