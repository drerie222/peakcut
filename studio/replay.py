"""Public chat replay for a past broadcast, reduced to counts per second.

Twitch VODs and YouTube livestream recordings can still show the chat from when they
were live. This reads that public replay with no key and no login. What stays is how
many people spoke in each second, and the same reaction label the live watcher already
uses. The words and the display names are not kept, not logged and not written down.

A missing replay, a refusal or a timeout leaves moment picking on the signals it
already had. Loudness is one of those and is not measured here. The read is capped:
a fixed number of pages, a fixed number of messages, a short time, and one response
size. HTTP 429 stops the read and is not retried.
"""
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import quote, urlsplit

from . import chatfeed, config, reactions

log = logging.getLogger("peakcut.replay")

MAX_PAGES = 40
MAX_MESSAGES = 6000
MAX_BODY = 1_500_000
MAX_PAGE = 2_500_000
PAGE_TIMEOUT = 12
BUDGET = 20.0
TOKEN_LIMIT = 8000
_MAX_OFFSET = 48 * 3600

_TWITCH_QUERY = (
    "query($videoID:ID!,$cursor:Cursor,$offset:Int){"
    "video(id:$videoID){"
    "comments(contentOffsetSeconds:$offset,after:$cursor){"
    "edges{cursor node{contentOffsetSeconds commenter{id} message{fragments{text}}}}"
    "pageInfo{hasNextPage}}}}"
)
_VIDEO = re.compile(r"[A-Za-z0-9_-]{11}")
_KEY = re.compile(r"[A-Za-z0-9_-]{20,80}")
_VERSION = re.compile(r"[0-9.]{4,20}")


class ReplayError(Exception):
    """The replay could not be read. `code` is a short name. The page body is not kept."""

    def __init__(self, code):
        self.code = code if re.fullmatch(r"[a-z0-9_]{3,40}", code or "") else "format"
        super().__init__(self.code)


def _allowed(url):
    """True only for the public replay addresses. Checked before a connection is opened."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    path = parts.path or ""
    if ".." in path or path.startswith("//"):
        return False
    if host == "gql.twitch.tv":
        return path.rstrip("/") == "/gql"
    if host == "www.youtube.com":
        if path == "/watch":
            return True
        return path.startswith("/youtubei/v1/live_chat/get_live_chat_replay")
    return False


class _Guard(urllib.request.HTTPRedirectHandler):
    """A redirect is not followed. The next host is not opened."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReplayError("blocked")


def _read(url, data=None, headers=None):
    """One HTTPS read. The address and the body are not put in the error."""
    if not _allowed(url):
        raise ReplayError("blocked")
    req = urllib.request.Request(
        url, data=data, method="POST" if data is not None else "GET", headers=headers or {})
    try:
        with urllib.request.build_opener(_Guard).open(req, timeout=PAGE_TIMEOUT) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            if not _allowed(resp.geturl()):
                raise ReplayError("blocked")
            raw = resp.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                raise ReplayError("format")
            return status, raw
    except ReplayError:
        raise
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code == 429:
            raise ReplayError("http_429")
        if code == 404:
            raise ReplayError("missing")
        if code == 403:
            raise ReplayError("http_403")
        raise ReplayError(f"http_{code}" if 100 <= code <= 599 else "network")
    except Exception as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
            raise ReplayError("timeout")
        raise ReplayError("network")


def _warn(code):
    """One short code in the log. Not the page, and not a chat line."""
    if code and code not in ("missing", "budget"):
        log.warning("VOD chat replay stopped (%s)", code)


def _target(url):
    """('youtube'|'twitch', video id) or nothing. A channel link and a Kick link are nothing."""
    video = chatfeed.youtube_video_id(url or "")
    if video and _VIDEO.fullmatch(video):
        return "youtube", video
    try:
        parts = urlsplit(url if "://" in (url or "") else "https://" + (url or ""))
    except ValueError:
        return "", ""
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host != "twitch.tv":
        return "", ""
    found = re.search(r"/videos/(\d{1,20})(?:/|$)", parts.path or "")
    return ("twitch", found.group(1)) if found else ("", "")


def _note(second, person, text):
    """One counted line. The text is classified and then dropped."""
    try:
        second = int(second)
    except (TypeError, ValueError):
        return None
    if second < 0 or second > _MAX_OFFSET:
        return None
    mark = chatfeed._reaction_mark(text) if text else ""
    return second, chatfeed.person_key(person), mark if isinstance(mark, tuple) else ""


