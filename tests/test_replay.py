"""Chat replay on a past broadcast, fed into the moment picker the video already uses.

Everything here is a made-up page or a made-up count. Nothing opens a socket, downloads a
video, or calls an outside service. The message text and the display name must not end up
in a mark, a prompt, or a log line. Loudness is not measured again.
"""
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-replay-")
os.environ.update(DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765",
                  PEAKCUT_UPDATE_CHECK="0", PEAKCUT_FETCH_MODEL="0", PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
import numpy as np

from studio import brain, config, creators, doctor, jobs, quality, reactions, replay

fails = []
SECRET = "zqxphrase991 do not store this"
NAME = "Alice Example"
EMOTE = "KEKW"
VIDEO = "abcdefghijk"
TWITCH = "https://www.twitch.tv/videos/424242"
YOUTUBE = "https://www.youtube.com/watch?v=" + VIDEO


def check(name, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    if not ok:
        fails.append(name)


def edge(second, person, text, cursor):
    return {"cursor": cursor, "node": {
        "contentOffsetSeconds": second,
        "commenter": {"id": person, "displayName": NAME} if person else None,
        "message": {"fragments": [{"text": text}]},
    }}


def twitch_page(edges, more=False):
    return {"data": {"video": {"comments": {"edges": edges, "pageInfo": {"hasNextPage": more}}}}}


def quiet_and_burst(text=EMOTE, people=("p0", "p1", "p2"), at=75):
    edges = [edge(second, "solo", "hello", f"c{second}") for second in range(0, 70, 10)]
    edges += [edge(at, person, text, f"b{person}") for person in people]
    return twitch_page(edges, more=False)


def marks_of(body, url=TWITCH, end=90):
    def read(url, data, headers):
        return 200, json.dumps(body).encode()
    return replay.moments(url, pct=0.6, end=end, read=read)


def dumped(obj):
    return json.dumps(obj, default=str)


# ---- the shared reason, not a second word list
check("a stored laugh mark is the live label", reactions.safe_why("Chat-Lachen"), "Chat-Lachen")
check("a louder reaction keeps its percent", reactions.safe_why("Chat-Hype +40%"), "Chat-Hype +40%")
check("a message is not a reason", SECRET not in reactions.safe_why(f"Chat-Lachen, {SECRET}"), True)
check("the jump percentage is the live one", reactions.jump_fraction(60), 0.6)
check("a missing jump percentage stays at 60 percent", reactions.jump_fraction(None), 0.6)
check("the query does not ask for a display name", "displayName" not in replay._TWITCH_QUERY, True)
check("the query does ask for the commenter id", "commenter{id}" in replay._TWITCH_QUERY, True)


rows, _cursor, more = replay.parse_twitch(quiet_and_burst())
check("parsed rows do not keep the line", SECRET not in dumped(rows) and EMOTE not in dumped(rows) and NAME not in dumped(rows), True)
check("a laugh is only a label", rows[-1][2][0], "laugh")
check("the page says when to stop", more, False)


laughs = marks_of(quiet_and_burst())
check("three people laughing on a quiet VOD is a moment",
      len(laughs) == 1 and laughs[0]["why"] == "Chat-Lachen", True)
check("the laugh text is not the moment", EMOTE not in dumped(laughs) and NAME not in dumped(laughs), True)

pair = marks_of(quiet_and_burst(people=("p0", "p1")))
check("two people laughing is not enough", pair, [])

solo = []
for _n in range(12):
    solo.append(edge(75, "p0", EMOTE, f"s{_n}"))
check("one person repeating a laugh is not a moment", marks_of(twitch_page(solo)), [])

clips = marks_of(quiet_and_burst(text="clip it", people=("p0", "p1")))
check("two clip requests are enough", len(clips) == 1 and "Chat-Clip" in clips[0]["why"], True)

steady = []
for second in range(0, 80):
    for person in ("p0", "p1", "p2", "p3"):
        steady.append(edge(second, person, EMOTE, f"{second}-{person}"))
check("a chat that is always laughing does not keep firing", marks_of(twitch_page(steady)), [])

bus = [edge(75, f"p{i}", "nice try", f"r{i}") for i in range(12)]
busy = marks_of(twitch_page(bus))
check("a crowd with nothing to classify is still a rate jump",
      len(busy) == 1 and busy[0]["why"].startswith("chat +"), True)
check("ordinary words are not kept with the rate", "nice" not in dumped(busy), True)

chant = marks_of(quiet_and_burst(text="catJAM"))
check("the same short line from three people is a wave",
      len(chant) == 1 and chant[0]["why"] == "Chat-Welle", True)
check("the chant itself is not kept", "catjam" not in dumped(chant).lower(), True)

early = marks_of(quiet_and_burst(at=75))
later_edges = quiet_and_burst(at=75)["data"]["video"]["comments"]["edges"]
later_edges += [edge(100, person, EMOTE, f"l{person}") for person in ("p0", "p1", "p2")]
check("a second burst inside the pause is not another moment", len(marks_of(twitch_page(later_edges))), 1)
far = list(later_edges) + [edge(200, person, EMOTE, f"f{person}") for person in ("p0", "p1", "p2")]
check("a burst after the pause is a second moment", len(marks_of(twitch_page(far), end=220)), 2)


# ---- failures stop, and they do not throw away a page that already arrived
calls = {"n": 0}

def read_429(url, data, headers):
    calls["n"] += 1
    if calls["n"] == 1:
        page = quiet_and_burst()
        page["data"]["video"]["comments"]["pageInfo"]["hasNextPage"] = True
        return 200, json.dumps(page).encode()
    return 429, b"slow down " + SECRET.encode()

logged = []

class Grab(logging.Handler):
    def emit(self, record):
        logged.append(record.getMessage())

logger = logging.getLogger("peakcut.replay")
logger.setLevel(logging.WARNING)
logger.addHandler(Grab())
held = replay.moments(TWITCH, pct=0.6, end=90, read=read_429)
check("a 429 keeps the page already read", len(held) == 1 and held[0]["why"] == "Chat-Lachen", True)
check("a 429 does not ask again", calls["n"], 2)
check("the log names the 429 and not the message",
      any(line == "VOD chat replay stopped (http_429)" for line in logged) and SECRET not in "\n".join(logged), True)

same = {"n": 0}

def read_same(url, data, headers):
    same["n"] += 1
    return 200, json.dumps(twitch_page([edge(10, "p0", "hello", "again")], more=True)).encode()

with patch.object(replay, "MAX_PAGES", 10):
    replay.moments(TWITCH, pct=0.6, end=90, read=read_same)
check("the same cursor stops on the repeated page", same["n"], 2)

capped = {"n": 0}

def read_more(url, data, headers):
    capped["n"] += 1
    second = 10 + capped["n"]
    return 200, json.dumps(twitch_page([edge(second, "p0", "hello", f"n{capped['n']}")], more=True)).encode()

with patch.object(replay, "MAX_PAGES", 2):
    replay.moments(TWITCH, pct=0.6, end=500, read=read_more)
check("the page cap stops the read", capped["n"], 2)

clock = {"n": 0}

def mono():
    clock["n"] += 1
    return 0 if clock["n"] < 3 else 1000

timed = {"n": 0}

def read_timed(url, data, headers):
    timed["n"] += 1
    return 200, json.dumps(twitch_page([edge(10 + timed["n"], "p0", "hello", f"t{timed['n']}")], more=True)).encode()

with patch.object(replay.time, "monotonic", mono), patch.object(replay, "MAX_PAGES", 10):
    replay.moments(TWITCH, pct=0.6, end=500, read=read_timed)
check("the time budget stops the read", timed["n"], 1)


def boom(url, data, headers):
    raise AssertionError("network")

check("a channel link is not a replay", replay.moments("https://www.twitch.tv/somechannel", read=boom), [])
check("a Kick video is not a replay", replay.moments("https://kick.com/video/abc", read=boom), [])
check("a short range is not worth a request", replay.moments(TWITCH, end=30, read=boom), [])
check("another host is refused before a connection", replay._allowed("https://evil.example/gql"), False)
check("the replay host is allowed", replay._allowed("https://gql.twitch.tv/gql"), True)
check("a redirect target is not the replay host", replay._allowed("http://gql.twitch.tv/gql"), False)
with patch.object(config, "VOD_CHAT", False):
    check("the switch skips the read", replay.moments(TWITCH, end=90, read=boom), [])
check("a missing video is not an error for the picker",
      replay.moments(TWITCH, end=90, read=lambda *a: (200, b'{"data":{"video":null}}')), [])


# ---- YouTube livestream recording
TOKEN = "ytReplayToken0123456789"
NEXT = "ytReplayTokenNext012345"

def yt_html(token=TOKEN):
    data = {"contents": {"liveChatRenderer": {"continuations": [
        {"liveChatReplayContinuationData": {"continuation": token}}]}}}
    html = ("<html><script>ytInitialData = " + json.dumps(data) + ";</script>"
            '"INNERTUBE_API_KEY":"AIzaSyDUMMYKEY1234567890123"'
            '"INNERTUBE_CLIENT_VERSION":"2.20260101.01.00"</html>')
    return html.encode()

def yt_action(second, person, text):
    return {"replayChatItemAction": {
        "videoOffsetTimeMsec": str(int(second * 1000)),
        "actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
            "authorExternalChannelId": person,
            "authorName": {"simpleText": NAME},
            "message": {"runs": [{"text": text}]},
        }}}}],
    }}

