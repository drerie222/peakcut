"""Live chat from YouTube and Kick, counted the same way as Twitch.

Twitch chat arrives over IRC. YouTube and Kick do not offer that. What they do offer, with no
developer account and no login, is the feed their own watch page already uses: YouTube's public
live-chat continuation, and Kick's public guest websocket. This module reads those two feeds and
reports one person per message, and a short reaction label when the line is a laugh, a hype,
a shock or a request to clip. It does not keep the message, the display name, or a recording of
the chat.

Both feeds are unofficial. They can change, refuse the connection, or come back in a shape this
code does not know. Every one of those cases is a short fault code and a wait. The recording is
not stopped and is not slowed down by it. The next attempt waits longer, up to a few minutes, so a
refusal is not hammered.

A fault code is one of: timeout, network, http_403, http_429, http_NNN, format, missing, blocked.
The session stores it with a youtube_ or kick_ prefix.
"""
import base64
import hashlib
import json
import os
import re
import socket
import ssl
import time
from urllib.parse import quote, urlsplit

import httpx

from . import config, reactions

_CODE = re.compile(r"[a-z0-9_]{3,32}")
_PERSON = re.compile(r"[a-z0-9_.:-]{1,64}")
_VIDEO = re.compile(r"[A-Za-z0-9_-]{11}")
_KICK_HOST = re.compile(r"realtime\.[a-z0-9-]{1,32}\.platform\.kick\.com")
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_PAGE_LIMIT = 2_500_000
_POLL_LIMIT = 1_500_000
_FRAME_LIMIT = 1_048_576
_TOKEN_LIMIT = 20_000
# How long one quiet socket may sit before it is treated as dead. Kick's own ping is about 25 seconds,
# so this has to be longer than that or a quiet room would reconnect all the time.
_QUIET_SECONDS = 90
_POLL_FLOOR = 5.0
_POLL_CAP = 30.0
_HOLD_FOR = 30 * 60

# Message kinds that mean a person said something. YouTube's own "people are watching" line is not one of them.
_SAID = ("liveChatTextMessageRenderer", "liveChatPaidMessageRenderer", "liveChatPaidStickerRenderer",
         "liveChatMembershipItemRenderer")


class ChatFault(Exception):
    """The feed could not be read. `code` is the short name written to the log. The body is not kept."""

    def __init__(self, code):
        self.code = code if _CODE.fullmatch(code or "") else "format"
        super().__init__(self.code)


def person_key(raw):
    """A stable id for one person, or nothing.

    A display name is not kept. A message is not kept. An id that is not a short token is dropped,
    and the message is still counted by the caller as one message with no name on it."""
    if isinstance(raw, bool) or raw is None:
        return ""
    text = str(raw).strip().lower()
    return text if _PERSON.fullmatch(text) else ""


def wait_seconds(attempt, code):
    """How long to sit after a fault, in seconds. It grows, and it stops growing."""
    step = max(0, min(int(attempt or 1) - 1, 6))
    text = str(code or "")
    if text.endswith(("http_403", "http_429", "blocked")):
        return min(300, 30 * (2 ** step))
    if text.endswith("missing"):
        return min(180, 20 * (2 ** step))
    return min(120, 5 * (2 ** step))


def poll_wait(timeout_ms):
    """The pause YouTube asks for between reads, kept inside a small range so a wild number cannot stall."""
    try:
        seconds = float(timeout_ms) / 1000.0
    except (TypeError, ValueError):
        seconds = _POLL_FLOOR
    if seconds != seconds:  # NaN
        seconds = _POLL_FLOOR
    return min(_POLL_CAP, max(_POLL_FLOOR, seconds))


