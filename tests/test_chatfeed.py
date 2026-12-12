"""YouTube and Kick live chat, counted like Twitch.

Nothing here opens a socket or downloads a stream. The pages and frames are synthetic fixtures,
and a refusal only leaves a short fault code. Message text and display names are not kept.
"""
# Every case below uses a synthetic page or frame. None of them calls a live service.
import json
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-chat-")
os.environ.update(DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765",
                  PEAKCUT_UPDATE_CHECK="0", PEAKCUT_FETCH_MODEL="0", PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
from studio import chatfeed, config, live

fails = []
dirs = []
SECRET = "do not keep this sentence"
NAME = "Alice Example"


def check(name, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    if not ok:
        fails.append(name)


def session(url="https://www.youtube.com/watch?v=abcdefghijk"):
    folder = tempfile.mkdtemp(prefix="pc-chat-live-")
    dirs.append(folder)
    job = {"title": "stream", "uploader": "someone", "dir": folder, "creator": "", "ai": {},
           "source": {"url": url, "name": "stream"}, "clips": []}
    made = live.Session(job, {})
    quiet = 20 * math.log10(0.01)
    made.db = [quiet] * 80
    made.samples = 75 * live.SR
    return made


class Flag:
    """A stop flag that records waits and does not really sleep."""

    def __init__(self, stop_after):
        self.flag = False
        self.waits = []
        self.stop_after = stop_after

    def is_set(self):
        return self.flag

    def set(self):
        self.flag = True

    def wait(self, seconds):
        self.waits.append(seconds)
        if len(self.waits) >= self.stop_after:
            self.flag = True
        return self.flag


def chat_page(live_token="LIVETOK", top_token="TOPTOK", raw_token="RAWTOK"):
    data = {"contents": {"liveChatRenderer": {
        "continuations": [{"reloadContinuationData": {"continuation": raw_token}}],
        "header": {"liveChatHeaderRenderer": {"viewSelector": {"sortFilterSubMenuRenderer": {"subMenuItems": [
            {"title": "Top chat", "continuation": {"reloadContinuationData": {"continuation": top_token}}},
            {"title": "Live chat", "continuation": {"reloadContinuationData": {"continuation": live_token}}},
        ]}}}},
    }}}
    return ("<html><script>ytInitialData = " + json.dumps(data) + ";</script>"
            '<script>ytcfg.set({"INNERTUBE_API_KEY":"AIzaSyTESTKEY0123456789",'
            '"INNERTUBE_CLIENT_VERSION":"2.20261204.01.00"});</script></html>')


def author(i):
    return f"UC{i:022d}"


def poll(authors, text=SECRET, name=NAME):
    actions = []
    for i, who in enumerate(authors):
        actions.append({"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {
            "authorExternalChannelId": who, "authorName": {"simpleText": name},
            "message": {"runs": [{"text": text}]},
        }}}})
    actions.append({"addChatItemAction": {"item": {"liveChatPaidMessageRenderer": {
        "authorExternalChannelId": author(900), "authorName": {"simpleText": name},
        "message": {"runs": [{"text": text}]},
    }}}})
    actions.append({"addChatItemAction": {"item": {"liveChatViewerEngagementMessageRenderer": {
        "authorExternalChannelId": author(901), "message": {"runs": [{"text": text}]},
    }}}})
    actions.append({"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": {
        "liveChatTextMessageRenderer": {"authorExternalChannelId": author(902),
                                         "message": {"runs": [{"text": text}]}}}}}]}})
    return {"continuationContents": {"liveChatContinuation": {
        "actions": actions,
        "continuations": [{"timedContinuationData": {"timeoutMs": 8000, "continuation": "NEXT"}}],
    }}}


def kick_message(sender, text=SECRET, name=NAME):
    body = {"id": "m1", "content": text, "sender": {"id": sender, "username": name, "slug": "alice"}}
    return json.dumps({"push": {"channel": "chatrooms.99.v2", "pub": {"data": {
        "event": "App\\Events\\ChatMessageEvent", "data": json.dumps(body)}}}})


