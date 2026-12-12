"""Chat reactions: a laugh, hype, shock, a clip request, or the same short line from several people.

Everything here is a synthetic line or a made-up page. Nothing opens a socket, downloads a stream,
or calls an outside service. The message text and the display name must not end up in a file or a log.
"""
import json
import logging
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-react-")
os.environ.update(DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765",
                  PEAKCUT_UPDATE_CHECK="0", PEAKCUT_FETCH_MODEL="0", PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
from studio import chatfeed, config, doctor, live, reactions

fails = []
dirs = []
SECRET = "zqxphrase991 do not store this"
NAME = "Alice Example"
EMOTE = "KEKW"
CHANT = "catJAM"


def check(name, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    if not ok:
        fails.append(name)


def session(url="https://www.youtube.com/watch?v=abcdefghijk", n=80):
    folder = tempfile.mkdtemp(prefix="pc-react-live-")
    dirs.append(folder)
    job = {"title": "stream", "uploader": "someone", "dir": folder, "creator": "", "ai": {},
           "source": {"url": url, "name": "stream"}, "clips": []}
    made = live.Session(job, {"auto_jump_pct": 60})
    quiet = 20 * math.log10(0.01)
    made.db = [quiet] * n
    made.samples = (n - 5) * live.SR
    made.chat_on = True
    return made


def say(made, second, person, text):
    made.samples = second * live.SR
    mark = reactions.classify(text)
    made._note_chat(person, mark if mark[0] or mark[1] else "")


def fill(made, start, end, people, text):
    for second in range(start, end):
        for person in people:
            say(made, second, person, text)


def jumped(made):
    made._watch_spikes()
    return made.spike


def flat(n=80):
    return session(n=n)


class Flag:
    def __init__(self):
        self.flag = False

    def is_set(self):
        return self.flag

    def set(self):
        self.flag = True

    def wait(self, seconds):
        self.flag = True
        return True


def _leafs(obj, seen):
    if id(obj) in seen:
        return
    seen.add(id(obj))
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for key, value in obj.items():
            yield from _leafs(key, seen)
            yield from _leafs(value, seen)
    elif isinstance(obj, (list, tuple, set)):
        for item in obj:
            yield from _leafs(item, seen)


def dumped(made, logs):
    """Logs, the saved job, and every string kept on the session, including the counters."""
    parts = list(logs)
    seen = set()
    for obj in (made.job, made.last_jump, made.spike, made.base, made.verdicts, made.react, made.waves, made.chat_users):
        parts.extend(_leafs(obj, seen))
    for path in Path(made.dir).rglob("*"):
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def files_of(made):
    parts = []
    for path in Path(made.dir).rglob("*"):
        if path.is_file():
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


# ---- classification, no session
check("a laugh emote is a laugh", reactions.classify("KEKW"), ("laugh", ""))
check("LUL is a laugh", reactions.classify("LUL")[0], "laugh")
check("OMEGALUL is a laugh", reactions.classify("OMEGALUL")[0], "laugh")
check("LMAO is a laugh", reactions.classify("LMAO")[0], "laugh")
check("a repeated laugh is still one laugh", reactions.classify("KEKW KEKW KEKW")[0], "laugh")
check("a german laugh is a laugh", reactions.classify("hahaha")[0], "laugh")
check("W is hype", reactions.classify("W")[0], "hype")
check("PogChamp is hype", reactions.classify("PogChamp")[0], "hype")
check("lets go is hype", reactions.classify("LETS GO!!!")[0], "hype")
check("krass is hype", reactions.classify("krass")[0], "hype")
check("question marks are shock", reactions.classify("?????")[0], "shock")
check("hä is shock", reactions.classify("hä??")[0], "shock")
check("clip it is a clip request", reactions.classify("clip it")[0], "clip")
check("clip that is a clip request", reactions.classify("CLIP THAT")[0], "clip")
check("clip das is a clip request", reactions.classify("clip das")[0], "clip")
check("bitte clippen is a clip request", reactions.classify("bitte clippen")[0], "clip")
check("a laugh emoji is a laugh", reactions.classify("😂😂")[0], "laugh")
check("a sentence is not a reaction", reactions.classify(SECRET), ("", ""))
check("clipboard is not a clip request", reactions.classify("clipboard")[0], "")
check("a long note that mentions kekw is not a laugh",
      reactions.classify("I think the kekw from earlier was about the mission and not this")[0], "")
check("hello is not a repeated chant", reactions.classify("hello"), ("", ""))
check("the mark does not contain the line", SECRET not in "".join(reactions.classify(SECRET)), True)
check("a raw line is not a mark we keep", reactions.keep_mark((SECRET, SECRET)), ("", ""))
chant = reactions.classify(CHANT)
check("an unknown short emote is a chant hash", chant[0] == "" and re.fullmatch(r"[0-9a-f]{8}", chant[1]) is not None, True)
check("the chant hash is not the emote", CHANT.lower() not in chant[1], True)


# ---- a quiet channel, then a burst, with no loudness jump
laughs = flat()
for person in ("p0", "p1", "p2"):
    say(laughs, 75, person, EMOTE)
found = jumped(laughs)
check("three people laughing opens a moment", found is not None and found["why"] == "Chat-Lachen", True)
check("the live card keeps that reason", laughs.last_jump, "Chat-Lachen")
check("the candidate signal is that reason", "Jump: " + found["why"], "Jump: Chat-Lachen")
check("the laugh text is not the reason", EMOTE not in found["why"], True)

pair = flat()
for person in ("p0", "p1"):
    say(pair, 75, person, EMOTE)
check("two people laughing is not enough", jumped(pair), None)

clips = flat()
say(clips, 74, "p0", "clip it")
say(clips, 76, "p1", "clip that")
clip_hit = jumped(clips)
check("two people asking to clip it is a moment", clip_hit is not None and "Chat-Clip" in clip_hit["why"], True)
solo = flat()
for _ in range(20):
    say(solo, 75, "p0", "clip it")
check("one person asking over and over is not", jumped(solo), None)

hype = flat()
for person in ("p0", "p1", "p2", "p3"):
    say(hype, 75, person, "PogChamp")
check("a hype wave is named", (jumped(hype) or {}).get("why"), "Chat-Hype")

shock = flat()
for person in ("p0", "p1", "p2"):
    say(shock, 75, person, "?????")
check("a shock wave is named", (jumped(shock) or {}).get("why"), "Chat-Schock")

german = flat()
say(german, 74, "p0", "clip das")
say(german, 75, "p1", "bitte clippen")
check("german clip requests count", "Chat-Clip" in (jumped(german) or {}).get("why", ""), True)


# ---- one person, and a chant that is not in the word list
spam = flat()
for second in range(72, 80):
    for _ in range(8):
        say(spam, second, "solo", EMOTE)
check("one person spamming a laugh is not a moment", jumped(spam), None)

anon = flat()
for _ in range(8):
    say(anon, 75, "", EMOTE)
check("messages with no name count as one person", jumped(anon), None)

wave = flat()
for person in ("p0", "p1", "p2", "p3"):
    say(wave, 75, person, CHANT)
wave_hit = jumped(wave)
check("the same unknown emote from several people is a wave", wave_hit is not None and wave_hit["why"] == "Chat-Welle", True)
keys = [key for bucket in wave.waves.values() for key in bucket]
check("the stored chant is a hash", len(keys) == 1 and re.fullmatch(r"[0-9a-f]{8}", keys[0]) is not None and keys[0] != CHANT.lower(), True)

small_wave = flat()
for person in ("p0", "p1"):
    say(small_wave, 75, person, CHANT)
check("two people pasting one line is not a wave yet", jumped(small_wave), None)

greetings = flat()
for person in ("p0", "p1", "p2", "p3", "p4"):
    say(greetings, 75, person, "hello")
check("several people saying hello is not a reaction", jumped(greetings), None)


# ---- the channel's own baseline, not a fixed crowd
steady = flat(n=80)
fill(steady, 0, 80, ("a", "b", "c", "d"), EMOTE)
check("a chat that is always laughing does not stay triggered", jumped(steady), None)

later = flat(n=160)
fill(later, 0, 160, ("a", "b", "c", "d"), EMOTE)
check("the same chat still does not trigger after the pause would allow it", jumped(later), None)

burst = flat(n=80)
fill(burst, 0, 72, ("a", "b", "c"), EMOTE)
for person in (f"p{i}" for i in range(6)):
    say(burst, 75, person, EMOTE)
bigger = jumped(burst)
check("a real jump above that baseline still opens a moment",
      bigger is not None and bigger["why"].startswith("Chat-Lachen +"), True)
check("that jump is not just a busier room", "chat +" not in bigger["why"] and "loudness" not in bigger["why"], True)

strict = flat(n=80)
strict.settings["auto_jump_pct"] = 200
fill(strict, 0, 72, ("a", "b", "c"), EMOTE)
for person in (f"p{i}" for i in range(6)):
    say(strict, 75, person, EMOTE)
check("a higher percentage ignores a modest jump on a busy chat", jumped(strict), None)

quiet_high = flat()
quiet_high.settings["auto_jump_pct"] = 200
for person in ("p0", "p1", "p2", "p3"):
    say(quiet_high, 75, person, EMOTE)
check("on a quiet channel the same percentage still notices a new laugh",
      (jumped(quiet_high) or {}).get("why"), "Chat-Lachen")

held = flat()
for person in ("p0", "p1", "p2", "p3"):
    say(held, 75, person, EMOTE)
first = jumped(held)
held.spike = None
held._watch_spikes()
check("the usual pause blocks the next moment", held.spike is None and held.last_spike == len(held.db), True)
check("the first moment is the one that was kept", first is not None and "Chat-Lachen" in first["why"], True)

both = flat()
both.db = [20 * math.log10(0.04)] * 75 + [20 * math.log10(0.08)] * 5
for person in ("p0", "p1", "p2", "p3"):
    say(both, 75, person, EMOTE)
together = jumped(both)
check("a laugh can strengthen a loudness jump", together is not None and together["why"].count(",") == 1, True)
check("both reasons are named", "loudness" in together["why"] and "Chat-Lachen" in together["why"], True)
check("it is still one moment", both.spikes, 1)


# ---- the switch
off = flat()
with patch.object(config, "CHAT_REACTIONS", False):
    for person in ("p0", "p1", "p2", "p3"):
        say(off, 75, person, EMOTE)
    check("the switch drops the mark before it is counted", off.react, {})
    check("with reactions off, that laugh is not a moment", jumped(off), None)
check("the switch defaults to on", config.CHAT_REACTIONS, True)
text = Path("studio/config.py").read_text(encoding="utf-8")
check("the setting is on unless it is exactly 0", 'CHAT_REACTIONS = env("PEAKCUT_CHAT_REACTIONS", "1") != "0"' in text, True)
example = Path(".env.example").read_text(encoding="utf-8")
check("the env example names the switch", "PEAKCUT_CHAT_REACTIONS" in example, True)
page = Path("web/index.html").read_text(encoding="utf-8")
check("the live card can show the jump reason", "L.jump" in page and "Jump:" in page, True)


def doctor_level(env, code):
    items = doctor.collect(env, root=Path(tempfile.mkdtemp(prefix="pc-react-doc-")),
                           disk=lambda _path: (200 * 10 ** 9, 100 * 10 ** 9),
                           ffmpeg_info={"ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe",
                                        "version": (6, 1, 1), "encoders": {"libx264", "aac"},
                                        "filters": {"ass"}, "error": ""},
                           writable=lambda _path: "ok", read_ai=lambda _path: None)
    found = [item for item in items if item.code == code]
    return found[0] if found else None


base_env = {"PEAKCUT_HOST": "127.0.0.1", "PEAKCUT_ACCOUNTS": "0", "PEAKCUT_LOW_RESOURCE": "1",
            "PEAKCUT_DATA": os.environ["PEAKCUT_DATA"]}
left_on = doctor_level(base_env, "reactions")
check("the install check says reactions are on", left_on is not None and left_on.level == "ok" and "sind an" in left_on.detail, True)
turned_off = doctor_level(dict(base_env, PEAKCUT_CHAT_REACTIONS="0"), "reactions")
check("0 is accepted as off", turned_off is not None and turned_off.level == "ok" and "sind aus" in turned_off.detail, True)
bad_flag = doctor_level(dict(base_env, PEAKCUT_CHAT_REACTIONS="yes"), "reactions")
check("any other value is a warning and is not treated as off",
      bad_flag is not None and bad_flag.level == "warn" and "yes" not in bad_flag.detail, True)


# ---- YouTube, Kick and Twitch, still without a network
def chat_page():
    data = {"contents": {"liveChatRenderer": {"continuations": [
        {"reloadContinuationData": {"continuation": "LIVETOK"}}]}}}
    return ("<html><script>ytInitialData = " + json.dumps(data) + ";</script>"
            '<script>ytcfg.set({"INNERTUBE_API_KEY":"AIzaSyTESTKEY0123456789",'
            '"INNERTUBE_CLIENT_VERSION":"2.20261204.01.00"});</script></html>')


def author(i):
    return f"UC{i:022d}"


def yt_poll(rows):
    actions = []
    for who, text in rows:
        actions.append({"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
            "authorExternalChannelId": who, "authorName": {"simpleText": NAME},
            "message": {"runs": [{"text": text}]},
        }}}})
    return {"continuationContents": {"liveChatContinuation": {
        "actions": actions,
        "continuations": [{"timedContinuationData": {"timeoutMs": 8000, "continuation": "NEXTTOK"}}],
    }}}


