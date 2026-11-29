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

    def test_the_watch_loop_sends_it_every_beat_when_points_are_on(self):
        src = inspect.getsource(twitch.Twitch._watch_loop)
        beat = src[src.index("await channel.send_watch()"):src.index("_watch_tick_counter += 1")]
        self.assertIn("_send_watch_spade()", beat)
        self.assertIn("claim_channel_points_enabled", beat)


if __name__ == "__main__":
    unittest.main()