def allowed_http(url):
    """True only for the public chat pages this module is allowed to open."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    path = parts.path or ""
    if ".." in path:
        return False
    if host == "www.youtube.com":
        return path.startswith(("/live_chat", "/youtubei/v1/live_chat/get_live_chat", "/watch",
                                "/@", "/channel/", "/c/", "/user/", "/live"))
    if host == "kick.com":
        return path.startswith("/api/v2/channels/")
    if host == "web.kick.com":
        return path.startswith("/api/v1/realtime/")
    return False


def kick_socket_allowed(url):
    """True only for Kick's own realtime websocket. Anything else is refused before a connection is opened.

    The address is copied into the opening request line, so a line break or a space from the
    channel reply would change that request. Only a plain printable address is accepted."""
    if not isinstance(url, str) or any(ord(ch) < 33 or ord(ch) > 126 for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "wss" or parts.username or parts.password or parts.port not in (None, 443):
        return False
    if not _KICK_HOST.fullmatch(host):
        return False
    return (parts.path or "").rstrip("/") == "/connection/websocket"


def youtube_video_id(url):
    """The video id when the link already carries one. A channel link has none."""
    try:
        parts = urlsplit(url if "://" in (url or "") else "https://" + (url or ""))
    except ValueError:
        return ""
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host == "youtu.be":
        part = parts.path.strip("/").split("/")[0]
        return part if _VIDEO.fullmatch(part or "") else ""
    if host != "youtube.com":
        return ""
    query = ""
    for bit in (parts.query or "").split("&"):
        if bit.startswith("v=") and _VIDEO.fullmatch(bit[2:]):
            query = bit[2:]
            break
    if query:
        return query
    match = re.search(r"/(?:live|shorts)/([A-Za-z0-9_-]{11})(?:/|$)", parts.path or "")
    return match.group(1) if match else ""


def youtube_id_from_html(html):
    """The live video id from a channel's public live page, or nothing."""
    match = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{11})"', html or "")
    if match:
        return match.group(1)
    match = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', html or "")
    return match.group(1) if match else ""