def kept(made):
    """Everything the session kept, as text. Used to prove the words were not stored."""
    people = {str(t): sorted(names) for t, names in made.chat_users.items()}
    return json.dumps({"job": made.job, "people": people, "fault": made.chat_fault})


# ---- pure parsing, no session and no network
check("a watch link carries its video id", chatfeed.youtube_video_id("https://www.youtube.com/watch?v=abcdefghijk"), "abcdefghijk")
check("a short link carries its video id", chatfeed.youtube_video_id("https://youtu.be/abcdefghijk"), "abcdefghijk")
check("a live link carries its video id", chatfeed.youtube_video_id("https://www.youtube.com/live/abcdefghijk"), "abcdefghijk")
check("a channel link has no video id yet", chatfeed.youtube_video_id("https://www.youtube.com/@Example/live"), "")
check("the canonical link on a channel page names the live video",
      chatfeed.youtube_id_from_html('<link rel="canonical" href="https://www.youtube.com/watch?v=abcdefghijk">'),
      "abcdefghijk")

boot = chatfeed.youtube_bootstrap(chat_page())
check("the unfiltered live chat is preferred", boot["continuation"], "LIVETOK")
check("the page's own key is read", boot["key"], "AIzaSyTESTKEY0123456789")
check("the page's own client version is read", boot["version"], "2.20261204.01.00")
try:
    chatfeed.youtube_bootstrap("<html>consent</html>")
    check("a page with no chat data is missing", False)
except chatfeed.ChatFault as exc:
    check("a page with no chat data is missing", exc.code, "missing")
try:
    chatfeed.youtube_bootstrap('ytInitialData = {"contents":{}};')
    check("a chat page with no continuation is missing", False)
except chatfeed.ChatFault as exc:
    check("a chat page with no continuation is missing", exc.code, "missing")
try:
    chatfeed.youtube_bootstrap("ytInitialData = {")
    check("a chat page that does not parse is a format fault", False)
except chatfeed.ChatFault as exc:
    check("a chat page that does not parse is a format fault", exc.code, "format")

people, nxt, pause = chatfeed.youtube_people(poll([author(i) for i in range(3)]))
check("people are counted and the house messages are not", people, [author(i).lower() for i in range(3)] + [author(900).lower()])
check("the next continuation is kept for the next read", nxt, "NEXT")
check("the pause YouTube asks for is kept", pause, 8.0)
check("the message text is not in the parsed people", SECRET not in json.dumps(people), True)
check("the display name is not in the parsed people", NAME not in json.dumps(people), True)
check("a very short pause is not a tight loop", chatfeed.poll_wait(0), 5.0)
check("a huge pause cannot stall the reader", chatfeed.poll_wait(120000), 30.0)
check("a name with a space is not stored", chatfeed.person_key(NAME), "")
check("a sentence is not stored", chatfeed.person_key(SECRET), "")

check("the public youtube chat address is allowed",
      chatfeed.allowed_http("https://www.youtube.com/live_chat?is_popout=1&v=abcdefghijk"), True)
check("the public kick channel address is allowed",
      chatfeed.allowed_http("https://kick.com/api/v2/channels/example"), True)
check("kick's realtime address is allowed",
      chatfeed.allowed_http("https://web.kick.com/api/v1/realtime/connection"), True)
check("another host is not allowed", chatfeed.allowed_http("https://evil.example/live_chat"), False)
check("a local address is not allowed", chatfeed.allowed_http("https://127.0.0.1/api/v2/channels/example"), False)
check("a file address is not allowed", chatfeed.allowed_http("file:///etc/passwd"), False)


class Boom:
    def stream(self, *args, **kwargs):
        raise AssertionError("the client was used")


