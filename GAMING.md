# Gaming mode

PeakCut was built for talk: it reads a transcript and picks moments from it. A
gaming stream is mostly not talk — it is a game, a facecam, and a streamer
reacting. Three changes make it work on those streams.

## 1. It knows which game it is

`studio/games.py` reads the game from the stream's title, the video's title, the
channel name, or the game the creator set. Twenty-three games are known by name,
including GTA VI, GTA V, Fortnite, Minecraft, Valorant, Elden Ring, Palworld,
Helldivers 2, Cyberpunk 2077, Marvel Rivals, The Finals, Rocket League and more.

When the game is known, two things change.

**The AI is told what it is looking at** (`GAME_RULES` in `studio/brain.py`):

```
This stream is Grand Theft Auto VI. Pick the moments that only mean something with that
game in mind:
- A play, a death, a jump scare, a glitch, a discovery, or the streamer reacting to one.
- The hook is what was said at that moment, or, if nothing was said, the name of what
  happened in two or three words ("1 VS 3", "THE SHOT", "HE GOT ME", "CLUTCH"). Never a
  sentence that needs the game explained.
- The title names the game when the clip is about it.
- The hashtags include GTA6, GTA6Game, ViceCity, RockstarGames, GTA6Launch.
```

**Every post carries the game's tags** (`_tidy` in `studio/brain.py`), whatever
the AI wrote for itself: `#GTA6`, `#GTA6Game`, `#ViceCity`, `#RockstarGames`,
`#GTA6Launch` for GTA VI; `#GTA5`, `#GTAOnline`, `#GTA5RP` for GTA V. People
search for the game, not for "gaming".

The game is a hint for the copy, never a filter. A stream whose title says GTA 6
but which is really a chat stream still gets clips; they just carry GTA tags.

Where it is read from, in order:

| Where | What it looks at |
|---|---|
| the creator's Setup | the `game` field, if it is set |
| a live stream | the stream's own title — on launch night it says the game |
| a video | the video's title and the file's name |

The creator's own setting wins, so a GTA VI streamer can be pinned to GTA VI
even when a stream's title says nothing.

## 2. The crowd is counted as people

Twitch lets one person send fifty messages in a second. That one account is
not a crowd. Several people pasting the same short line is a different sign:
the watcher reads that kind of line, and it can open a moment on its own.

The chat reader now keeps the names as well as the count
(`studio/live.py`, `_chat`), and the two places that ask "did the chat react?"
use people instead of messages:

- the spike watcher (`_watch_spikes`): when the names can be read, the jump is
  counted in different people, so one person repeating an emote is not a crowd.
  How big that jump has to be is the creator's "jump that starts a check"
  percentage (60, the usual setting, means 60% above the last few minutes).
  The same watcher also reads the kind of line, on this machine: a laugh, hype,
  shock, a "clip it", or several people pasting the same short line. That can
  open a moment even when the room is not louder and not simply busier. It is
  compared with this channel's own recent chat, so a room that is always full
  of emotes does not stay triggered. The words are not kept.
  `PEAKCUT_CHAT_REACTIONS=0` turns that reading off and leaves the people count;
- the reaction judge (`judge_signals`): it is shown how many *people* were
  talking in each slice, so a bot storm does not look like a crowd.

If the names cannot be read, the old behaviour is kept — messages are counted
as messages.

YouTube and Kick have no anonymous IRC. For those live recordings PeakCut reads
the public chat the watch page already uses: YouTube's live-chat continuation,
and Kick's guest websocket (the Centrifugo feed Kick's own site asks for). No
developer account, no API key, no login. A person is counted by id when the
feed gives one, so one account repeating an emote is still not a crowd. The
words and the display names are not kept.

Both feeds are unofficial and can change or refuse the connection. A timeout,
a refusal, or a page that no longer matches is a short fault code
(`youtube_timeout`, `kick_http_403`, `youtube_format`, and the same kinds of
name for the other cases). PeakCut waits, then tries again, and the wait grows
up to a few minutes so a refusal is not hammered. Until chat answers, the
recording keeps using loudness and the quiet picture windows, exactly as it
did when those feeds were not read. `PEAKCUT_YOUTUBE_CHAT=0` or
`PEAKCUT_KICK_CHAT=0` turns that platform's reader off. The default is on.

A finished Twitch VOD or a YouTube livestream recording can still expose that
same public chat. PeakCut reads it once while picking moments, with no key and
no login, and keeps the same two signals: how busy the chat was, and the same
reaction labels, measured against that video's own baseline. The words are not
stored. Loudness is already part of that pick and is not measured a second time.
If the replay is missing, refused or cut short (including HTTP 429, which stops
the read), the pick continues without it. `PEAKCUT_VOD_CHAT=0` turns the replay
off. Kick has no replay reader here.

## 3. The facecam is found, and the game fills the screen

A gaming stream is a 16:9 game with a small webcam picture in one corner. PeakCut's
"blur" layout puts the whole 16:9 frame into a band with blurred fill above and
below — fine for a talking head, poor for a game, where the play is a thin strip
of the picture.

