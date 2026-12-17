"""Newly published videos and past broadcasts for watchlist channels.

Live recordings stay first. This pass only notices uploads and finished broadcasts,
remembers each video id, and hands a new one to the same job that already finds
highlights, renders a vertical clip, writes subtitles and can save a Buffer draft.
It never posts.

The first successful look at a channel only remembers what is already there, so
turning this on does not download a channel's history. Later visits remember every
new video in a short queue, so one that slips out of the latest-page list is not
forgotten. One video is clipped at a time, and live recordings still come first:
the queue waits while every recording slot is busy, or while a live channel could
take a slot that is still free. A free slot and a machine with room for processor,
memory and disk is enough to start, even if another recording is already running.

YouTube's video list is the public RSS feed and needs no key. A channel id in the
link is used as it is. A handle is resolved with the official Data API when
PEAKCUT_YOUTUBE_API_KEY is set. Without that key, the public channel page is read
for the id. That read is the same kind of page the live check already opens. It is
not a documented API, it can change or be refused, and PEAKCUT_YOUTUBE_VOD=0 turns
it off together with the YouTube list.

Twitch's official Helix list is used when PEAKCUT_TWITCH_CLIENT_ID and
PEAKCUT_TWITCH_CLIENT_SECRET are both set. They are optional and free. Without
them, or if Helix does not answer, the same public web query the live check uses
is used instead. That query is not a documented API. PEAKCUT_TWITCH_VOD=0 turns
Twitch uploads and past broadcasts off.

Kick uses the public video list on the same host as the live check. It is not a
documented contract and can change or be refused. PEAKCUT_KICK_VOD=0 turns it off.

PEAKCUT_VOD_WATCH=0 turns the whole pass off. Nothing here is published.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import config, creators, ctx, profiles

_LOCK = threading.Lock()
_PAUSE = threading.Event()
_CACHE = {}          # (platform, url, channel id) -> (when, result)
_TOKEN = {"id": "", "value": "", "until": 0.0}
_HOSTS = {
    "www.youtube.com", "youtube.com", "youtu.be", "www.googleapis.com",
    "gql.twitch.tv", "api.twitch.tv", "id.twitch.tv", "kick.com", "www.kick.com",
}
_ATOM = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
_GQL = ("query($l:String!){user(login:$l){"
        "archives:videos(first:15,types:[ARCHIVE],sort:TIME){edges{node{id title publishedAt lengthSeconds}}}"
        "uploads:videos(first:15,types:[UPLOAD],sort:TIME){edges{node{id title publishedAt lengthSeconds}}}}}")
_YT_ID = "UC[0-9A-Za-z_-]{22}"
_KEEP_IDS = 400


class FetchError(Exception):
    """The list could not be read. `code` is a short name, never the page body."""

    def __init__(self, code):
        self.code = code if re.fullmatch(r"[a-z0-9_]{2,40}", code or "") else "format"
        super().__init__(self.code)


def _host_ok(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        return False
    return (parts.hostname or "").lower() in _HOSTS


class _Guard(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only when the next address is still one of the allowed hosts.

    The check happens before the next connection is opened."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not _host_ok(target):
            raise FetchError("blocked")
        return super().redirect_request(req, fp, code, msg, headers, target)


def _read(url, *, accept="*/*", data=None, headers=None, timeout=12, limit=2_000_000):
    """Fetch one allowed https URL. The address and the body are not put in the error."""
    if not _host_ok(url):
        raise FetchError("blocked")
    req = urllib.request.Request(
        url, data=data, method="POST" if data is not None else "GET",
        headers={**profiles.UA, "Accept": accept, **(headers or {})})
    try:
        with urllib.request.build_opener(_Guard()).open(req, timeout=timeout) as resp:
            if not _host_ok(resp.geturl()):
                raise FetchError("blocked")
            raw = resp.read(limit + 1)
            if len(raw) > limit:
                raise FetchError("format")
            return int(getattr(resp, "status", 200) or 200), raw
    except FetchError:
        raise
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code in (403, 404, 429):
            raise FetchError(f"http_{code}")
        raise FetchError(f"http_{code}" if 100 <= code <= 599 else "network")
    except Exception as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
            raise FetchError("timeout")
        raise FetchError("network")


def _iso(value):
    if not isinstance(value, str) or not value.strip():
        return 0
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _seconds(value):
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, str):
        if re.search(r"[hms]", value):
            total = 0
            for num, unit in re.findall(r"(\d+)([hms])", value):
                total += int(num) * {"h": 3600, "m": 60, "s": 1}[unit]
            return total
        try:
            value = float(value)
        except ValueError:
            return 0
    if not isinstance(value, (int, float)):
        return 0
    seconds = int(value)
    if seconds > 48 * 3600 and seconds / 1000 <= 48 * 3600:
        return int(seconds / 1000)
    return max(0, seconds)


def _clean_title(value):
    return "".join(ch for ch in str(value or "") if ch >= " ")[:160]


def _item(platform, vid, title, url, published, duration, kind, live=False):
    return {"id": vid, "key": f"{platform}:{vid}", "title": _clean_title(title), "url": url,
            "published": published or 0, "duration": duration or 0, "kind": kind, "live": bool(live)}


def parse_youtube_rss(text):
    """Video entries from YouTube's public channel feed. A bad feed is a format error."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise FetchError("format")
    items = []
    for entry in root.findall("a:entry", _ATOM):
        vid = (entry.findtext("yt:videoId", default="", namespaces=_ATOM) or "").strip()
        if not re.fullmatch(r"[\w-]{11}", vid):
            found = re.search(r"yt:video:([\w-]{11})", entry.findtext("a:id", default="", namespaces=_ATOM) or "")
            vid = found.group(1) if found else ""
        if not re.fullmatch(r"[\w-]{11}", vid):
            continue
        items.append(_item(
            "youtube", vid, entry.findtext("a:title", default="", namespaces=_ATOM),
            f"https://www.youtube.com/watch?v={vid}",
            _iso(entry.findtext("a:published", default="", namespaces=_ATOM)), 0, "video"))
    return items[:config.VOD_LOOKBACK]


