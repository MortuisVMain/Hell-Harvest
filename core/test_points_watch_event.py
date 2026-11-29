"""Channel points stopped after 26 Nov: the engine never sent the "minute-watched" event, the only thing Twitch credits
points for (playback alone advances drops, not points). Live 2026-11-29, android login: the event in the old shape, once a
minute, earned 0 in 7 min; the shape a working points miner sends (player "site"), every watch beat, earned +10 at 5 min."""
import inspect
import json
import unittest
from base64 import b64decode
from types import SimpleNamespace

import channel as ch
import twitch


def stream():
    tw = SimpleNamespace(_auth_state=SimpleNamespace(user_id=118872280), settings=SimpleNamespace(available_drops_check=False))
    chan = SimpleNamespace(id=6670, _login="somestreamer", _twitch=tw)
    return ch.Stream(chan, id=123456, game={"id": "21779", "name": "Albion Online"}, viewers=10, title="t")


class MinuteWatchedEvent(unittest.TestCase):
    def test_the_event_has_the_shape_twitch_credits(self):
        (event,) = json.loads(b64decode(stream().spade_payload["data"]))
        self.assertEqual(event["event"], "minute-watched")
        props = event["properties"]
        self.assertEqual(props["player"], "site")
        self.assertEqual((props["channel_id"], props["broadcast_id"], props["channel"], props["user_id"]),
                         ("6670", "123456", "somestreamer", 118872280))
        self.assertIs(props["live"], True)

    def test_the_drops_beat_and_the_reward_beat_both_send_it(self):
        loop = inspect.getsource(twitch.Twitch._watch_loop)
        beat = loop[loop.index("await channel.send_watch()"):loop.index("_watch_tick_counter += 1")]
        self.assertIn("_send_points_beat(channel)", beat)
        reward = inspect.getsource(twitch.Twitch._reward_tick)
        self.assertIn("_send_points_beat(channel)", reward)


class PointsBeat(unittest.IsolatedAsyncioTestCase):
    def engine(self, enabled=True, accepted=True):
        tw = object.__new__(twitch.Twitch)
        tw.claim_channel_points_enabled = enabled
        self.sent = []

        async def spade():
            self.sent.append(1)
            return accepted
        return tw, SimpleNamespace(name="somestreamer", _send_watch_spade=spade)

    async def test_sent_when_points_are_on(self):
        tw, chan = self.engine()
        await tw._send_points_beat(chan)
        self.assertEqual(self.sent, [1])

    async def test_not_sent_when_points_are_off(self):
        tw, chan = self.engine(enabled=False)
        await tw._send_points_beat(chan)
        self.assertEqual(self.sent, [])

    async def test_a_refused_event_is_reported_once(self):
        tw, chan = self.engine(accepted=False)
        with self.assertLogs("TwitchDrops", level="WARNING") as logs:
            await tw._send_points_beat(chan)
            await tw._send_points_beat(chan)
        self.assertEqual(len([r for r in logs.records if r.levelname == "WARNING"]), 1)


if __name__ == "__main__":
    unittest.main()