try:
    chatfeed.http_request("GET", "http://127.0.0.1/", None, {}, Boom())
    check("a refused address never opens a connection", False)
except chatfeed.ChatFault as exc:
    check("a refused address never opens a connection", exc.code, "format")

channel, room = chatfeed.kick_ids({"id": "42", "slug": "example", "user": {"username": NAME},
                                   "chatroom": {"id": 99, "chatable_id": 42}})
check("kick's channel and chatroom ids are read", (channel, room), ("42", "99"))
try:
    chatfeed.kick_ids({"user": {"username": NAME}})
    check("a channel with no chatroom is missing", False)
except chatfeed.ChatFault as exc:
    check("a channel with no chatroom is missing", exc.code, "missing")
socket_url = chatfeed.kick_ws_url({"data": {"connections": [
    {"provider": "pusher", "credentials": {"app_key": "32cbd69e4b950bf97679"}},
    {"provider": "centrifugo", "credentials": {"url": "wss://realtime.us-east-1.platform.kick.com/connection/websocket"}},
]}})
check("the centrifugo address is used", socket_url.endswith("/connection/websocket"), True)
try:
    chatfeed.kick_ws_url({"data": {"connections": [{"provider": "pusher", "credentials": {"app_key": "x"}}]}})
    check("a pusher-only reply is a format fault", False)
except chatfeed.ChatFault as exc:
    check("a pusher-only reply is a format fault", exc.code, "format")
try:
    chatfeed.kick_ws_url({"data": {"connections": [{"provider": "centrifugo", "credentials": {
        "url": "wss://realtime.us-east-1.platform.kick.com.evil.example/connection/websocket"}}]}})
    check("a lookalike host is refused", False)
except chatfeed.ChatFault as exc:
    check("a lookalike host is refused", exc.code, "format")
check("kick's own realtime host is allowed",
      chatfeed.kick_socket_allowed("wss://realtime.us-east-1.platform.kick.com/connection/websocket"), True)
check("a local websocket is not allowed", chatfeed.kick_socket_allowed("wss://127.0.0.1/connection/websocket"), False)
_BREAK = "wss://realtime.us-east-1.platform.kick.com/connection/websocket?x=\r\nGET /secret HTTP/1.1"
check("a websocket address with a line break is refused", chatfeed.kick_socket_allowed(_BREAK), False)
check("a normal kick query is still allowed",
      chatfeed.kick_socket_allowed("wss://realtime.us-east-1.platform.kick.com/connection/websocket?token=abc"), True)
with patch("studio.chatfeed.socket.create_connection", side_effect=AssertionError("network")):
    try:
        chatfeed.open_websocket("wss://evil.example/connection/websocket")
        check("opening a foreign websocket is refused first", False)
    except chatfeed.ChatFault as exc:
        check("opening a foreign websocket is refused first", exc.code, "format")
check("the guest token is read", chatfeed.kick_token({"data": {"token": "guest.token.example"}}), "guest.token.example")

who, kinds = chatfeed.kick_frame_people("{}\n" + kick_message(7))
check("a kick message counts the sender id", who, ["7"])
check("a ping in the same frame is noticed", "ping" in kinds and "chat" in kinds, True)
check("the kick message text is not returned", SECRET not in json.dumps(who), True)
check("the kick display name is not returned", "alice" not in json.dumps(who) and NAME not in json.dumps(who), True)
hosts, host_kinds = chatfeed.kick_frame_people(json.dumps({"push": {"pub": {"data": {
    "event": "App\\Events\\StreamHostEvent", "data": json.dumps({"host_username": NAME, "number_viewers": 10})}}}}))
check("a host announcement is not a chat message", hosts == [] and "chat" not in host_kinds, True)
try:
    chatfeed.kick_frame_people('{"error":{"code":103,"message":"permission denied"}}')
    check("a refused subscription is blocked", False)