def youtube_channel_id_from_url(url):
    found = re.search(rf"/channel/({_YT_ID})", urlsplit(url).path or "")
    return found.group(1) if found else ""


def youtube_channel_id_from_html(html):
    if not isinstance(html, str) or not html:
        return ""
    for pattern in (
            r'"channelId":"(UC[\w-]{22})"', r'"externalId":"(UC[\w-]{22})"',
            r'"browseId":"(UC[\w-]{22})"', r'<meta itemprop="identifier" content="(UC[\w-]{22})"'):
        found = re.search(pattern, html)
        if found:
            return found.group(1)
    return ""


def youtube_channel_id_from_api(body):
    items = body.get("items") if isinstance(body, dict) else None
    if not items or not isinstance(items, list) or not isinstance(items[0], dict):
        return ""
    cid = str(items[0].get("id") or "")
    return cid if re.fullmatch(_YT_ID, cid) else ""


def _youtube_ref(url):
    parts = [p for p in (urlsplit(url).path or "").split("/") if p]
    if not parts:
        return "", ""
    if parts[0].startswith("@") and re.fullmatch(r"[\w.-]{2,80}", parts[0][1:]):
        return "handle", parts[0][1:]
    if len(parts) >= 2 and parts[0] in ("user", "c") and re.fullmatch(r"[\w.-]{2,80}", parts[1]):
        return parts[0], parts[1]
    return "", ""