notes, _nxt, _pause = chatfeed.youtube_notes(yt_poll([(author(1), EMOTE), (author(2), SECRET)]))
check("youtube returns a laugh mark and not the line", notes[0][1], ("laugh", ""))
check("youtube drops an ordinary sentence", notes[1][1], "")
check("the youtube row does not contain the line or the name",
      SECRET not in json.dumps(notes) and NAME not in json.dumps(notes) and EMOTE not in json.dumps(notes), True)

emoji_payload = yt_poll([(author(3), "ignored")])
emoji_payload["continuationContents"]["liveChatContinuation"]["actions"] = [{
    "addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
        "authorExternalChannelId": author(3), "authorName": {"simpleText": NAME},
        "message": {"runs": [{"emoji": {"emojiId": "kekw", "shortcuts": [":kekw:"]}}]},
    }}}}]
emoji_notes, _, _ = chatfeed.youtube_notes(emoji_payload)
check("a youtube emote id is classified and not returned", emoji_notes[0][1][0] == "laugh" and "kekw" not in json.dumps(emoji_notes), True)


def yt_request(rows):
    body = yt_poll(rows)

    def request(method, url, payload, headers):
        if method == "GET":
            return 200, chat_page().encode()
        return 200, json.dumps(body).encode()
    return request