def yt_body(actions, token=""):
    cont = [{"liveChatReplayContinuationData": {"continuation": token}}] if token else []
    return {"continuationContents": {"liveChatContinuation": {"actions": actions, "continuations": cont}}}

yt_calls = []

def read_yt(url, data, headers):
    yt_calls.append((url, data))
    if data is None:
        return 200, yt_html()
    actions = [yt_action(second, "solo", "hello") for second in range(0, 70, 10)]
    actions += [yt_action(75, person, EMOTE) for person in ("p0", "p1", "p2")]
    return 200, json.dumps(yt_body(actions)).encode()

yt_marks = replay.moments(YOUTUBE, pct=0.6, end=90, read=read_yt)
check("a YouTube replay uses the same laugh label",
      len(yt_marks) == 1 and yt_marks[0]["why"] == "Chat-Lachen", True)
check("the watch page is read, then one replay page",
      len(yt_calls) == 2 and yt_calls[0][1] is None and "get_live_chat_replay" in yt_calls[1][0], True)
check("the display name is not a mark", NAME not in dumped(yt_marks), True)
plain = {"n": 0}

def read_plain(url, data, headers):
    plain["n"] += 1
    return 200, b"<html>ytInitialData = {\"contents\":{}};</html>"

check("an ordinary upload has no replay and no further request",
      replay.moments(YOUTUBE, end=90, read=read_plain) == [] and plain["n"] == 1, True)