def _call(read, url, payload, headers):
    try:
        got = read(url, json.dumps(payload).encode("utf-8"), headers)
    except ReplayError:
        raise
    except Exception:
        raise ReplayError("network") from None
    if not isinstance(got, tuple) or len(got) != 2:
        raise ReplayError("format")
    status, raw = got
    try:
        status = int(status)
    except (TypeError, ValueError):
        raise ReplayError("network")
    if status == 429:
        raise ReplayError("http_429")
    if status == 404:
        raise ReplayError("missing")
    if status == 403:
        raise ReplayError("http_403")
    if status != 200:
        raise ReplayError(f"http_{status}" if 100 <= status <= 599 else "network")
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_BODY:
        raise ReplayError("format")
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        raise ReplayError("format") from None
    if not isinstance(body, dict):
        raise ReplayError("format")
    return body


def _twitch_headers():
    from .profiles import UA, _TWITCH_WEB
    return {"Client-ID": _TWITCH_WEB, "Content-Type": "application/json",
            "Accept": "application/json", "User-Agent": UA["User-Agent"]}


def parse_twitch(body):
    """(rows, next cursor, more). A row is a second, a person id and a reaction mark.

    The comment text is not in the row. No comments means the replay is missing."""
    if not isinstance(body, dict):
        raise ReplayError("format")
    data = body.get("data") if isinstance(body.get("data"), dict) else None
    if data is None:
        raise ReplayError("format" if body.get("errors") else "missing")
    video = data.get("video")
    if not isinstance(video, dict):
        raise ReplayError("missing")
    comments = video.get("comments")
    if not isinstance(comments, dict):
        raise ReplayError("missing")
    rows = []
    cursor = ""
    for edge in (comments.get("edges") or [])[:500]:
        if not isinstance(edge, dict):
            continue
        node = edge.get("node") if isinstance(edge.get("node"), dict) else {}
        try:
            second = float(node.get("contentOffsetSeconds"))
        except (TypeError, ValueError):
            continue
        commenter = node.get("commenter") if isinstance(node.get("commenter"), dict) else {}
        message = node.get("message") if isinstance(node.get("message"), dict) else {}
        parts = []
        size = 0
        for frag in (message.get("fragments") or [])[:20]:
            if not isinstance(frag, dict) or not isinstance(frag.get("text"), str):
                continue
            parts.append(frag["text"])
            size += len(frag["text"])
            if size >= 120:
                break
        noted = _note(second, commenter.get("id"), " ".join(parts)[:120])
        if noted:
            rows.append(noted)
        if isinstance(edge.get("cursor"), str) and edge["cursor"]:
            cursor = edge["cursor"][:TOKEN_LIMIT]
    page = comments.get("pageInfo") if isinstance(comments.get("pageInfo"), dict) else {}
    return rows, cursor, bool(page.get("hasNextPage")) and bool(cursor)


def _twitch(video, read, start, end):
    rows = []
    cursor = None
    seen = set()
    stalls = 0
    furthest = int(start) - 1
    started = time.monotonic()
    code = ""
    headers = _twitch_headers()
    for _page in range(MAX_PAGES):
        if len(rows) >= MAX_MESSAGES or time.monotonic() - started > BUDGET:
            code = code or ("budget" if rows else "")
            break
        variables = {"videoID": video, "cursor": cursor, "offset": None if cursor or start < 1 else int(start)}
        try:
            body = _call(read, "https://gql.twitch.tv/gql",
                         {"query": _TWITCH_QUERY, "variables": variables}, headers)
            batch, cursor, more = parse_twitch(body)
        except ReplayError as exc:
            if exc.code == "missing" and not rows:
                return [], ""
            return rows, exc.code
        if not cursor or cursor in seen:
            break
        seen.add(cursor)
        advanced = False
        for second, _person, _mark in batch:
            if second > furthest:
                furthest = second
                advanced = True
        rows.extend(batch)
        if not advanced:
            stalls += 1
            if stalls >= 2:
                break
        else:
            stalls = 0
        if not more or (end and furthest >= end):
            break
    if len(rows) > MAX_MESSAGES:
        del rows[MAX_MESSAGES:]
    return rows, code


def _token_ok(token):
    if not isinstance(token, str) or not 16 <= len(token) <= TOKEN_LIMIT:
        return False
    return token.isascii() and all(32 < ord(ch) < 127 for ch in token)