logs = []

class Grab(logging.Handler):
    def emit(self, record):
        logs.append(record.getMessage())


handler = Grab()
logging.getLogger().addHandler(handler)
yt = session()
yt.stop_flag = Flag()
try:
    chatfeed.run_youtube(yt.job["source"]["url"], yt, request=yt_request(
        [(author(i), EMOTE) for i in range(5)] + [(author(9), SECRET)]))
finally:
    logging.getLogger().removeHandler(handler)
yt._watch_spikes()
check("a youtube laugh wave opens a moment", yt.spike is not None and yt.spike["why"] == "Chat-Lachen", True)
yt._publish()
yt_blob = dumped(yt, logs)
for hidden in (SECRET, NAME, EMOTE, "kekw", "LIVETOK", "NEXTTOK", "AIzaSy"):
    check(f"youtube kept no {hidden!r}", hidden not in yt_blob, True)
check("youtube did keep the reason", "Chat-Lachen" in yt_blob, True)


def kick_line(sender, text):
    body = {"id": "m1", "content": text, "sender": {"id": sender, "username": NAME, "slug": "alice"}}
    return json.dumps({"push": {"channel": "chatrooms.99.v2", "pub": {"data": {
        "event": "App\\Events\\ChatMessageEvent", "data": json.dumps(body)}}}})