yt_stop = {"n": 0}

def read_yt_429(url, data, headers):
    yt_stop["n"] += 1
    if data is None:
        return 200, yt_html()
    if yt_stop["n"] == 2:
        actions = [yt_action(75, person, EMOTE) for person in ("p0", "p1", "p2")]
        actions = [yt_action(second, "solo", "hello") for second in range(0, 70, 10)] + actions
        return 200, json.dumps(yt_body(actions, NEXT)).encode()
    return 429, SECRET.encode()

stopped = replay.moments(YOUTUBE, pct=0.6, end=400, read=read_yt_429)
check("a YouTube 429 stops and keeps the laugh",
      yt_stop["n"] == 3 and len(stopped) == 1 and stopped[0]["why"] == "Chat-Lachen", True)


# ---- moment picking already had loudness; chat joins it
flat = np.full(80, -20.0)
chat_only = brain.gameplay_candidates(flat, 80, 2, 15, 60, laughs)
check("a chat spike opens a review window when the audio is flat",
      len(chat_only) == 1 and chat_only[0]["evidence"] == "chat" and chat_only[0]["reason"] == "Chat-Lachen", True)
check("that window does not invent a hook from the chat", chat_only[0]["hook"], "")
loud = np.full(80, -20.0)
loud[40] = 0
covered = brain.gameplay_candidates(loud, 80, 2, 15, 60, [{
    "t": 40.0, "start": 32.0, "end": 48.0, "why": "Chat-Lachen, " + SECRET}])
check("loudness still picks the peak", len(covered) == 1 and covered[0]["evidence"] == "audio_only", True)
check("the chat label is noted on that same window", "Chat-Lachen" in covered[0]["reason"] and SECRET not in covered[0]["reason"], True)
apart = np.full(80, -20.0)
apart[10] = 0
both = brain.gameplay_candidates(apart, 80, 2, 15, 60, laughs)
check("a chat spike away from the peak is a second window",
      len(both) == 2 and {item["evidence"] for item in both} == {"audio_only", "chat"}, True)
check("a chat-only window still needs a person to look",
      "visual confirmation" in quality.gameplay_issue("unused", {"evidence": "chat", "score": 50, "start": 0, "end": 20}, 0), True)

words = [{"w": f"word{i}", "s": i * 0.5, "e": i * 0.5 + 0.4} for i in range(180)]
seen = []

def ask(prompt, *args, **kwargs):
    seen.append(prompt)
    return [], "model-a", 1

poison = [{"t": 75.0, "start": 70.0, "end": 80.0, "why": f"Chat-Lachen, {SECRET}"}]
with patch.object(brain, "ask_ai", ask):
    brain.find_clips(words, np.zeros(90), 90.0, max_clips=1, min_len=8, max_len=20, log=lambda *_a: None,
                     chat_marks=poison)
check("the prompt shows the chat label", "(CHAT Chat-Lachen)" in seen[0], True)
check("the prompt does not show the message", SECRET not in seen[0] and EMOTE not in seen[0], True)
transcript = seen[0].split("<transcript>", 1)[-1]
check("a silent track is not marked loud", "(LOUD)" not in transcript, True)