def _find_token(obj, depth=0):
    if depth > 24:
        return ""
    if isinstance(obj, dict):
        data = obj.get("liveChatReplayContinuationData")
        if isinstance(data, dict) and _token_ok(data.get("continuation")):
            return data["continuation"]
        for value in obj.values():
            found = _find_token(value, depth + 1)
            if found:
                return found
    elif isinstance(obj, list):
        for value in obj[:40]:
            found = _find_token(value, depth + 1)
            if found:
                return found
    return ""


def _boot(html):
    """(continuation, client version, page key) from a watch page, or blanks when it is not a replay."""
    text = html or ""
    raw = chatfeed._object_after(text, "ytInitialData")
    token = ""
    if raw:
        try:
            token = _find_token(json.loads(raw))
        except json.JSONDecodeError:
            token = ""
    if not token:
        at = text.find("liveChatReplayContinuationData")
        if at >= 0:
            found = re.search(r'"continuation"\s*:\s*"([^"\\]{16,8000})"', text[at:at + 9000])
            if found and _token_ok(found.group(1)):
                token = found.group(1)
    key = ""
    version = "2.20260101.01.00"
    key_match = re.search(r'"INNERTUBE_API_KEY":"([A-Za-z0-9_-]{20,80})"', text)
    version_match = re.search(r'"INNERTUBE_CLIENT_VERSION":"([0-9.]{4,20})"', text)
    if key_match and _KEY.fullmatch(key_match.group(1)):
        key = key_match.group(1)
    if version_match and _VERSION.fullmatch(version_match.group(1)):
        version = version_match.group(1)
    return token, version, key


def _youtube_headers():
    from .profiles import UA
    return {"User-Agent": UA["User-Agent"], "Accept-Language": "en-US,en;q=0.9", "Cookie": "SOCS=CAI"}


def parse_youtube(payload):
    """(rows, next continuation). Each row is a second, a person id and a reaction mark.

    The message text is classified and dropped. A page without replay actions is not an error
    when the continuation is simply finished."""
    if not isinstance(payload, dict):
        raise ReplayError("format")
    live = (payload.get("continuationContents") or {}).get("liveChatContinuation")
    if not isinstance(live, dict):
        raise ReplayError("format")
    rows = []
    for action in (live.get("actions") or [])[:800]:
        if not isinstance(action, dict):
            continue
        replay = action.get("replayChatItemAction")
        if not isinstance(replay, dict):
            continue
        try:
            second = float(replay.get("videoOffsetTimeMsec") or 0) / 1000.0
        except (TypeError, ValueError):
            continue
        for inner in (replay.get("actions") or [])[:20]:
            if not isinstance(inner, dict):
                continue
            item = (inner.get("addChatItemAction") or {}).get("item")
            if not isinstance(item, dict):
                continue
            for name in chatfeed._SAID:
                renderer = item.get(name)
                if isinstance(renderer, dict):
                    noted = _note(second, chatfeed._author_key(renderer), chatfeed._plain_message(renderer))
                    if noted:
                        rows.append(noted)
                    break
    token = ""
    for block in live.get("continuations") or []:
        if not isinstance(block, dict):
            continue
        data = block.get("liveChatReplayContinuationData")
        if isinstance(data, dict) and _token_ok(data.get("continuation")):
            token = data["continuation"]
            break
    return rows, token


def _open(read, url, headers):
    try:
        got = read(url, None, headers)
    except ReplayError:
        raise
    except Exception:
        raise ReplayError("network") from None
    if not isinstance(got, tuple) or len(got) != 2:
        raise ReplayError("format")
    status, raw = got
    try:
        status = int(status)
    except (TypeError, ValueError):
        raise ReplayError("network")
    if status == 429:
        raise ReplayError("http_429")
    if status == 404:
        raise ReplayError("missing")
    if status == 403:
        raise ReplayError("http_403")
    if status != 200:
        raise ReplayError(f"http_{status}" if 100 <= status <= 599 else "network")
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_PAGE:
        raise ReplayError("format")
    return raw