kick_notes, kick_kinds = chatfeed.kick_frame_notes(kick_line(7, "clip it"))
check("kick returns a clip mark", kick_notes[0][1][0] == "clip" and "chat" in kick_kinds, True)
check("the kick row does not contain the line or the name",
      "clip it" not in json.dumps(kick_notes) and NAME not in json.dumps(kick_notes), True)


class KickSock:
    def __init__(self, frames):
        self.frames = list(frames)
        self.sent = []

    def send_text(self, text):
        self.sent.append(text)

    def recv_text(self, timeout):
        if not self.frames:
            return None
        return self.frames.pop(0)

    def close(self):
        self.sent.append("close")


def kick_request(method, url, payload, headers):
    if method == "GET":
        return 200, json.dumps({"id": 42, "slug": "example", "user": {"username": NAME},
                                "chatroom": {"id": 99}}).encode()
    if str(url).endswith("/auth/connection"):
        return 200, json.dumps({"data": {"token": "guest.token.example"}}).encode()
    return 200, json.dumps({"data": {"connections": [{"provider": "centrifugo", "credentials": {
        "url": "wss://realtime.us-east-1.platform.kick.com/connection/websocket"}}]}}).encode()


kick = session("https://kick.com/example")
frames = ['{"id":1,"connect":{"client":"c","ping":25}}', '{"id":2,"subscribe":{}}']
frames += [kick_line(i, "PogChamp") for i in range(4)]
frames.append(kick_line(8, SECRET))
sock = KickSock(frames)
original = kick.chat_note