except chatfeed.ChatFault as exc:
    check("a refused subscription is blocked", exc.code, "blocked")
try:
    chatfeed.kick_frame_people("this is not json")
    check("a frame that is not json is a format fault", False)
except chatfeed.ChatFault as exc:
    check("a frame that is not json is a format fault", exc.code, "format")

check("the first wait is five seconds", chatfeed.wait_seconds(1, "youtube_timeout"), 5)
check("the next wait is longer", chatfeed.wait_seconds(2, "youtube_timeout"), 10)
check("ordinary waits stop growing", chatfeed.wait_seconds(20, "youtube_timeout"), 120)
check("a refusal waits longer", chatfeed.wait_seconds(1, "kick_http_403"), 30)
check("a refusal also stops growing", chatfeed.wait_seconds(20, "youtube_http_429"), 300)
check("a missing chat waits on its own ladder", chatfeed.wait_seconds(1, "youtube_missing"), 20)

# websocket framing, still with no network
buf = bytearray(bytes([0x81, 0x02, ord("h"), ord("i")]))
check("a server text frame decodes", chatfeed.pop_frames(buf), [(True, 1, b"hi")])
check("the buffer is consumed", bytes(buf), b"")
partial = bytearray(bytes([0x81]))
check("an unfinished frame is left untouched", chatfeed.pop_frames(partial) == [] and bytes(partial) == bytes([0x81]), True)
masked = bytearray(chatfeed.encode_client_frame(1, b"hi"))
check("a client frame round-trips", chatfeed.pop_frames(masked)[0][2], b"hi")
try:
    chatfeed.pop_frames(bytearray(bytes([0x81, 127]) + (2_000_000).to_bytes(8, "big")))
    check("an oversized frame is refused", False)
except chatfeed.ChatFault as exc:
    check("an oversized frame is refused", exc.code, "format")