The default **Full Gameplay / TikTok** layout fits the complete game into the 1080x1920 frame with black bands,
separate positions for the hook and captions, and an optional facecam above the game. The earlier blurred
**Gameplay + facecam** layout remains available. [Layout and rendered comparison](docs/FULL_GAMEPLAY_TIKTOK.md)

To do that, PeakCut has to know where the webcam is. `studio/facecam.py` finds it
by the one thing a webcam always has and a game almost never has: **a straight
border that stays in the same place in every frame**. A wall in the game moves, a
HUD bar changes, the edge of the webcam box does not move at all.

- frames spread through the video are looked at small (320x180)
- the brightness change across each pixel boundary must point in the same
  direction in most sampled frames. Evenly flickering lines are ignored.
- the lines that stand out are the borders. Any rectangle they and the frame's own
  edges can make is a candidate: a webcam may sit in a corner, along one edge, or
  even with a margin all round. Square and upright pictures count too, because a
  vertical webcam is common. Each side must stand out along the proposed box
  itself, so a line elsewhere in the game cannot supply its border.
- **the picture inside has to be still.** This is what tells a webcam from the
  game's own panels, which have straight borders too and are drawn over the game
  with the game showing through them. A person sits in a room and shifts a little;
  the game behind a panel keeps moving. On a real stream the webcam measured 4
  where the minimap, the chat column, the HUD panel and the scoreboard all measured
  33 to 50.
- the borders are then measured again on a full-size frame, to the pixel

**One frame is also shown to the AI.** Reading a picture of a person is something
a model does far better than any measurement, and it costs one call per stream, not
per clip. What it says is used in a way that cannot do harm: its box picks *which*
of the measured rectangles is the webcam, and if it matches none of them its own box
is put onto the real borders and checked like any other candidate. A model that
only reads text, a service that refuses pictures, or an answer that is nonsense all
leave the measurement alone. If the model looks and says there is no webcam, that is
believed: a stream with no webcam keeps its full gameplay view without an inset.

That one frame is a small JPEG of the stream, and it goes to the AI service you
configured, the same service the transcript already goes to. With no AI set, no
picture leaves the machine and the borders are measured on their own.

Only a sure answer is used. The crop leaves space around that box while staying inside the source.

| | |
|---|---|
| found in the top-left of a real GTA V stream | 289x162 in a 1280x720 picture, high confidence |
| a game panel in the bottom-right corner of a real stream | refused: it moves with the game behind it |
| time | about 1-4 seconds, once per video or stream |

## 4. Ad breaks and static screens

Already covered: `studio/quality.py` finds the stretches of a video where
nothing moved and drops any clip that sits inside one. On a stream stitched with
commercials, this is the difference between a clip of the game and a clip of a
sponsor reading.

## What it does not do

- **Visual checks are sampled.** PeakCut reads words, loudness and chat. It checks
  for the webcam when it cuts a clip. Watchlist recordings can also sample frames
  near a reaction spike.
- **It does not know the game's story.** "He got the polaroid photo" means
  nothing to it, unless the streamer says it.
- **The game list is hand-written.** A game that is not in `GAMES` gets no
  special tags. Adding one is a line in that file.

## Settings for launch night

A launch-night roster of game streamers uses:

```json
{ "style": "hype", "layout": "full_gameplay", "min_len": 15, "max_len": 60,
  "max_clips": 6, "min_score": 65, "auto_watch": false, "buffer_min": 10,
  "live_per_hour": 4, "ai_every_min": 3, "ai_only_on_spike": true }
```

`min_score` is 65 rather than the default 80: launch night is chaotic, and a
tighter bar means fewer clips.

One setting is not in that list because it is an environment variable:
**`PEAKCUT_LIVE_AI_TIMEOUT`** (45 seconds by default) is how long one AI answer
may take on a live stream. It is short on purpose. The AI is asked on its own
thread, so while a model is thinking the speech is still being written and
"clip that" still works — a slow answer costs one check, not the stream.

On a gaming or watchlist recording the mixed soundtrack is not kept as the
streamer's speech. The finished clip still plays that soundtrack: the first
audio stream, the live mix. A separate microphone on a later track is used
only for the words, and it does not replace the mix. If that track is missing,
the mix stays audible. Captions then need a saved voice, described next. **`PEAKCUT_GAMING_TRIGGERS`**
(on by default) still listens for "clip that", "clip it" and the creator's
trigger phrases, using the speech model already loaded on this machine. A
phrase opens one clip around that moment. The recognised words are not stored
and are not used as subtitles, quotes or the hook. The same phrase does not
open another clip for 45 seconds. If the one model copy is busy, PeakCut does
not start a second one. Set the variable to `0` to drop that audio without
listening.