def _youtube(video, read, start, end):
    headers = _youtube_headers()
    try:
        raw = _open(read, "https://www.youtube.com/watch?v=" + quote(video), headers)
    except ReplayError as exc:
        return [], "" if exc.code == "missing" else exc.code
    token, version, key = _boot(raw.decode("utf-8", "replace"))
    if not token:
        return [], ""
    rows = []
    seen = set()
    empty = 0
    furthest = int(start) - 1
    started = time.monotonic()
    code = ""
    post_headers = {**headers, "Content-Type": "application/json"}
    for _page in range(MAX_PAGES):
        if not token or token in seen or len(rows) >= MAX_MESSAGES or time.monotonic() - started > BUDGET:
            if len(rows) >= MAX_MESSAGES or time.monotonic() - started > BUDGET:
                code = code or "budget"
            break
        seen.add(token)
        endpoint = "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat_replay?prettyPrint=false"
        if key:
            endpoint += "&key=" + quote(key)
        payload = {"context": {"client": {"hl": "en", "gl": "US", "clientName": "WEB", "clientVersion": version}},
                   "continuation": token}
        if not rows and start >= 1:
            payload["currentPlayerState"] = {"playerOffsetMs": str(int(start * 1000))}
        try:
            body = _call(read, endpoint, payload, post_headers)
            batch, token = parse_youtube(body)
        except ReplayError as exc:
            return rows, exc.code
        advanced = False
        for second, _person, _mark in batch:
            if second > furthest:
                furthest = second
                advanced = True
        rows.extend(batch)
        if batch and advanced:
            empty = 0
        else:
            empty += 1
            if empty >= 3:
                break
        if end and furthest >= end:
            break
    if len(rows) > MAX_MESSAGES:
        del rows[MAX_MESSAGES:]
    return rows, code


def _spikes(rows, pct, start, end):
    people = {}
    messages = {}
    named = False
    react = {}
    waves = {}
    origin = int(start) if start else 0
    limit = int(end) if end else 0
    for second, person, mark in rows:
        if second < origin or (limit and second > limit):
            continue
        messages[second] = min(MAX_MESSAGES, messages.get(second, 0) + 1)
        if person:
            named = True
            bucket = people.setdefault(second, set())
            if len(bucket) < reactions.MAX_PEOPLE:
                bucket.add(person)
        kind, wave = reactions.keep_mark(mark) if isinstance(mark, tuple) else ("", "")
        who = person or reactions.ANON
        if kind:
            slot = react.setdefault(second, {}).setdefault(kind, set())
            if len(slot) < reactions.MAX_PEOPLE:
                slot.add(who)
        if wave:
            slot = waves.setdefault(second, {})
            if wave in slot or len(slot) < reactions.MAX_KEYS:
                found = slot.setdefault(wave, set())
                if len(found) < reactions.MAX_PEOPLE:
                    found.add(who)
    counts = {t: len(names) for t, names in people.items()} if named else messages
    found = reactions.spikes(
        counts, react, waves, pct, enabled=config.CHAT_REACTIONS, begin=origin, until=limit or None)
    out = []
    for mark in found:
        why = reactions.safe_why(mark.get("why"))
        if why:
            out.append({"t": mark["t"], "start": mark["start"], "end": mark["end"], "why": why})
    return out


def moments(url, *, pct=0.6, start=0.0, end=0.0, read=None):
    """Spike times for this video's public chat, or nothing.

    Nothing is raised. A caller that is picking moments can ignore an empty list and continue.
    `read` stands in for the network in tests. It is not used when the switch is off."""
    if not config.VOD_CHAT:
        return []
    kind, video = _target(url or "")
    if not kind:
        return []
    try:
        start = max(0.0, float(start or 0))
        end = max(0.0, float(end or 0))
    except (TypeError, ValueError):
        start, end = 0.0, 0.0
    if end and end < start + 60:
        return []
    reader = read or _read
    try:
        if kind == "twitch":
            rows, code = _twitch(video, reader, start, end)
        else:
            rows, code = _youtube(video, reader, start, end)
    except ReplayError as exc:
        _warn(exc.code)
        return []
    except Exception:  # noqa: BLE001 - one bad page must not stop the video
        _warn("format")
        return []
    if code:
        _warn(code)
    if not rows:
        return []
    try:
        return _spikes(rows, pct, start, end)
    except Exception:  # noqa: BLE001
        _warn("format")
        return []


def for_block(marks, shift, length):
    """The same marks, in the time of one piece of the video. Marks outside it are left out."""
    out = []
    try:
        shift = float(shift)
        length = float(length)
    except (TypeError, ValueError):
        return out
    for mark in marks or []:
        if not isinstance(mark, dict):
            continue
        try:
            start = float(mark["start"]) - shift
            end = float(mark["end"]) - shift
            at = float(mark["t"]) - shift
        except (KeyError, TypeError, ValueError):
            continue
        if not all(x == x for x in (start, end, at)) or end < 0 or start > length:
            continue
        why = reactions.safe_why(mark.get("why"))
        if why:
            out.append({"t": at, "start": start, "end": end, "why": why})
    return out
