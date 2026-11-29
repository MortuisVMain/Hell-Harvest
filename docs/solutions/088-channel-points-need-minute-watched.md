# 088. Channel Points Stopped: Drops Count the Video, Points Count Only "minute-watched"

## Symptom

After 26 Nov 2026 no bonus chest was claimed and the "Collect channel bonus points" tile stayed at "+0". The channels the
engine watched for hours had a points balance of 0 (`ChannelPointsContext` → `community.channel.self.communityPoints`),
while drops kept progressing and being claimed on the same channels. Points were enabled on those channels.

## Cause

The engine "watches" by fetching the HLS playlist and HEAD-requesting its chunks (`Channel.send_watch`). Twitch counts that
for drops. Channel points are credited only for the `minute-watched` spade event a real player sends; the engine had the
code (`Stream.spade_payload`, `_send_watch_spade`, `_send_watch_gql`) but never called it, in any version since 3.0.

Chests still came while the app used the TV login (before 4.4.2): Twitch apparently credited that client's playback. With
the Android login it does not, so the missing event became visible.

The old payload did not work either: sent once a minute in its long shape (client_time, hidden, muted, logged_in, … and no
`player`), it earned 0 in 7 minutes on a live channel.

## Fix

`Stream._watch_payload` sends the shape a working points miner (Twitch-Channel-Points-Miner-v2) sends:
`channel_id, broadcast_id, player: "site", user_id, live, channel` (+ `game, game_id`), base64 JSON POSTed to the spade
URL scraped from the channel page. `Twitch._send_points_beat(channel)` sends it with every good watch beat of the drops
loop and the reward campaign loop, while point collection is on; a refused event is logged once.

Live check on the Android login (2026-11-29): the old shape 0 points in 7 min; the new shape +10 at 5 min, and the app
then claimed a chest (+50) on the watched channel within a minute.

## How to check

- Read the balance: `ChannelPointsContext` with `channelLogin`, `community.channel.self.communityPoints.balance`; it must
  grow by 10 every ~5 minutes of watching (more with multipliers).
- `core/test_points_watch_event.py`: payload shape, both loops send the beat, off means off, one warning on refusal.

## Don't

- Don't treat "drops progress" as proof the stream is watched for points: they are credited by different signals.
- Don't drop the event to "save requests": it is one small POST per 20 s beat, and without it points never grow.