def note(person, reaction=""):
    original(person, reaction)
    if kick.chat_total >= 5:
        kick.stop_flag.set()

kick.chat_note = note
kick_logs = []
handler = Grab()
handler.emit = lambda record: kick_logs.append(record.getMessage())
logging.getLogger().addHandler(handler)
try:
    chatfeed.run_kick(kick.job["source"]["url"], kick, request=kick_request, connect=lambda url: sock)
finally:
    logging.getLogger().removeHandler(handler)
kick._watch_spikes()
check("a kick hype wave opens a moment", kick.spike is not None and kick.spike["why"] == "Chat-Hype", True)
kick._publish()
kick_blob = dumped(kick, kick_logs)
for hidden in (SECRET, NAME, "PogChamp", "pogchamp", "alice", "guest.token"):
    check(f"kick kept no {hidden!r}", hidden not in kick_blob, True)
check("kick did keep the reason", "Chat-Hype" in kick_blob, True)


twitch = session("https://www.twitch.tv/syntheticlab")
twitch_logs = []
handler = Grab()
handler.emit = lambda record: twitch_logs.append(record.getMessage())
logging.getLogger("peakcut.chat").addHandler(handler)
try:
    for i, word in enumerate(("KEKW", "LUL", "OMEGALUL", "LMAO", SECRET)):
        line = f":viewer{i}!viewer{i}@viewer{i}.tmi.twitch.tv PRIVMSG #syntheticlab :{word}".encode()
        twitch._irc_note(line)
finally:
    logging.getLogger("peakcut.chat").removeHandler(handler)
twitch._watch_spikes()
check("a twitch laugh wave opens a moment", twitch.spike is not None and twitch.spike["why"] == "Chat-Lachen", True)
twitch._publish()
twitch_blob = dumped(twitch, twitch_logs)
for hidden in (SECRET, EMOTE, "LUL", "OMEGALUL", "LMAO"):
    check(f"twitch kept no {hidden!r}", hidden not in twitch_blob, True)
check("twitch did keep the reason", "Chat-Lachen" in twitch_blob, True)
disk = files_of(twitch)
check("the nick is only in the short memory used to tell people apart",
      "viewer0" in twitch.chat_users.get(75, set()) and "viewer0" not in disk and "viewer4" not in disk, True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)
for folder in dirs:
    shutil.rmtree(folder, ignore_errors=True)
sys.exit(1 if fails else 0)