check("the sample websocket accept value matches the standard",
      chatfeed.accept_value("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")


class Raw:
    def __init__(self, data):
        self.data = data if isinstance(data, list) else [data]
        self.sent = b""

    def recv(self, n):
        if not self.data:
            return b""
        chunk = self.data.pop(0)
        if len(chunk) <= n:
            return chunk
        self.data.insert(0, chunk[n:])
        return chunk[:n]

    def sendall(self, data):
        self.sent += data

    def settimeout(self, seconds):
        pass

    def close(self):
        pass


key = "dGhlIHNhbXBsZSBub25jZQ=="
accept = chatfeed.accept_value(key).encode()
opened = Raw(b"HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: " + accept
             + b"\r\n\r\n" + bytes([0x89, 0x00, 0x81, 0x02, ord("h"), ord("i")]))
rest = chatfeed.read_handshake(opened, key)
socket_text = chatfeed.WebSocket(opened, rest).recv_text(1)
check("a handshake leftover is read, and a ping is answered", socket_text, "hi")
check("the ping answer is a pong frame", opened.sent[0], 0x8A)
try:
    chatfeed.read_handshake(Raw(b"HTTP/1.1 403 Forbidden\r\n\r\n"), key)
    check("a refused handshake is http 403", False)
except chatfeed.ChatFault as exc:
    check("a refused handshake is http 403", exc.code, "http_403")
try:
    chatfeed.read_handshake(Raw(b"HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: bm9wZQ==\r\n\r\n"), key)
    check("a bad accept value is a format fault", False)
except chatfeed.ChatFault as exc:
    check("a bad accept value is a format fault", exc.code, "format")
try:
    chatfeed.read_handshake(Raw(b"HTTP/1.1 101 Switching Protocols\r\n\r\n"), key)
    check("a handshake without the accept value is refused", False)
except chatfeed.ChatFault as exc:
    check("a handshake without the accept value is refused", exc.code, "format")


def silence(made):
    made.chat_wait = lambda seconds: made.stop_flag.set()


def burst_request(authors):
    body = poll(authors)

    def request(method, url, payload, headers):
        check("the reader stays on the public youtube host", chatfeed.allowed_http(url.split("?")[0] + ("?v=abcdefghijk" if "live_chat?" in url else "")), True)
        if method == "GET":
            return 200, chat_page().encode()
        check("the reader asks for the unfiltered chat", payload["continuation"], "LIVETOK")
        return 200, json.dumps(body).encode()
    return request


# ---- the same spike watcher Twitch already uses
crowd = session()
silence(crowd)
chatfeed.run_youtube(crowd.job["source"]["url"], crowd, request=burst_request([author(i) for i in range(16)]))
crowd._watch_spikes()
check("a youtube burst is a chat jump", crowd.spike is not None and "chat" in crowd.spike["why"], True)
check("the recording is still fine", not crowd.ended and not crowd.job.get("error") and not crowd.job.get("recording_faults"), True)
blob = kept(crowd)
check("youtube message text is not stored", SECRET not in blob, True)
check("youtube display names are not stored", NAME not in blob, True)
check("the continuation is not stored on the job", "LIVETOK" not in blob and "AIzaSy" not in blob, True)

flood = session()
silence(flood)
chatfeed.run_youtube(flood.job["source"]["url"], flood, request=burst_request([author(1)] * 40))
flood._watch_spikes()
check("one youtube account repeating itself is not a jump", flood.spike, None)

shared = session()
for second in range(72, 80):
    shared.samples = second * live.SR
    for i in range(4):
        shared._note_chat(f"p{i}")
shared._watch_spikes()
check("ids counted one second at a time use the same rule as twitch", shared.spike is not None and "chat" in shared.spike["why"], True)

channel = session("https://www.youtube.com/@Example/live")
silence(channel)
seen = []

def channel_request(method, url, payload, headers):
    seen.append(url.split("?")[0])
    if method == "GET" and "/live_chat" not in url:
        check("the channel page is the public live page", url, "https://www.youtube.com/@Example/live")
        return 200, b'<link rel="canonical" href="https://www.youtube.com/watch?v=abcdefghijk">'
    if method == "GET":
        check("the chat page is asked for that video", "v=abcdefghijk" in url, True)
        return 200, chat_page().encode()
    return 200, json.dumps(poll([author(i) for i in range(16)])).encode()

chatfeed.run_youtube(channel.job["source"]["url"], channel, request=channel_request)
check("a channel link is resolved before the chat page", seen[0].endswith("/@Example/live") and "/live_chat" in seen[1], True)


def fail_request(code):
    def request(method, url, payload, headers):
        raise chatfeed.ChatFault(code)
    return request


warnings = []
paused = session()
paused.stop_flag = Flag(2)
with patch.object(live.log, "warning", lambda *args, **kwargs: warnings.append(args[0] % args[1:])):
    chatfeed.run_youtube(paused.job["source"]["url"], paused, request=fail_request("timeout"))
check("a timeout waits, then waits longer", paused.stop_flag.waits, [5, 10])
check("the fault code is the timeout", paused.chat_fault, "youtube_timeout")
check("chat stays off so loudness is what counts", paused.chat_on, False)
check("the same fault is logged once", warnings, ["Live chat paused (%s)" % "youtube_timeout"])
check("a chat fault is not a recording fault", not paused.job.get("error") and not paused.job.get("recording_faults"), True)
check("the log line has no message text", SECRET not in " ".join(warnings), True)

refused = session()
refused.stop_flag = Flag(2)
with patch.object(live.log, "warning"):
    chatfeed.run_youtube(refused.job["source"]["url"], refused, request=fail_request("http_403"))
check("a refusal backs off for longer", refused.stop_flag.waits, [30, 60])
check("the fault code names the refusal", refused.chat_fault, "youtube_http_403")

broken = session()
broken.stop_flag = Flag(1)

def broken_request(method, url, payload, headers):
    if method == "GET":
        return 200, chat_page().encode()
    return 200, b"this is not json"

with patch.object(live.log, "warning", lambda *args, **kwargs: warnings.append("x")):
    chatfeed.run_youtube(broken.job["source"]["url"], broken, request=broken_request)
check("a bad chat reply is a format fault and does not escape", broken.chat_fault, "youtube_format")

stopped = session()
stopped.stop_flag.set()
called = []
chatfeed.run_youtube(stopped.job["source"]["url"], stopped, request=lambda *args: called.append(1))
check("a stopped recording does not ask for chat", called, [])


class FakeClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


opened_clients = []

def fake_client():
    made = FakeClient()
    opened_clients.append(made)
    return made

def fake_http(method, url, body, headers, client, limit=1):
    check("the live reader only calls an allowed address", chatfeed.allowed_http(url.split("?")[0]), True)
    raise chatfeed.ChatFault("timeout")

wired = session()
wired.stop_flag = Flag(1)
with patch.object(chatfeed, "_client", fake_client), patch.object(chatfeed, "http_request", fake_http), \
        patch.object(live.log, "warning"):
    chatfeed.run_youtube(wired.job["source"]["url"], wired)
check("the live reader uses one client and closes it", len(opened_clients) == 1 and opened_clients[0].closed, True)


class KickSock:
    def __init__(self, frames, made):
        self.frames = list(frames)
        self.sent = []
        self.made = made

    def send_text(self, text):
        self.sent.append(text)

    def recv_text(self, timeout):
        if not self.frames:
            return None
        return self.frames.pop(0)

    def close(self):
        self.sent.append("close")


def kick_request(method, url, payload, headers):
    check("kick reads stay on kick's public hosts", chatfeed.allowed_http(url), True)
    if method == "GET":
        return 200, json.dumps({"id": 42, "slug": "example", "user": {"username": NAME},
                                "livestream": {"session_title": SECRET}, "chatroom": {"id": 99}}).encode()
    if url.endswith("/auth/connection"):
        check("the guest call sends only a client id", set(payload), {"client_id"})
        return 200, json.dumps({"data": {"token": "guest.token.example"}}).encode()
    check("only the current feed is accepted", payload["capabilities"]["accepted_providers"], [{"provider": "centrifugo"}])
    return 200, json.dumps({"data": {"connections": [{"provider": "centrifugo", "credentials": {
        "url": "wss://realtime.us-east-1.platform.kick.com/connection/websocket"}}]}}).encode()


kick = session("https://kick.com/example")
frames = ['{"id":1,"connect":{"client":"c","ping":25,"ttl":2700}}', '{"id":2,"subscribe":{}}', "{}"]
frames += [kick_message(i) for i in range(16)]
sock = KickSock(frames, kick)
original = kick.chat_note

def note(person, reaction=""):
    original(person, reaction)
    if kick.chat_total >= 16:
        kick.stop_flag.set()

kick.chat_note = note
chatfeed.run_kick(kick.job["source"]["url"], kick, request=kick_request, connect=lambda url: sock)
kick._watch_spikes()
check("a kick burst is a chat jump", kick.spike is not None and "chat" in kick.spike["why"], True)
check("kick subscribes to that room", any("chatrooms.99.v2" in line for line in sock.sent), True)
check("a kick ping is answered", "{}" in sock.sent, True)
check("the socket is closed", "close" in sock.sent, True)
kick_blob = kept(kick)
check("kick message text is not stored", SECRET not in kick_blob, True)
check("kick display names are not stored", NAME not in kick_blob and "alice" not in kick_blob, True)
check("the guest token is not stored on the job", "guest.token" not in kick_blob, True)
check("the kick recording is still fine", not kick.ended and not kick.job.get("error"), True)

old = session()
old.samples = 0
old._note_chat("early")
old.samples = 700 * live.SR
old._note_chat("later")
check("chat counts older than the window are dropped", 0 not in old.chat and 700 in old.chat, True)

# ---- the switch, and that twitch is unchanged
with patch.object(config, "YOUTUBE_CHAT", True), patch("studio.live.threading.Thread") as made:
    on = session("https://www.youtube.com/@Example/live")
    on._start_chat()
    check("youtube chat starts one reader", made.call_args.kwargs.get("args"), ("youtube",))
with patch.object(config, "YOUTUBE_CHAT", False), patch("studio.live.threading.Thread") as made:
    off = session("https://www.youtube.com/@Example/live")
    off._start_chat()
    check("youtube chat can be switched off", made.call_count, 0)
with patch.object(config, "KICK_CHAT", False), patch("studio.live.threading.Thread") as made:
    off = session("https://kick.com/example")
    off._start_chat()
    check("kick chat can be switched off", made.call_count, 0)
with patch.object(config, "YOUTUBE_CHAT", True), patch("studio.live.threading.Thread") as made:
    on = session("https://kick.com/youtube")
    on._start_chat()
    check("a kick channel whose name says youtube stays on kick", made.call_count, 1)
    check("that kick reader is the kick reader", made.call_args.kwargs.get("args"), ("kick",))
with patch("studio.live.threading.Thread") as made:
    twitch = session("https://www.twitch.tv/SomeOne")
    twitch._start_chat()
    check("twitch still starts its own reader", made.call_args.kwargs.get("args"), ("someone",))

text = Path("studio/config.py").read_text(encoding="utf-8")
check("youtube chat defaults on", 'YOUTUBE_CHAT = env("PEAKCUT_YOUTUBE_CHAT", "1") != "0"' in text, True)
check("kick chat defaults on", 'KICK_CHAT = env("PEAKCUT_KICK_CHAT", "1") != "0"' in text, True)
example = Path(".env.example").read_text(encoding="utf-8")
check("the env example names both switches", "PEAKCUT_YOUTUBE_CHAT" in example and "PEAKCUT_KICK_CHAT" in example, True)
page = Path("web/index.html").read_text(encoding="utf-8")
check("the live card can say chat is paused", "L.chat_fault" in page and "Loudness still counts" in page, True)
check("both switches are on in this process", config.YOUTUBE_CHAT and config.KICK_CHAT, True)


class _FileStream:
    """A platform reply whose playable address is not https. No socket is opened."""

    def __init__(self, opts):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        return {"is_live": True, "title": "Fixture", "uploader": "Fixture",
                "requested_formats": [{"url": "file:///etc/passwd"}, {"url": "https://127.0.0.1/live.m3u8"},
                                      {"url": "https://10.1.1.5/live.m3u8"}, {"url": "https://169.254.169.254/latest"}]}


with patch("yt_dlp.YoutubeDL", _FileStream):
    try:
        leaked = live.resolve("https://kick.com/someone")
    except live.CaptureUnavailable as exc:
        check("a file, loopback or private address is not passed to ffmpeg", exc.code, "missing_stream_address")
    else:
        check("a file, loopback or private address is not passed to ffmpeg", leaked.get("urls"), [])
with patch("yt_dlp.YoutubeDL", type("Ok", (), {
    "__init__": lambda self, opts: None,
    "__enter__": lambda self: self,
    "__exit__": lambda self, *a: False,
    "extract_info": lambda self, url, download=False: {
        "is_live": True, "title": "Fixture", "uploader": "Fixture",
        "url": "https://video.example.com/live.m3u8"}})):
    try:
        fine = live.resolve("https://kick.com/someone")
        check("an https stream address is still used", fine.get("urls"), ["https://video.example.com/live.m3u8"])
    except live.CaptureUnavailable as exc:
        check("an https stream address is still used", exc.code, "missing_stream_address")

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)
for folder in dirs:
    shutil.rmtree(folder, ignore_errors=True)
sys.exit(1 if fails else 0)