def no_ai(*args, **kwargs):
    raise RuntimeError("The AI is not set up on this server.")

spoken = [word for word in words if 60 <= word["s"] <= 80]
levels = np.zeros(90)
levels[8] = 6
with patch.object(brain, "ask_ai", no_ai):
    picked, info = brain.find_clips(spoken, levels, 90.0, max_clips=1, min_len=8, max_len=20, log=lambda *_a: None,
                                    chat_marks=[{"t": 70.0, "start": 64.0, "end": 78.0, "why": "Chat-Schock"}])
check("without the AI, the chat label stays on the window",
      len(picked) == 1 and "Chat-Schock" in picked[0]["reason"] and "chat replay" in info["note"], True)
quiet = [word for word in words if word["s"] < 20]
with patch.object(brain, "ask_ai", no_ai):
    extra, extra_info = brain.find_clips(
        words, np.zeros(90), 90.0, max_clips=2, min_len=8, max_len=15, log=lambda *_a: None,
        chat_marks=[{"t": 75.0, "start": 68.0, "end": 82.0, "why": "Chat-Hype"}])
check("a chat spike outside the loudness windows is kept too",
      any("Chat-Hype" in item["reason"] or item["hook"] == "CHAT REACTS" for item in extra)
      and "chat replay" in extra_info["note"], True)


# ---- wiring, switch, install check
job = {"creator": "c1", "duration": 120}
source = {"type": "url", "url": TWITCH}

def fake_moments(url, pct=0.6, start=0.0, end=0.0, read=None):
    fake_moments.seen = {"url": url, "pct": pct, "end": end}
    return laughs

with patch.object(config, "VOD_CHAT", False):
    check("an off switch does not read a replay for the job", jobs._vod_chat_marks(job, source, {}), [])
with patch.object(config, "VOD_CHAT", True), patch("studio.replay.moments", side_effect=RuntimeError("down")):
    check("a failed replay leaves the job with no marks", jobs._vod_chat_marks(job, source, {}), [])
with patch.object(config, "VOD_CHAT", True), patch("studio.replay.moments", fake_moments), \
        patch.object(creators, "get", return_value={"auto_jump_pct": 80}):
    wired = jobs._vod_chat_marks(job, source, {})
check("the job uses the creator jump and the video length",
      fake_moments.seen["pct"] == 0.8 and fake_moments.seen["end"] == 120 and wired[0]["why"] == "Chat-Lachen", True)
with patch.object(config, "VOD_CHAT", True), patch("studio.replay.moments", side_effect=AssertionError("file")):
    check("an uploaded file is not a replay", jobs._vod_chat_marks(job, {"type": "file", "path": "x"}, {}), [])

shifted = replay.for_block(laughs, 60, 40)
check("a later piece of the video keeps the mark in its own time",
      len(shifted) == 1 and shifted[0]["why"] == "Chat-Lachen" and shifted[0]["t"] < 40, True)

text = Path("studio/config.py").read_text(encoding="utf-8")
check("the setting is on unless it is exactly 0", 'VOD_CHAT = env("PEAKCUT_VOD_CHAT", "1") != "0"' in text, True)
check("the env example names the switch", "PEAKCUT_VOD_CHAT" in Path(".env.example").read_text(encoding="utf-8"), True)


def doctor_items(env):
    return doctor.collect(env, root=Path(tempfile.mkdtemp(prefix="pc-replay-doc-")),
                          disk=lambda _path: (200 * 10 ** 9, 100 * 10 ** 9),
                          ffmpeg_info={"ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe",
                                       "version": (6, 1, 1), "encoders": {"libx264", "aac"},
                                       "filters": {"ass"}, "error": ""},
                          writable=lambda _path: "ok", read_ai=lambda _path: None)

base_env = {"PEAKCUT_HOST": "127.0.0.1", "PEAKCUT_ACCOUNTS": "0", "PEAKCUT_LOW_RESOURCE": "1",
            "PEAKCUT_DATA": os.environ["PEAKCUT_DATA"]}
warned = [item for item in doctor_items(dict(base_env, PEAKCUT_VOD_CHAT="yes"))
          if item.code == "vod" and "PEAKCUT_VOD_CHAT" in item.detail]
check("any value but 0 or 1 warns and is not treated as off",
      len(warned) == 1 and warned[0].level == "warn" and "genau 0" in warned[0].detail, True)

with patch("studio.replay._read", side_effect=AssertionError("real network")):
    check("the tests' reader is the only reader",
          replay.moments(TWITCH, end=90, read=lambda *a: (200, b'{"data":{"video":null}}')) == [], True)

print("ALL PASSED" if not fails else f"{len(fails)} failed")
sys.exit(1 if fails else 0)