def _object_after(html, marker):
    """The JSON object that follows a page marker, or nothing if it does not close."""
    at = (html or "").find(marker)
    if at < 0:
        return ""
    start = html.find("{", at)
    if start < 0:
        return ""
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(html)):
        ch = html[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return html[start:i + 1]
    return ""


def _title(node):
    title = node.get("title") if isinstance(node, dict) else None
    if isinstance(title, str):
        return title.strip().lower()
    if isinstance(title, dict) and isinstance(title.get("simpleText"), str):
        return title["simpleText"].strip().lower()
    return ""


def _continuation_string(node):
    if not isinstance(node, dict):
        return ""
    for key in ("reloadContinuationData", "timedContinuationData", "invalidationContinuationData"):
        block = node.get(key)
        if isinstance(block, dict) and isinstance(block.get("continuation"), str):
            return block["continuation"]
    inner = node.get("continuation")
    if isinstance(inner, str):
        return inner
    if isinstance(inner, dict):
        return _continuation_string(inner)
    return ""


def _collect_continuations(node):
    """(label, token) pairs from a live-chat page. The walk stops if the page is absurdly large."""
    found = []
    stack = [node]
    seen = 0
    while stack and seen < 200_000:
        cur = stack.pop()
        seen += 1
        if isinstance(cur, dict):
            title = _title(cur)
            if title in ("live chat", "top chat"):
                token = _continuation_string(cur)
                if token:
                    found.append((title, token))
            for key in ("reloadContinuationData", "timedContinuationData", "invalidationContinuationData"):
                block = cur.get(key)
                if isinstance(block, dict) and isinstance(block.get("continuation"), str):
                    found.append(("raw", block["continuation"]))
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return found


def _prefer(found):
    """The unfiltered live chat when the page offers it, otherwise the continuation the page itself uses."""
    for label in ("live chat", "raw", "top chat"):
        for name, token in found:
            if name == label and token:
                return token
    return ""


def youtube_bootstrap(html):
    """From the public live-chat page: the continuation, the page's own key and its client version.

    The key is the one YouTube prints on the page for every visitor. It is not an account key, and
    it is not kept past this call except as the next request's address."""
    text = html or ""
    key_match = re.search(r'"INNERTUBE_API_KEY":"([A-Za-z0-9_-]{20,80})"', text)
    version_match = re.search(r'"INNERTUBE_CLIENT_VERSION":"([0-9.]{4,20})"', text)
    if "ytInitialData" not in text:
        raise ChatFault("missing")
    raw = _object_after(text, "ytInitialData")
    if not raw:
        raise ChatFault("format")
    try:
        found = _collect_continuations(json.loads(raw))
    except json.JSONDecodeError:
        raise ChatFault("format") from None
    token = _prefer(found)
    if not token:
        raise ChatFault("missing")
    if len(token) > _TOKEN_LIMIT:
        raise ChatFault("format")
    return {"continuation": token, "key": key_match.group(1) if key_match else "",
            "version": version_match.group(1) if version_match else "2.20260101.01.00"}


def _author_key(renderer):
    if not isinstance(renderer, dict):
        return ""
    return person_key(renderer.get("authorExternalChannelId"))


def _plain_message(renderer):
    """The words of one YouTube message, only long enough to classify. Not returned to the caller."""
    message = renderer.get("message") if isinstance(renderer, dict) else None
    if not isinstance(message, dict):
        return ""
    if isinstance(message.get("simpleText"), str):
        return message["simpleText"][:120]
    runs = message.get("runs")
    if not isinstance(runs, list):
        return ""
    parts = []
    size = 0
    for run in runs[:30]:
        if not isinstance(run, dict):
            continue
        piece = run.get("text") if isinstance(run.get("text"), str) else ""
        if not piece:
            emoji = run.get("emoji") if isinstance(run.get("emoji"), dict) else {}
            piece = emoji.get("emojiId") if isinstance(emoji.get("emojiId"), str) else ""
            if not piece:
                shortcuts = emoji.get("shortcuts")
                if isinstance(shortcuts, list) and shortcuts and isinstance(shortcuts[0], str):
                    piece = shortcuts[0].strip(":")
        if not piece:
            continue
        parts.append(piece)
        size += len(piece)
        if size >= 120:
            break
    return " ".join(parts)[:120]


def _reaction_mark(text):
    if not config.CHAT_REACTIONS or not text:
        return ""
    kind, wave = reactions.classify(text)
    return (kind, wave) if kind or wave else ""


def youtube_notes(payload):
    """(rows, next continuation, seconds to wait). Each row is a person id and a reaction mark.

    The mark is a short label or nothing. The message and the display name are not in the row."""
    if not isinstance(payload, dict):
        raise ChatFault("format")
    live = (payload.get("continuationContents") or {}).get("liveChatContinuation")
    if not isinstance(live, dict):
        raise ChatFault("format")
    notes = []
    for action in (live.get("actions") or [])[:500]:
        if not isinstance(action, dict) or "replayChatItemAction" in action:
            continue
        item = (action.get("addChatItemAction") or {}).get("item")
        if not isinstance(item, dict):
            continue
        for name in _SAID:
            renderer = item.get(name)
            if isinstance(renderer, dict):
                mark = _reaction_mark(_plain_message(renderer)) if config.CHAT_REACTIONS else ""
                notes.append((_author_key(renderer), mark))
                break
    chosen = ""
    timeout_ms = 5000
    for block in live.get("continuations") or []:
        if not isinstance(block, dict):
            continue
        for kind in ("timedContinuationData", "invalidationContinuationData", "reloadContinuationData"):
            data = block.get(kind)
            if isinstance(data, dict) and isinstance(data.get("continuation"), str) and data["continuation"]:
                if not chosen or kind == "timedContinuationData":
                    chosen = data["continuation"]
                    if kind == "timedContinuationData":
                        timeout_ms = data.get("timeoutMs", timeout_ms)
                if kind == "timedContinuationData":
                    break
        if chosen and isinstance(block.get("timedContinuationData"), dict):
            break
    if not chosen or len(chosen) > _TOKEN_LIMIT:
        raise ChatFault("missing" if not chosen else "format")
    return notes, chosen, poll_wait(timeout_ms)


def youtube_people(payload):
    """(person ids, next continuation, seconds to wait). The words of each message are ignored."""
    notes, nxt, pause = youtube_notes(payload)
    return [person for person, _mark in notes], nxt, pause


def kick_slug(url):
    try:
        parts = urlsplit(url if "://" in (url or "") else "https://" + (url or ""))
    except ValueError:
        return ""
    host = (parts.hostname or "").lower().removeprefix("www.")
    if host != "kick.com":
        return ""
    slug = (parts.path or "").strip("/").split("/")[0]
    return slug if re.fullmatch(r"[\w-]{2,40}", slug) else ""


def _num(value):
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value.isdigit() and int(value) > 0:
        return int(value)
    return 0


def kick_ids(payload):
    """(channel id, chatroom id) from Kick's public channel JSON. The rest of the channel is ignored."""
    if not isinstance(payload, dict):
        raise ChatFault("format")
    room = payload.get("chatroom") if isinstance(payload.get("chatroom"), dict) else {}
    chatroom = _num(room.get("id"))
    channel = _num(payload.get("id")) or _num(room.get("chatable_id"))
    if not chatroom:
        raise ChatFault("missing")
    return (str(channel) if channel else ""), str(chatroom)


def kick_ws_url(payload):
    """The websocket address Kick's page was just given, if it is Kick's own realtime host."""
    data = payload.get("data") if isinstance(payload, dict) else None
    connections = data.get("connections") if isinstance(data, dict) else None
    if not isinstance(connections, list):
        raise ChatFault("format")
    for item in connections:
        if not isinstance(item, dict) or item.get("provider") != "centrifugo":
            continue
        creds = item.get("credentials") if isinstance(item.get("credentials"), dict) else {}
        url = creds.get("url") if isinstance(creds.get("url"), str) else ""
        if kick_socket_allowed(url):
            return url
    raise ChatFault("format")


def kick_token(payload):
    """The guest token. It is returned to the caller and not written anywhere else."""
    data = payload.get("data") if isinstance(payload, dict) else None
    token = data.get("token") if isinstance(data, dict) else ""
    if not isinstance(token, str) or not token or len(token) > _TOKEN_LIMIT:
        raise ChatFault("format")
    return token


def kick_frame_notes(text):
    """Rows of (person id, reaction mark) from one Centrifugo frame, and a label for what else it was.

    The label is ping, connect, subscribe, chat or other. The message text is never returned.
    """
    notes = []
    kinds = []
    for line in (text or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            raise ChatFault("format") from None
        if not isinstance(msg, dict):
            raise ChatFault("format")
        if msg == {}:
            kinds.append("ping")
            continue
        if isinstance(msg.get("error"), dict):
            code = msg["error"].get("code")
            if code in (103, 3500, 4003):
                raise ChatFault("blocked")
            raise ChatFault("network")
        if isinstance(msg.get("connect"), dict) and "id" in msg:
            kinds.append("connect")
        if isinstance(msg.get("subscribe"), dict):
            kinds.append("subscribe")
        push = msg.get("push") if isinstance(msg.get("push"), dict) else {}
        if "disconnect" in push:
            raise ChatFault("network")
        pub = push.get("pub") if isinstance(push.get("pub"), dict) else {}
        data = pub.get("data") if isinstance(pub.get("data"), dict) else {}
        event = str(data.get("event") or "")
        if not event.endswith("ChatMessageEvent"):
            continue
        raw = data.get("data")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                continue
        if not isinstance(raw, dict):
            continue
        sender = raw.get("sender") if isinstance(raw.get("sender"), dict) else {}
        content = raw.get("content") if isinstance(raw.get("content"), str) else ""
        notes.append((person_key(sender.get("id")), _reaction_mark(content[:120])))
        kinds.append("chat")
    return notes, kinds


def kick_frame_people(text):
    """Person ids from one Centrifugo frame, and a label for what else the frame was.

    The label is ping, connect, subscribe, chat or other. The message text is never returned.
    """
    notes, kinds = kick_frame_notes(text)
    return [person for person, _mark in notes], kinds


def _http_fault(status):
    try:
        status = int(status)
    except (TypeError, ValueError):
        return "network"
    if status == 403:
        return "http_403"
    if status == 429:
        return "http_429"
    if 400 <= status <= 599:
        return f"http_{status}"
    return "network"


def http_request(method, url, body, headers, client, limit=_POLL_LIMIT):
    """One HTTPS read, size-capped, and only to a host this module is allowed to talk to."""
    if not allowed_http(url):
        raise ChatFault("format")
    try:
        resp = client.stream(method, url, json=body if body is not None else None, headers=headers or {})
        with resp as response:
            status = response.status_code
            if 300 <= status < 400:
                raise ChatFault("missing")
            if status >= 400:
                raise ChatFault(_http_fault(status))
            raw = bytearray()
            for chunk in response.iter_bytes(8192):
                raw += chunk
                if len(raw) > limit:
                    raise ChatFault("format")
            return status, bytes(raw)
    except ChatFault:
        raise
    except httpx.TimeoutException:
        raise ChatFault("timeout") from None
    except httpx.HTTPError:
        raise ChatFault("network") from None


def _loads(raw, limit):
    if len(raw) > limit:
        raise ChatFault("format")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise ChatFault("format") from None


def _ua():
    from .profiles import UA
    return UA["User-Agent"]


def _youtube_headers():
    # SOCS=CAI is the consent cookie the watch page sets so the chat page is the chat page.
    # It does not sign anyone in.
    return {"User-Agent": _ua(), "Accept-Language": "en-US,en;q=0.9", "Cookie": "SOCS=CAI"}


def _kick_headers():
    return {"User-Agent": _ua(), "Accept": "application/json", "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://kick.com", "Referer": "https://kick.com/"}


def _channel_live(url):
    parts = urlsplit(url if "://" in (url or "") else "https://" + (url or ""))
    host = (parts.hostname or "").lower().removeprefix("m.")
    if host not in ("youtube.com", "www.youtube.com"):
        raise ChatFault("missing")
    path = parts.path or "/"
    if ".." in path or path.startswith("//"):
        raise ChatFault("missing")
    if not path.endswith("/live"):
        path = path.rstrip("/") + "/live"
    return "https://www.youtube.com" + path


def _client():
    return httpx.Client(timeout=12, follow_redirects=False,
                        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1))


def _youtube_session(url, sink, request):
    video = youtube_video_id(url)
    headers = _youtube_headers()
    if video:
        page = "https://www.youtube.com/live_chat?is_popout=1&v=" + quote(video)
        _, raw = request("GET", page, None, headers)
    else:
        _, raw = request("GET", _channel_live(url), None, headers)
        video = youtube_id_from_html(raw.decode("utf-8", "replace"))
        if not video:
            raise ChatFault("missing")
        _, raw = request("GET", "https://www.youtube.com/live_chat?is_popout=1&v=" + quote(video), None, headers)
    boot = youtube_bootstrap(raw.decode("utf-8", "replace"))
    continuation = boot["continuation"]
    while not sink.chat_stopped():
        endpoint = "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat?prettyPrint=false"
        if boot["key"]:
            endpoint += "&key=" + quote(boot["key"])
        body = {"context": {"client": {"hl": "en", "gl": "US", "clientName": "WEB",
                                       "clientVersion": boot["version"]}},
                "continuation": continuation}
        _, raw = request("POST", endpoint, body, {**headers, "Content-Type": "application/json"})
        notes, continuation, pause = youtube_notes(_loads(raw, _POLL_LIMIT))
        for person, mark in notes:
            sink.chat_note(person, mark)
        sink.chat_ready()
        sink.chat_wait(pause)


def run_youtube(url, sink, request=None):
    """Read one YouTube live chat until the recording stops. Failures wait, then try again."""
    client = None
    if request is None:
        client = _client()

        def request(method, address, body, headers):
            return http_request(method, address, body, headers, client, _PAGE_LIMIT if method == "GET" else _POLL_LIMIT)
    try:
        while not sink.chat_stopped():
            try:
                _youtube_session(url, sink, request)
            except ChatFault as exc:
                sink.chat_fail("youtube_" + exc.code)
            except Exception:  # noqa: BLE001 - one bad page must not stop the recording
                sink.chat_fail("youtube_format")
    finally:
        if client is not None:
            client.close()


def _kick_prepare(url, request):
    slug = kick_slug(url)
    if not slug:
        raise ChatFault("missing")
    headers = _kick_headers()
    _, raw = request("GET", "https://kick.com/api/v2/channels/" + quote(slug), None, headers)
    channel, room = kick_ids(_loads(raw, _POLL_LIMIT))
    client_id = os.urandom(16).hex()
    offered = {"client": {"id": client_id, "type": "web"},
               "capabilities": {"accepted_providers": [{"provider": "centrifugo"}]}}
    where = ("https://web.kick.com/api/v1/realtime/channels/" + quote(channel) + "/chat/connection"
             if channel else "https://web.kick.com/api/v1/realtime/connection")
    _, raw = request("POST", where, offered, headers)
    socket_url = kick_ws_url(_loads(raw, _POLL_LIMIT))
    _, raw = request("POST", "https://web.kick.com/api/v1/realtime/auth/connection",
                    {"client_id": client_id}, headers)
    return socket_url, kick_token(_loads(raw, _POLL_LIMIT)), room


def _kick_talk(sock, token, room, sink):
    if not re.fullmatch(r"\d{1,12}", room or ""):
        raise ChatFault("format")
    sock.send_text(json.dumps({"id": 1, "connect": {"token": token, "name": "js"}}))
    subscribed = False
    deadline = time.monotonic() + 20
    started = time.monotonic()
    empty_at = 0.0
    while not sink.chat_stopped():
        if time.monotonic() - started > _HOLD_FOR:
            return
        text = sock.recv_text(40)
        now = time.monotonic()
        if text is None:
            if empty_at and now - empty_at < 0.05:
                raise ChatFault("timeout")
            empty_at = now
            if now > deadline:
                raise ChatFault("timeout")
            continue
        empty_at = 0.0
        notes, kinds = kick_frame_notes(text)
        if "ping" in kinds:
            sock.send_text("{}")
        if "connect" in kinds and not subscribed:
            sock.send_text(json.dumps({"id": 2, "subscribe": {"channel": f"chatrooms.{room}.v2"}}))
        if "connect" in kinds or "subscribe" in kinds or "ping" in kinds or notes:
            subscribed = subscribed or "subscribe" in kinds
            deadline = now + _QUIET_SECONDS
        for person, mark in notes:
            sink.chat_note(person, mark)
        if subscribed or notes:
            sink.chat_ready()
        if not subscribed and now > deadline:
            raise ChatFault("timeout")


def run_kick(url, sink, request=None, connect=None):
    """Read one Kick live chat until the recording stops. Failures wait, then try again."""
    connect = connect or open_websocket
    while not sink.chat_stopped():
        client = None
        try:
            if request is None:
                client = _client()

                def request_with(method, address, body, headers, client=client):
                    return http_request(method, address, body, headers, client)
                socket_url, token, room = _kick_prepare(url, request_with)
            else:
                socket_url, token, room = _kick_prepare(url, request)
            if client is not None:
                client.close()
                client = None
            started = time.monotonic()
            sock = connect(socket_url)
            try:
                _kick_talk(sock, token, room, sink)
            finally:
                closer = getattr(sock, "close", None)
                if closer:
                    try:
                        closer()
                    except Exception:  # noqa: BLE001
                        pass
            if not sink.chat_stopped() and time.monotonic() - started < 2:
                raise ChatFault("network")
        except ChatFault as exc:
            sink.chat_fail("kick_" + exc.code)
        except Exception:  # noqa: BLE001 - one bad frame must not stop the recording
            sink.chat_fail("kick_format")
        finally:
            if client is not None:
                client.close()


def encode_client_frame(opcode, payload):
    """One masked client frame. The mask is random, as the websocket rules require."""
    mask = os.urandom(4)
    size = len(payload)
    head = bytearray([0x80 | (opcode & 0x0F)])
    if size < 126:
        head.append(0x80 | size)
    elif size < 65536:
        head.append(0x80 | 126)
        head += size.to_bytes(2, "big")
    else:
        head.append(0x80 | 127)
        head += size.to_bytes(8, "big")
    head += mask
    head += bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
    return bytes(head)


def pop_frames(buf, limit=_FRAME_LIMIT):
    """Complete frames as (fin, opcode, payload). An unfinished frame stays in `buf`."""
    frames = []
    while len(buf) >= 2:
        first, second = buf[0], buf[1]
        size = second & 0x7F
        index = 2
        if size == 126:
            if len(buf) < 4:
                break
            size = int.from_bytes(buf[2:4], "big")
            index = 4
        elif size == 127:
            if len(buf) < 10:
                break
            size = int.from_bytes(buf[2:10], "big")
            index = 10
        if size > limit:
            raise ChatFault("format")
        masked = bool(second & 0x80)
        if masked:
            if len(buf) < index + 4:
                break
            mask = bytes(buf[index:index + 4])
            index += 4
        else:
            mask = b""
        if len(buf) < index + size:
            break
        data = bytes(buf[index:index + size])
        del buf[:index + size]
        if mask:
            data = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
        frames.append((bool(first & 0x80), first & 0x0F, data))
    return frames


class WebSocket:
    """A small text websocket. One socket, a short read buffer, no thread of its own."""

    def __init__(self, sock, leftover=b""):
        self.sock = sock
        self.buf = bytearray(leftover)
        self.parts = None

    def send_text(self, text):
        self.sock.sendall(encode_client_frame(1, text.encode("utf-8")))

    def _send(self, opcode, payload):
        self.sock.sendall(encode_client_frame(opcode, payload))

    def recv_text(self, timeout):
        self.sock.settimeout(timeout)
        while True:
            try:
                frames = pop_frames(self.buf)
            except ChatFault:
                raise
            for fin, opcode, data in frames:
                if opcode == 9:
                    self._send(10, data)
                    continue
                if opcode == 10:
                    continue
                if opcode == 8:
                    raise ChatFault("network")
                if opcode == 1:
                    if fin:
                        return data.decode("utf-8", "replace")
                    self.parts = [data]
                    continue
                if opcode == 0 and self.parts is not None:
                    self.parts.append(data)
                    if sum(len(part) for part in self.parts) > _FRAME_LIMIT:
                        raise ChatFault("format")
                    if fin:
                        text = b"".join(self.parts).decode("utf-8", "replace")
                        self.parts = None
                        return text
            try:
                chunk = self.sock.recv(8192)
            except socket.timeout:
                return None
            if not chunk:
                raise ChatFault("network")
            self.buf += chunk
            if len(self.buf) > _PAGE_LIMIT:
                raise ChatFault("format")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def accept_value(key):
    digest = hashlib.sha1((key + _WS_GUID).encode()).digest()
    return base64.b64encode(digest).decode()


def read_handshake(sock, key):
    """Read the opening reply. Returns any bytes that already belong to the first frame."""
    data = bytearray()
    while b"\r\n\r\n" not in data:
        if len(data) > 8192:
            raise ChatFault("format")
        try:
            chunk = sock.recv(1024)
        except socket.timeout:
            raise ChatFault("timeout") from None
        except OSError:
            raise ChatFault("network") from None
        if not chunk:
            raise ChatFault("network")
        data += chunk
    head, rest = bytes(data).split(b"\r\n\r\n", 1)
    first = head.split(b"\r\n", 1)[0].lower()
    if b" 101 " not in first:
        if b" 403 " in first:
            raise ChatFault("http_403")
        if b" 429 " in first:
            raise ChatFault("http_429")
        raise ChatFault("network")
    wanted = accept_value(key).encode()
    matched = False
    for line in head.split(b"\r\n")[1:]:
        if line.lower().startswith(b"sec-websocket-accept:"):
            matched = True
            if line.split(b":", 1)[1].strip() != wanted:
                raise ChatFault("format")
            break
    if not matched:
        raise ChatFault("format")
    return rest


def open_websocket(url, origin="https://kick.com", timeout=12):
    """Open one websocket to a host this module already decided is Kick's."""
    if not kick_socket_allowed(url):
        raise ChatFault("format")
    parts = urlsplit(url)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    try:
        raw = socket.create_connection((parts.hostname, 443), timeout=timeout)
    except socket.timeout:
        raise ChatFault("timeout") from None
    except OSError:
        raise ChatFault("network") from None
    try:
        wrapped = ssl.create_default_context().wrap_socket(raw, server_hostname=parts.hostname)
        wrapped.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (f"GET {path} HTTP/1.1\r\nHost: {parts.hostname}\r\nUpgrade: websocket\r\n"
                   "Connection: Upgrade\r\nSec-WebSocket-Key: " + key + "\r\nSec-WebSocket-Version: 13\r\n"
                   f"Origin: {origin}\r\nUser-Agent: {_ua()}\r\n\r\n")
        wrapped.sendall(request.encode())
        rest = read_handshake(wrapped, key)
    except ChatFault:
        try:
            raw.close()
        except OSError:
            pass
        raise
    except OSError:
        try:
            raw.close()
        except OSError:
            pass
        raise ChatFault("network") from None
    return WebSocket(wrapped, rest)