Captions from the mix stay off until this channel has a voice to compare with.
On the finished clip only, PeakCut separates vocals from the game bed with
Spleeter (MIT, about 40 MB) and compares them with a WeSpeaker print
(Apache-2.0, about 28 MB). The print is learned from a separate microphone
track, from "clip that", or from two stretches in one clip where the facecam
mouth moves and the voice matches. A different voice, a still face, speech
shorter than about 2 seconds, or two voices at once stay off the captions.
`PEAKCUT_AUDIBLE_CAPTIONS=1` burns the undecided words as plain audio captions.
They are not a quote and they are not the hook. The default is off.
`PEAKCUT_VOICE=0` skips the attempt. The clip still plays the live mix.

## The tests

`tests/test_games.py` covers the game reading, the tags, and that
the game's tags are added to a post without losing the AI's own. It is in their
suite as *"knowing which game a stream is"*. The jump percentage and the
people-counted chat spike are *"a jump in loudness or chat"* (`tests/test_spikes.py`).
The suite prints how many checks passed, so this page does not keep a number.

## Gaming watchlist

1. Open **Watchlist** and select **Import 30 streamers**. The A, B and C entries are regular creator workspaces.
   Importing again keeps edited links and settings. New entries start disabled. Enable channels you have permission
   to record and reuse. **Edit** opens the existing creator setup, where you can change the channel, gameplay
   layout, clip duration or priority.
2. Set the recording limit in Watchlist. The small-server profile allows two simultaneous recordings.
   Change `PEAKCUT_MAX_LIVE` and restart PeakCut to raise or lower the server ceiling. A lower Watchlist limit also applies
   to new automatic recordings. CPU, free memory and disk space can delay recording while checks continue.
   Below `PEAKCUT_DISK_TIGHT_GB` only one recording runs. The render queue stays at one clip at a time, so a render
   does not stop the recordings.
3. For Discord, inject `DISCORD_CLIPS_WEBHOOK_URL` for **#clips**, `DISCORD_LIVE_WEBHOOK_URL` for **#live-streams**
   and `DISCORD_STATUS_WEBHOOK_URL` for **#status** through your deployment's secrets or ignored `.env`.
   A blank secret disables that feed. The channels receive ready clips and draft reviews, live transitions,
   and recording, check or export problems respectively.
4. Set up the existing [Buffer integration](README.md#save-a-tiktok-draft-in-buffer) with `BUFFER_API_KEY` and
   `BUFFER_TIKTOK_CHANNEL_ID`. A PeakCut administrator can then select **Save TikTok drafts in Buffer**.
   Finished, scored highlights from automatic watchlist recordings are exported for manual review in Buffer.
   The link works for that rendered version for 24 hours (`PEAKCUT_BUFFER_LINK_HOURS`), until it is revoked,
   the clip changes, or the draft is published.

PeakCut checks active entries about every two minutes and spaces new platform requests. Its shared cache and
rate-limit backoff apply across users. Selection considers priority, the live viewer count, GTA VI category or
title, time waiting, recording time and finished clips. The viewer bonus is capped, so it cannot outrank the next
priority by itself. The watchlist shows the score, the viewer count and the current reason. When every slot is
busy, the lowest-scoring recording can be handed to a much stronger stream. That still needs a sustained lead,
minimum recording time and a cooldown, so it does not thrash. A waiting streamer also gets a turn after 60 minutes
by default. A failed start can be retried up to three times per broadcast. Disabling a streamer stops that
streamer's watchlist recording. See the [Hetzner operating profile](HETZNER.md).

The watchlist uses loudness and chat to locate possible reactions. A vision-capable model can check nearby buffered
frames for a clear action and payoff. Overlapping windows are filtered before rendering. The preset allows clips up
to 90 seconds. Gameplay captions use a verified microphone track when one exists. On a mixed track they use a
saved voice print for that channel, and only for stretches long enough to tell the streamer from someone else.
The live mix stays the soundtrack. Buffer drafts require a
quality check on the finished video. [Before-and-after examples and setup](docs/CLIP_QUALITY.md)

Live access depends on each platform's public endpoints and yt-dlp support. Chat is read on Twitch,
and on YouTube and Kick from the public watch-page feed described above. Laughs, hype, shock and
"clip it" in that chat can open a moment without a loudness jump. If that feed fails, loudness is still
used. Gameplay recordings can also send a quiet stretch to the same vision model: a local check skips a
still picture, and a moving one is reviewed at most six times an hour by default (`PEAKCUT_QUIET_REVIEWS_PER_HOUR`).
Sampled frames can still miss short action between those windows. The preset
keeps the requested YouTube platform for TGG, whose own YouTube channel is `@TGG_`.
[TGG's channel reference](https://www.youtube.com/watch?v=e_rL3O60-k8)

Testing uses simulated platform, AI, Discord and Buffer responses and a locally generated racing-style video with
a synthetic facecam. It does not require a live GTA 6 stream. The review workflow ends at a Buffer draft.
A future automatic publishing mode can build on the saved per-clip draft identity. It needs a separate opt-in,
an explicit rights check for that clip and a publication audit trail.