def _json(raw):
    try:
        body = json.loads(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
    except (ValueError, AttributeError):
        raise FetchError("format")
    if not isinstance(body, (dict, list)):
        raise FetchError("format")
    return body


def fetch_youtube(url, channel_id, read):
    """The RSS list, after the channel id is known. The page is only read when no key can resolve a handle."""
    cid = channel_id or youtube_channel_id_from_url(url)
    if not cid:
        kind, ref = _youtube_ref(url)
        key = config.youtube_api_key()
        if key and kind in ("handle", "user"):
            query = {"part": "id", "key": key, "forHandle" if kind == "handle" else "forUsername": ref}
            try:
                status, raw = read("https://www.googleapis.com/youtube/v3/channels?" + urllib.parse.urlencode(query),
                                   accept="application/json")
                if status == 200:
                    cid = youtube_channel_id_from_api(_json(raw))
            except FetchError:
                cid = ""
        if not cid:
            status, raw = read(url, accept="text/html")
            if status != 200:
                raise FetchError(f"http_{status}" if status else "network")
            cid = youtube_channel_id_from_html(raw.decode("utf-8", "replace"))
    if not cid or not re.fullmatch(_YT_ID, cid):
        raise FetchError("missing")
    status, raw = read(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", accept="application/atom+xml")
    if status != 200:
        raise FetchError(f"http_{status}" if status else "network")
    return cid, parse_youtube_rss(raw.decode("utf-8", "replace"))


def _twitch_edges(edges, kind):
    if not isinstance(edges, list):
        raise FetchError("format")
    items = []
    for edge in edges:
        node = (edge or {}).get("node") if isinstance(edge, dict) else None
        if not isinstance(node, dict):
            continue
        vid = str(node.get("id") or "")
        if not re.fullmatch(r"\d{1,20}", vid):
            continue
        length = node.get("lengthSeconds")
        items.append(_item("twitch", vid, node.get("title"), f"https://www.twitch.tv/videos/{vid}",
                           _iso(node.get("publishedAt")), 0 if length is None else _seconds(length), kind,
                           live=length is None))
    return items


def parse_twitch_gql(body):
    if not isinstance(body, dict):
        raise FetchError("format")
    user = (body.get("data") or {}).get("user") if isinstance(body.get("data"), dict) else None
    if user is None:
        if body.get("errors"):
            raise FetchError("format")
        return []
    if not isinstance(user, dict):
        raise FetchError("format")
    items = []
    if "archives" in user or "uploads" in user:
        items.extend(_twitch_edges((user.get("archives") or {}).get("edges") or [], "archive"))
        items.extend(_twitch_edges((user.get("uploads") or {}).get("edges") or [], "upload"))
    elif isinstance(user.get("videos"), dict):
        items.extend(_twitch_edges(user["videos"].get("edges") or [], "archive"))
    else:
        raise FetchError("format")
    return items[:config.VOD_LOOKBACK]


def parse_twitch_helix(body, kind):
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise FetchError("format")
    items = []
    for row in body["data"]:
        if not isinstance(row, dict):
            continue
        row_kind = str(row.get("type") or kind).lower()
        if row_kind not in ("archive", "upload"):
            continue
        vid = str(row.get("id") or "")
        if not re.fullmatch(r"\d{1,20}", vid):
            continue
        items.append(_item("twitch", vid, row.get("title"), f"https://www.twitch.tv/videos/{vid}",
                           _iso(row.get("created_at") or row.get("published_at")),
                           _seconds(row.get("duration")), row_kind))
    return items


def _helix_token(client_id, secret, read):
    now = time.time()
    if _TOKEN["value"] and _TOKEN["id"] == client_id and _TOKEN["until"] > now + 60:
        return _TOKEN["value"]
    status, raw = read(
        "https://id.twitch.tv/oauth2/token", accept="application/json",
        data=urllib.parse.urlencode({
            "client_id": client_id, "client_secret": secret, "grant_type": "client_credentials"}).encode())
    if status != 200:
        raise FetchError(f"http_{status}" if status else "network")
    body = _json(raw)
    token = body.get("access_token") if isinstance(body, dict) else ""
    if not isinstance(token, str) or len(token) < 8:
        raise FetchError("format")
    try:
        expires = int(body.get("expires_in") or 3600)
    except (TypeError, ValueError):
        expires = 3600
    _TOKEN.update(id=client_id, value=token, until=time.time() + max(120, expires))
    return token


def fetch_twitch_helix(login, read):
    client_id, secret = config.twitch_app()
    token = _helix_token(client_id, secret, read)
    headers = {"Client-Id": client_id, "Authorization": "Bearer " + token}
    status, raw = read("https://api.twitch.tv/helix/users?login=" + urllib.parse.quote(login),
                       accept="application/json", headers=headers)
    if status != 200:
        raise FetchError(f"http_{status}" if status else "network")
    body = _json(raw)
    users = body.get("data") if isinstance(body, dict) else None
    if not users:
        return []
    user_id = str(users[0].get("id") or "") if isinstance(users[0], dict) else ""
    if not re.fullmatch(r"\d{1,20}", user_id):
        raise FetchError("format")
    items = []
    for kind in ("archive", "upload"):
        status, raw = read(
            f"https://api.twitch.tv/helix/videos?user_id={user_id}&first={config.VOD_LOOKBACK}&type={kind}",
            accept="application/json", headers=headers)
        if status != 200:
            raise FetchError(f"http_{status}" if status else "network")
        items.extend(parse_twitch_helix(_json(raw), kind))
    items.sort(key=lambda item: item.get("published") or 0, reverse=True)
    return items[:config.VOD_LOOKBACK]


def fetch_twitch_gql(login, read):
    status, raw = read(
        "https://gql.twitch.tv/gql", accept="application/json",
        data=json.dumps({"query": _GQL, "variables": {"l": login}}).encode(),
        headers={"Client-ID": profiles._TWITCH_WEB, "Content-Type": "application/json"})
    if status != 200:
        raise FetchError(f"http_{status}" if status else "network")
    return parse_twitch_gql(_json(raw))


def fetch_twitch(login, read):
    """Helix when credentials exist, otherwise the public web query. A Helix failure falls back."""
    if not re.fullmatch(r"[A-Za-z0-9_]{2,40}", login or ""):
        raise FetchError("missing")
    client_id, secret = config.twitch_app()
    if client_id and secret:
        try:
            return fetch_twitch_helix(login, read), ""
        except FetchError as exc:
            return fetch_twitch_gql(login, read), "helix_" + exc.code
    return fetch_twitch_gql(login, read), ""


def parse_kick(body):
    if isinstance(body, list):
        rows = body
    elif isinstance(body, dict):
        rows = body.get("data")
        if rows is None:
            rows = body.get("videos")
        if rows is None:
            rows = body.get("previous_livestreams")
        if isinstance(rows, dict):
            rows = rows.get("data") if rows.get("data") is not None else rows.get("videos")
    else:
        raise FetchError("format")
    if not isinstance(rows, list):
        raise FetchError("format")
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        source = str(row.get("source") or row.get("type") or "").lower()
        if source in ("clip", "highlight"):
            continue
        vid = str(row.get("uuid") or row.get("video_id") or row.get("id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", vid):
            continue
        kind = "upload" if source in ("upload", "video") else "archive"
        items.append(_item(
            "kick", vid, row.get("session_title") or row.get("title"), f"https://kick.com/video/{vid}",
            _iso(str(row.get("created_at") or row.get("published_at") or "")),
            _seconds(row.get("duration") if row.get("duration") is not None else row.get("length")),
            kind, live=bool(row.get("is_live") or row.get("is_live_now"))))
    return items[:config.VOD_LOOKBACK]


def fetch_kick(slug, read):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{1,39}", slug or ""):
        raise FetchError("missing")
    status, raw = read(f"https://kick.com/api/v2/channels/{slug}/videos", accept="application/json")
    if status != 200:
        raise FetchError(f"http_{status}" if status else "network")
    return parse_kick(_json(raw))


def listing(platform, url, channel_id="", read=None):
    """(channel id, items, error, fallback). Error is empty when the list was read, even if it was empty."""
    read = read or _read
    key = (platform, url.lower(), channel_id or "")
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 90:
        return hit[1]
    fallback = ""
    try:
        if platform == "youtube":
            cid, items = fetch_youtube(url, channel_id, read)
            result = (cid, items, "", "")
        elif platform == "twitch":
            login = (urlsplit(url).path.strip("/").split("/") or [""])[0]
            items, fallback = fetch_twitch(login, read)
            result = ("", items, "", fallback)
        elif platform == "kick":
            slug = (urlsplit(url).path.strip("/").split("/") or [""])[0]
            result = ("", fetch_kick(slug, read), "", "")
        else:
            result = ("", [], "missing", "")
    except FetchError as exc:
        result = (channel_id, [], exc.code, "")
    _CACHE[key] = (time.time(), result)
    if len(_CACHE) > 400:
        _CACHE.clear()
        _CACHE[key] = (time.time(), result)
    return result


def _blank(record=None):
    record = record or {}
    ids = [str(x) for x in record.get("ids") or [] if isinstance(x, str)]
    return {"baseline": bool(record.get("baseline")), "ids": ids[-_KEEP_IDS:],
            "error": str(record.get("error") or ""), "channel_id": str(record.get("channel_id") or ""),
            "fallback": str(record.get("fallback") or "")}


def _remember(record, seen, key):
    if key and key not in seen:
        seen.add(key)
        record["ids"].append(key)
        if len(record["ids"]) > _KEEP_IDS:
            record["ids"] = record["ids"][-_KEEP_IDS:]


def _finished(item):
    if item.get("live"):
        return False
    if item.get("kind") == "video":
        return True
    return bool(item.get("duration"))


def still_this_broadcast(item, channel_live, live_since, live_ids):
    """A video that is still the live broadcast, or was published during it, is left for the recorder."""
    if item.get("id") in live_ids or item.get("live"):
        return True
    if not channel_live or item.get("kind") == "upload":
        return False
    published = item.get("published") or 0
    if not live_since:
        return True
    return bool(published) and published >= float(live_since) - 3600


def archive_matches(item, spans):
    """A past broadcast whose publish time sits on a stream this channel already recorded."""
    if item.get("kind") != "archive":
        return False
    published = item.get("published") or 0
    if not published:
        return False
    for start, end in spans:
        if start - 1800 <= published <= max(end, start) + 1800:
            return True
    return False


def capture_sets(creator, history):
    """Video ids and broadcast windows already handled for this creator."""
    ids, spans = set(), []
    for job in history:
        if job.get("creator") != creator["id"]:
            continue
        if job.get("error") and "live stream" in str(job.get("error") or "").lower() and not job.get("duration"):
            continue
        for raw in (job.get("watch_video"), job.get("watch_vod")):
            if not raw:
                continue
            text = str(raw)
            ids.add(text)
            if ":" in text:
                ids.add(text.split(":", 1)[1])
        if job.get("watch_channel") != creator.get("channel") or not job.get("watch_broadcast"):
            continue
        if job.get("status") == "error" and not job.get("duration"):
            continue
        start = _broadcast_start(job) or job.get("created") or 0
        if start:
            spans.append((float(start), float(start) + float(job.get("duration") or 0)))
    return ids, spans


def _broadcast_start(job):
    try:
        value = float(job.get("watch_broadcast"))
    except (TypeError, ValueError):
        return 0
    return value if value > 1_000_000_000 else 0


def pending_items(record, items, *, captured, spans, max_seconds, channel_live, live_since, live_ids):
    """Remember ids, and return every new finished video after the first look.

    The first successful list is a baseline: those ids are remembered and nothing
    is returned. A video that is still the live broadcast is not remembered, so it
    can be clipped later if the live recording never took it. The caller decides
    which of the new ones to clip, and in which order.
    """
    rec = _blank(record)
    seen = set(rec["ids"])
    notes = []
    eligible = []
    finished = []
    for item in items or []:
        if still_this_broadcast(item, channel_live, live_since, live_ids) or not _finished(item):
            continue
        finished.append(item)
        key = item["key"]
        if key in seen:
            continue
        if key in captured or item["id"] in captured or archive_matches(item, spans):
            _remember(rec, seen, key)
            notes.append(("captured", item))
            continue
        if max_seconds and item.get("duration") and item["duration"] > max_seconds:
            _remember(rec, seen, key)
            notes.append(("too_long", item))
            continue
        eligible.append(item)
    if not rec["baseline"]:
        for item in finished:
            _remember(rec, seen, item["key"])
        rec["baseline"] = True
        notes.append(("baseline", len(finished)))
        return rec, [], notes
    eligible.sort(key=lambda item: (item.get("published") or 0, item["key"]))
    return rec, eligible, notes


def choose(record, items, *, captured, spans, max_seconds, channel_live, live_since, live_ids):
    """The oldest new video, for a caller that only wants one."""
    rec, eligible, notes = pending_items(
        record, items, captured=captured, spans=spans, max_seconds=max_seconds,
        channel_live=channel_live, live_since=live_since, live_ids=live_ids)
    return rec, (eligible[0] if eligible else None), notes


def _book_path():
    return config.user_dir(ctx.uid()) / "vod_seen.json"


_DROP_KEEP = 8
_DROP_WHY = ("old", "full", "too_long", "captured")


def _blank_state():
    return {"channels": {}, "queue": [], "drops": [], "turn": ""}


def _queue_row(row):
    """One remembered video. Anything that is not a normal https link is ignored."""
    try:
        published = int(row.get("published") or 0)
        duration = int(row.get("duration") or 0)
        noticed = int(row.get("noticed") or 0)
    except (TypeError, ValueError):
        return None
    key = str(row.get("key") or "")
    url = str(row.get("url") or "")
    if not key or not url.startswith("https://"):
        return None
    return {
        "key": key[:80], "url": url[:300], "title": _clean_title(row.get("title")),
        "published": max(0, published), "duration": max(0, duration),
        "kind": "archive" if row.get("kind") == "archive" else "video",
        "channel": str(row.get("channel") or "")[:300],
        "creator": str(row.get("creator") or "")[:60], "noticed": max(0, noticed),
    }


def _drop_row(row):
    why = str(row.get("why") or "")
    if why not in _DROP_WHY:
        return None
    try:
        at = int(row.get("at") or 0)
    except (TypeError, ValueError):
        at = 0
    return {
        "key": str(row.get("key") or "")[:80], "title": _clean_title(row.get("title")),
        "why": why, "at": max(0, at), "channel": str(row.get("channel") or "")[:300],
        "creator": str(row.get("creator") or "")[:60],
    }


def _load_state():
    try:
        data = json.loads(_book_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _blank_state()
    if not isinstance(data, dict):
        return _blank_state()
    channels = data.get("channels") if isinstance(data.get("channels"), dict) else {}
    queue, drops = [], []
    for row in data.get("queue") or []:
        if isinstance(row, dict):
            clean = _queue_row(row)
            if clean:
                queue.append(clean)
    for row in data.get("drops") or []:
        if isinstance(row, dict):
            clean = _drop_row(row)
            if clean:
                drops.append(clean)
    return {"channels": channels, "queue": queue[:config.VOD_QUEUE_MAX],
            "drops": drops[-_DROP_KEEP:], "turn": str(data.get("turn") or "")[:300]}


def _save_state(state):
    path = _book_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    body = {"channels": state.get("channels") or {},
            "queue": (state.get("queue") or [])[:config.VOD_QUEUE_MAX],
            "drops": (state.get("drops") or [])[-_DROP_KEEP:],
            "turn": state.get("turn") or ""}
    tmp.write_text(json.dumps(body, indent=1), encoding="utf-8")
    tmp.replace(path)


def _load_book():
    return _load_state()["channels"]


def _save_book(channels):
    state = _load_state()
    state["channels"] = channels
    _save_state(state)


def _book_key(channel):
    """The same channel link the next look will use, so a restart writes the id where it is read."""
    from . import watchlist
    try:
        return watchlist.channel_url(str(channel or ""))[1]
    except ValueError:
        return str(channel or "")


def reconcile():
    """A job that exists is already handled, even if the id was not written before a restart."""
    from . import jobs
    with _LOCK:
        channels = _load_book()
        changed = False
        for job in jobs.all_jobs():
            if job.get("user") != ctx.uid() or not job.get("watch_vod"):
                continue
            if job.get("error") and "live stream" in str(job.get("error") or "").lower() and not job.get("duration"):
                continue
            key = _book_key(job.get("watch_channel") or "")
            if not key:
                continue
            rec = _blank(channels.get(key) if isinstance(channels.get(key), dict) else {})
            seen = set(rec["ids"])
            before = len(seen)
            _remember(rec, seen, str(job["watch_vod"]))
            rec["baseline"] = True
            if len(seen) != before or not (isinstance(channels.get(key), dict) and channels[key].get("baseline")):
                channels[key] = rec
                changed = True
        if changed:
            _save_book(channels)


def _slot_limit():
    """How many recordings may run. A tight disk keeps the second one from starting."""
    from . import load, watchlist
    try:
        limit = int(watchlist.recording_limit())
    except (TypeError, ValueError):
        limit = config.MAX_LIVE_TOTAL
    if limit < 0:
        limit = 0
    if load.disk_tight() and limit > 1:
        limit = 1
    return limit


def _recording():
    """True when every recording slot is already taken.

    One recording on a two-slot server does not, by itself, stop a published video.
    That video still waits while the processor, the memory or the disk is short.
    """
    from . import live
    limit = _slot_limit()
    if limit <= 0:
        return False
    return live.recording_count() >= limit


def _live_demand():
    """True when a free slot would be given to a live channel that is not already recording.

    A channel that is live but cannot start, because every slot is full, does not
    block a published video. Live already has the machine. The video steps aside
    as soon as a candidate can use a slot that opens up.
    """
    from . import jobs, live, watchlist
    limit = _slot_limit()
    if limit <= 0 or live.recording_count() >= limit:
        return False
    now = time.time()
    history = {}
    for job in jobs.list_jobs():
        history.setdefault(job.get("creator"), []).append(job)
    for creator in creators.all_creators():
        if not creator.get("auto_watch") or not creator.get("watchlist") or not creator.get("channel"):
            continue
        if live.active_for(creator["id"]):
            continue
        if watchlist._can_record(creator, history.get(creator["id"], ()), now):
            return True
    return False


def _resources_blocked():
    from . import load, storage
    if load.busy() or load.render_disk_full() or load.disk_tight():
        return "cpu" if load.busy() and not (load.render_disk_full() or load.disk_tight()) else "disk"
    budget = config.STORAGE_BUDGET_GB * 1e9
    if budget and storage.used_bytes() > budget:
        return "budget"
    return ""


def blocked_reason():
    """Why a published video should wait. Empty means a free slot and a free machine."""
    if not config.VOD_WATCH:
        return "off"
    if _recording():
        return "recording"
    if _live_demand():
        return "live"
    # The pause only matters while a live channel still wants a slot.
    # Once it does not, a published video may use the machine again.
    if _PAUSE.is_set():
        _PAUSE.clear()
    return _resources_blocked()


def may_run():
    """False while a live stream, the disk reserve, the folder budget or the processor needs the machine."""
    return blocked_reason() == ""


def length_blocked(duration):
    """True when an automatic download must not start because the length is missing or over the cap.

    No cap (the setting is 0) leaves the decision to the disk check."""
    cap = config.MAX_VIDEO_HOURS
    if cap >= 10 ** 6:
        return False
    try:
        seconds = float(duration or 0)
    except (TypeError, ValueError):
        return True
    return seconds != seconds or seconds <= 0 or seconds > cap * 3600


def room_for(nbytes):
    """Whether a file of this size may be downloaded: ok, wait, or never.

    `never` means it is larger than the folder budget, so waiting will not help.
    `wait` means it would cross the budget or the free-space reserve on the disk as it is now."""
    try:
        nbytes = int(nbytes or 0)
    except (TypeError, ValueError):
        return "ok"
    if nbytes <= 0:
        return "ok"
    budget = config.STORAGE_BUDGET_GB * 1e9
    if budget and nbytes > budget:
        return "never"
    from . import storage
    if budget and storage.used_bytes() + nbytes > budget:
        return "wait"
    from . import load
    free = min(load._state.get("disk_free", 99.0), load._state.get("render_free", 99.0)) * 1e9
    if free - nbytes < load.MIN_FREE_DISK_GB * 1e9:
        return "wait"
    return "ok"


def download_blocked():
    """True while a published-video download should stop and let the machine recover.

    A busy processor by itself does not stop a download that has already started. Every
    recording slot being full, a live channel that can take a free slot, the disk reserve
    and the folder budget do. One recording, with a slot still free, does not."""
    if _recording() or _live_demand():
        return True
    return _resources_blocked() in ("disk", "budget")


def live_may_preempt():
    """The processor is busy with a published video, and a live recording should start anyway.

    The published video stops at its next checkpoint. A video the owner pasted in is not interrupted.
    """
    from . import jobs
    running = [job for job in jobs.all_jobs() if job.get("status") == "running" and job.get("kind") != "live"]
    vods = [job for job in running if job.get("watch_vod")]
    others = [job for job in running if not job.get("watch_vod")]
    if not vods or others:
        return False
    _PAUSE.set()
    return True


def _vod_pending():
    from . import jobs
    return any(job.get("watch_vod") and job.get("status") in ("queued", "running") for job in jobs.all_jobs())


def _platform_on(platform):
    return {"youtube": config.YOUTUBE_VOD, "twitch": config.TWITCH_VOD, "kick": config.KICK_VOD}.get(platform, False)


def _key_platform(key):
    """The source named by a remembered id, such as youtube:abc. Anything else is off."""
    platform = str(key or "").split(":", 1)[0]
    if platform in ("youtube", "twitch", "kick"):
        return platform
    return ""


def _row_allowed(row):
    """A waiting video whose source was switched off stays in the queue and is not started."""
    return _platform_on(_key_platform((row or {}).get("key")))


def _enqueue(creator, item):
    from . import jobs, media
    if not media.site_allowed(item["url"]):
        return None
    if jobs.waiting_total() >= config.MAX_QUEUED_VIDEOS:
        return None
    job = jobs.create(
        {"type": "url", "url": item["url"], "name": item.get("title") or "Published video"},
        {}, creator=creator["id"],
        extra={"watch_vod": item["key"], "watch_channel": creator["channel"], "title": item.get("title") or ""})
    creators.log(creator["id"], f"New video queued: {item.get('title') or item['key']}")
    return job


def _apply(url, record):
    with _LOCK:
        state = _load_state()
        state["channels"][url] = record
        _save_state(state)


def _drop_phrase(why):
    if why == "old":
        return f"it is older than the {config.VOD_MAX_AGE_HOURS:g} hour limit"
    if why == "full":
        return "the list of videos waiting to be clipped is full"
    if why == "too_long":
        return f"it is longer than the {config.MAX_VIDEO_HOURS:g} hour limit"
    if why == "captured":
        return "it was already recorded live"
    return "it was left alone"


def _remember_drop(state, item, why, now):
    state.setdefault("drops", []).append({
        "key": item.get("key") or "", "title": _clean_title(item.get("title")),
        "why": why, "at": int(now), "channel": item.get("channel") or "",
        "creator": item.get("creator") or "",
    })
    state["drops"] = state["drops"][-_DROP_KEEP:]


def _stale(row, now):
    """True when a video, or the time it has been waiting, is past the age limit."""
    cap = config.VOD_MAX_AGE_HOURS
    if not cap:
        return False
    limit = float(cap) * 3600
    published = float(row.get("published") or 0)
    noticed = float(row.get("noticed") or 0)
    if published and now - published > limit:
        return True
    return bool(noticed) and now - noticed > limit


def _evict(queue):
    """Drop the oldest video from the channel that is holding the most.

    A channel that publishes several times does not push out the only video
    another channel is waiting on."""
    counts = {}
    for row in queue:
        counts[row["channel"]] = counts.get(row["channel"], 0) + 1
    fullest = max(counts.values())
    pool = [row for row in queue if counts[row["channel"]] == fullest]
    victim = min(pool, key=lambda row: (row.get("noticed") or 0, row.get("key") or ""))
    queue.remove(victim)
    return victim


def _admit(state, creator, channel, items, now):
    """Remember videos the list just showed. Returns lines for the creator log."""
    logs = []
    known = {row["key"] for row in state["queue"]}
    cid = creator["id"]
    for item in items:
        if item["key"] in known:
            continue
        stamped = {**item, "channel": channel, "creator": cid, "noticed": int(now)}
        if _stale(stamped, now):
            _remember_drop(state, stamped, "old", now)
            logs.append((cid, f"Left a video alone: {_drop_phrase('old')}."))
            continue
        row = _queue_row(stamped)
        if not row:
            continue
        state["queue"].append(row)
        known.add(item["key"])
        title = item.get("title") or item["key"]
        logs.append((cid, f"Noticed a new video: {title}. It waits until the machine has room."))
    while len(state["queue"]) > config.VOD_QUEUE_MAX:
        victim = _evict(state["queue"])
        _remember_drop(state, victim, "full", now)
        title = victim.get("title") or victim.get("key") or "A video"
        logs.append((victim.get("creator") or cid,
                     f"Left a video alone: {title}. The list of videos waiting to be clipped is full."))
    return logs


def _sweep(state, now):
    """Drop videos that have been waiting longer than the age limit.

    A source that is switched off does not keep its videos forever: they age out
    here like any other, and they are not removed early just because the source is off.
    """
    logs, kept = [], []
    for row in state["queue"]:
        if _stale(row, now):
            _remember_drop(state, row, "old", now)
            title = row.get("title") or row.get("key") or "A video"
            logs.append((row.get("creator") or "",
                         f"Left a video alone: {title}. It waited longer than the {config.VOD_MAX_AGE_HOURS:g} hour limit."))
        else:
            kept.append(row)
    state["queue"] = kept
    return logs


def _drop_started(state):
    """A video that already has a job does not stay in the queue."""
    from . import jobs
    keys = set()
    for job in jobs.all_jobs():
        if job.get("user") != ctx.uid() or not job.get("watch_vod"):
            continue
        keys.add(str(job["watch_vod"]))
    if keys:
        state["queue"] = [row for row in state["queue"] if row["key"] not in keys]


def _pick(state):
    """The next video, taking turns between channels and oldest first inside one channel."""
    by = {}
    for row in state["queue"]:
        by.setdefault(row["channel"], []).append(row)
    if not by:
        return None
    for rows in by.values():
        rows.sort(key=lambda row: ((row.get("published") or row.get("noticed") or 0), row.get("key") or ""))
    channels = sorted(by, key=lambda ch: ((by[ch][0].get("noticed") or 0), ch))
    turn = state.get("turn") or ""
    if turn in channels and len(channels) > 1:
        index = channels.index(turn)
        channels = channels[index + 1:] + channels[:index + 1]
    for channel in channels:
        for row in by[channel]:
            if not _row_allowed(row):
                continue
            creator = creators.get(row.get("creator") or "")
            if creator and creator.get("auto_watch") and creator.get("channel"):
                return row
    return None


_WAIT_LINE = {
    "recording": "Every recording slot is in use, so clipping waits. Live comes first.",
    "live": "A live channel still needs a free slot, so clipping waits.",
    "cpu": "The processor or memory is busy, so clipping waits.",
    "disk": "Disk space is tight, so clipping waits.",
    "budget": "The folder is over its budget, so clipping waits.",
    "pending": "One published video is already being clipped.",
}


def _status_line(pending, reason, latest):
    parts = []
    if pending:
        noun = "video" if pending == 1 else "videos"
        parts.append(f"{pending} new {noun} waiting.")
        extra = _WAIT_LINE.get(reason) or ""
        if extra:
            parts.append(extra)
    if latest:
        title = latest.get("title") or "A video"
        parts.append(f"Left out: {title} ({_drop_phrase(latest.get('why'))}).")
    return " ".join(parts)


def overview():
    """A short line for the watchlist. This only reads the local book."""
    if not config.VOD_WATCH:
        return {"pending": 0, "reason": "off", "line": ""}
    with _LOCK:
        state = _load_state()
    pending = len(state["queue"])
    reason = blocked_reason()
    if not reason and _vod_pending():
        reason = "pending"
    latest = None
    now = time.time()
    for row in reversed(state["drops"]):
        if now - float(row.get("at") or 0) < 24 * 3600:
            latest = row
            break
    return {"pending": pending, "reason": reason, "line": _status_line(pending, reason, latest)}


def _say(lines):
    for cid, message in lines:
        if cid and message:
            creators.log(cid, message)


def scan(todo):
    """Remember new uploads and past broadcasts, and start one when the machine can take it.

    Live polling has already run. This does not take a recording slot. The network
    read happens outside the book lock, so one slow channel does not freeze the rest.
    Every new video is remembered even when nothing can start this round, so it does
    not have to still be in the short platform list later.
    """
    if not config.VOD_WATCH or not todo:
        return {"queued": 0, "reason": "off" if not config.VOD_WATCH else "", "pending": 0}
    reconcile()
    from . import jobs, watchlist
    now = time.time()
    for creator in todo:
        current = creators.get(creator["id"])
        if not current or not current.get("auto_watch") or not current.get("channel"):
            continue
        try:
            platform, url = watchlist.channel_url(current["channel"])
        except ValueError:
            continue
        if not _platform_on(platform):
            continue
        with _LOCK:
            raw = _load_state()["channels"].get(url)
            saved = _blank(raw if isinstance(raw, dict) else {})
        if config.WATCH_PROBE_GAP:
            profiles._pace_probe()
        cid, items, err, fallback = listing(platform, url, saved.get("channel_id") or "")
        record = _blank(saved)
        if cid:
            record["channel_id"] = cid
        if fallback and fallback != saved.get("fallback"):
            record["fallback"] = fallback
            creators.log(current["id"], "Twitch's official video list did not answer. The public site query was used instead.")
        if err:
            if err != saved.get("error"):
                record["error"] = err
                creators.log(current["id"], f"Could not list new videos ({err}). PeakCut will try again.")
                _apply(url, record)
            continue
        record["error"] = ""
        status = current.get("watch_status") or {}
        live_ids = set()
        embed = str(status.get("embed") or "")
        if status.get("state") == "live" and embed:
            live_ids.add(embed)
        captured, spans = capture_sets(current, jobs.list_jobs())
        was_baseline = saved["baseline"]
        limit = config.MAX_VIDEO_HOURS * 3600 if config.MAX_VIDEO_HOURS < 10 ** 6 else 0
        record, fresh, notes = pending_items(
            record, items, captured=captured, spans=spans, max_seconds=limit,
            channel_live=status.get("state") == "live", live_since=status.get("live_since") or 0,
            live_ids=live_ids)
        logs = []
        if not was_baseline and record["baseline"]:
            logs.append((current["id"], "Noted the videos already on this channel. "
                         "New uploads and past broadcasts will be clipped from now on."))
        seen = set(record["ids"])
        kept = []
        for item in fresh:
            _remember(record, seen, item["key"])
            kept.append(item)
        if was_baseline:
            for kind, noted in notes:
                if kind == "too_long":
                    logs.append((current["id"], f"Left a video alone: it is longer than the {config.MAX_VIDEO_HOURS:g} hour limit."))
                elif kind == "captured":
                    logs.append((current["id"], "A past broadcast was already recorded, so it was not downloaded again."))
        with _LOCK:
            state = _load_state()
            state["channels"][url] = record
            if was_baseline:
                for kind, noted in notes:
                    if kind in ("too_long", "captured") and isinstance(noted, dict):
                        _remember_drop(state, {**noted, "channel": url, "creator": current["id"]}, kind, now)
            logs.extend(_admit(state, current, url, kept, now))
            _save_state(state)
        _say(logs)
    queued = None
    held = False
    can_start = may_run() and not _vod_pending()
    with _LOCK:
        state = _load_state()
        logs = _sweep(state, now)
        _drop_started(state)
        chosen = _pick(state) if can_start else None
        # The list pass already skipped a switched-off source. Check again here, because a
        # video can have been waiting since before the switch. It stays in the queue.
        if chosen and not _row_allowed(chosen):
            chosen = None
        if chosen:
            creator = creators.get(chosen.get("creator") or "")
            # Leave the row in place until the job exists. A creator removed in between,
            # or a job that cannot be created, must not drop the video.
            if not creator:
                chosen = None
            else:
                try:
                    queued = _enqueue(creator, chosen)
                except Exception as exc:  # noqa: BLE001 - one bad video must not stop the next round
                    creators.log(creator["id"], f"Could not queue a new video: {str(exc)[:160]}")
                    queued = None
                if queued:
                    state["queue"] = [row for row in state["queue"] if row["key"] != chosen["key"]]
                    state["turn"] = chosen.get("channel") or ""
                else:
                    held = True
        _save_state(state)
    _say(logs)
    with _LOCK:
        pending = len(_load_state()["queue"])
    if queued:
        reason = "queued"
    elif _vod_pending():
        reason = "pending"
    elif held:
        reason = "wait"
    else:
        reason = blocked_reason() or ("waiting" if pending else "idle")
    return {"queued": 1 if queued else 0, "reason": reason, "pending": pending,
            "job": queued["id"] if queued else ""}
