"""Newly published videos and past broadcasts.

Every list here is a fixture. Nothing opens a socket, downloads a video, or calls
Buffer, Discord, Twitch, YouTube or Kick. Loudness is a synthetic array.
"""
import os
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import urlsplit

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-vod-")
os.environ.update(DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765",
                  PEAKCUT_UPDATE_CHECK="0", PEAKCUT_FETCH_MODEL="0", PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="",
                  BUFFER_API_KEY="", BUFFER_TIKTOK_CHANNEL_ID="",
                  DISCORD_CLIPS_WEBHOOK_URL="", DISCORD_LIVE_WEBHOOK_URL="", DISCORD_STATUS_WEBHOOK_URL="",
                  PEAKCUT_YOUTUBE_API_KEY="", PEAKCUT_TWITCH_CLIENT_ID="", PEAKCUT_TWITCH_CLIENT_SECRET="",
                  PEAKCUT_VOD_WATCH="1", PEAKCUT_YOUTUBE_VOD="1", PEAKCUT_TWITCH_VOD="1", PEAKCUT_KICK_VOD="1")
sys.path.insert(0, ".")

import numpy as np
from studio import accounts, brain, buffer, config, creators, ctx, jobs, live, load, posting, storage, vod, watchlist

fails = []
config.WATCH_PROBE_GAP = 0
UID = "u_local"
OLD = "aaaaaaaaaaa"
NEW = "bbbbbbbbbbb"
LIVE = "ccccccccccc"
CHANNEL = "UC1111111111111111111111"


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or not detail else "   " + detail), flush=True)
    if not ok:
        fails.append(name)


def rss(*ids):
    # Recent on purpose: a video older than the age limit is left alone, and these fixtures are new.
    entries = []
    for n, vid in enumerate(ids, 1):
        entries.append(
            f"<entry><yt:videoId>{vid}</yt:videoId><title>Fixture {vid}</title>"
            f"<published>2026-12-16T{n:02d}:00:00+00:00</published></entry>")
    return ("<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom' "
            "xmlns:yt='http://www.youtube.com/xml/schemas/2015'>" + "".join(entries) + "</feed>")


def html_page():
    return f'<html><script>"channelId":"{CHANNEL}"</script></html>'


def quiet():
    """The machine is idle, so the gate is the thing under test rather than this computer."""
    return patch.multiple(load, busy=lambda: False, render_disk_full=lambda: False, disk_tight=lambda: False,
                          memory_low=lambda: False)


class Feed:
    """A stand-in for the platform. It records the path only, never a query string."""

    def __init__(self):
        self.paths = []
        self.ids = [OLD]
        self.page = html_page()
        self.fail = ""

    def __call__(self, url, **_kwargs):
        parts = urlsplit(url)
        self.paths.append(parts.netloc + parts.path)
        if self.fail:
            raise vod.FetchError(self.fail)
        if "feeds/videos.xml" in parts.path:
            return 200, rss(*self.ids).encode()
        if parts.netloc == "www.googleapis.com":
            return 200, ('{"items":[{"id":"%s"}]}' % CHANNEL).encode()
        return 200, self.page.encode()


def test_parsers():
    items = vod.parse_youtube_rss(rss(OLD, NEW))
    check("a YouTube feed yields the video id, title and watch link",
          [i["id"] for i in items] == [OLD, NEW] and items[0]["url"] == f"https://www.youtube.com/watch?v={OLD}"
          and items[0]["kind"] == "video" and items[0]["key"] == "youtube:" + OLD)
    check("a broken feed is refused", _raises(lambda: vod.parse_youtube_rss("<feed>"), "format"))
    check("a channel id is read from the page", vod.youtube_channel_id_from_html(html_page()) == CHANNEL)
    check("a channel id is read from the Data API", vod.youtube_channel_id_from_api({"items": [{"id": CHANNEL}]}) == CHANNEL)
    check("a channel link that already has the id needs no page",
          vod.youtube_channel_id_from_url(f"https://www.youtube.com/channel/{CHANNEL}") == CHANNEL)

    gql = {"data": {"user": {
        "archives": {"edges": [{"node": {"id": "101", "title": "Past", "publishedAt": "2026-12-08T00:00:00Z", "lengthSeconds": 3600}}]},
        "uploads": {"edges": [{"node": {"id": "202", "title": "Upload", "publishedAt": "2026-12-09T00:00:00Z", "lengthSeconds": 90}}]}}}}
    parsed = vod.parse_twitch_gql(gql)
    check("Twitch archives and uploads stay distinct",
          [(i["id"], i["kind"], i["duration"]) for i in parsed] == [("101", "archive", 3600), ("202", "upload", 90)])
    check("a Twitch error payload is refused", _raises(lambda: vod.parse_twitch_gql({"errors": [{"message": "no"}]}), "format"))
    helix = vod.parse_twitch_helix({"data": [
        {"id": "303", "type": "archive", "title": "VOD", "created_at": "2026-12-08T01:00:00Z", "duration": "1h2m3s"},
        {"id": "304", "type": "highlight", "title": "Clip", "created_at": "2026-12-08T02:00:00Z", "duration": "30s"},
    ]}, "archive")
    check("a Twitch highlight is not treated as a video to clip",
          len(helix) == 1 and helix[0]["id"] == "303" and helix[0]["duration"] == 3723)

    kick = vod.parse_kick({"data": [
        {"uuid": "vod-1", "session_title": "Stream", "created_at": "2026-12-08T03:00:00Z", "duration": 1200, "is_live": False},
        {"id": "live-1", "title": "Now", "created_at": "2026-12-08T04:00:00Z", "duration": 10, "is_live": True, "source": "livestream"},
        {"id": "clip-1", "title": "Clip", "source": "clip", "duration": 20},
        {"id": "up-1", "title": "File", "created_at": "2026-12-08T05:00:00Z", "duration": 4000, "source": "upload"},
    ]})
    by_id = {i["id"]: i for i in kick}
    check("Kick keeps a finished broadcast and an upload, and skips a clip",
          set(by_id) == {"vod-1", "live-1", "up-1"} and by_id["vod-1"]["kind"] == "archive"
          and by_id["up-1"]["kind"] == "upload" and by_id["live-1"]["live"] and by_id["vod-1"]["url"] == "https://kick.com/video/vod-1")
    check("a Kick duration in milliseconds is brought back to seconds", vod._seconds(3_600_000) == 3600)
    check("a Kick body in an unknown shape is refused", _raises(lambda: vod.parse_kick({"nope": 1}), "format"))


def _raises(fn, code):
    try:
        fn()
    except vod.FetchError as exc:
        return exc.code == code
    return False


def test_choose_once():
    old = vod._item("youtube", OLD, "Old", f"https://www.youtube.com/watch?v={OLD}", 1_700_000_000, 0, "video")
    new = vod._item("youtube", NEW, "New", f"https://www.youtube.com/watch?v={NEW}", 1_700_200_000, 0, "video")
    live = vod._item("youtube", LIVE, "Live", f"https://www.youtube.com/watch?v={LIVE}", 1_700_100_000, 0, "video")
    record, chosen, _notes = vod.choose({}, [old, live], captured=set(), spans=[], max_seconds=0,
                                        channel_live=True, live_since=1_700_100_000, live_ids={LIVE})
    check("the first look remembers finished videos and queues nothing",
          chosen is None and record["baseline"] and record["ids"] == ["youtube:" + OLD] and "youtube:" + LIVE not in record["ids"])
    record, chosen, notes = vod.choose(record, [old, new], captured=set(), spans=[], max_seconds=0,
                                       channel_live=False, live_since=0, live_ids=set())
    check("a video that appears later is queued once",
          chosen["id"] == NEW and "captured" not in [n[0] for n in notes])
    record["ids"].append(chosen["key"])
    again, chosen, _notes = vod.choose(record, [old, new], captured=set(), spans=[], max_seconds=0,
                                       channel_live=False, live_since=0, live_ids=set())
    check("the same id is not queued again", chosen is None and "youtube:" + NEW in again["ids"])
    offline, chosen, _notes = vod.choose(again, [old, new, live], captured=set(), spans=[], max_seconds=0,
                                         channel_live=False, live_since=0, live_ids=set())
    check("a broadcast that was live on the first look can still be clipped once it has ended",
          chosen["id"] == LIVE and "youtube:" + LIVE not in again["ids"] and offline["baseline"])

    archive = vod._item("twitch", "101", "Past", "https://www.twitch.tv/videos/101", 1_700_000_000, 3600, "archive")
    upload = vod._item("twitch", "202", "File", "https://www.twitch.tv/videos/202", 1_700_000_500, 90, "upload")
    base, _chosen, _notes = vod.choose({}, [archive], captured=set(), spans=[], max_seconds=0,
                                      channel_live=False, live_since=0, live_ids=set())
    # Baseline swallowed the archive. A new archive at the recorded start is captured, an upload is not.
    fresh_archive = vod._item("twitch", "102", "Same stream", "https://www.twitch.tv/videos/102", 1_700_000_030, 4000, "archive")
    record, chosen, notes = vod.choose(
        {"baseline": True, "ids": []}, [fresh_archive, upload], captured=set(),
        spans=[(1_700_000_000, 1_700_003_600)], max_seconds=2 * 3600, channel_live=False, live_since=0, live_ids=set())
    check("a past broadcast we already recorded is remembered and not downloaded again",
          chosen["id"] == "202" and "twitch:102" in record["ids"] and any(n[0] == "captured" for n in notes))
    record, chosen, notes = vod.choose(
        {"baseline": True, "ids": ["twitch:202"]}, [upload], captured=set(), spans=[], max_seconds=2 * 3600,
        channel_live=False, live_since=0, live_ids=set())
    long_one = vod._item("twitch", "303", "Long", "https://www.twitch.tv/videos/303", 1_700_000_900, 5 * 3600, "archive")
    record, chosen, notes = vod.choose(record, [long_one], captured=set(), spans=[], max_seconds=2 * 3600,
                                       channel_live=False, live_since=0, live_ids=set())
    check("a video over the hour limit is remembered and not queued",
          chosen is None and "twitch:303" in record["ids"] and any(n[0] == "too_long" for n in notes))
    check("an unfinished Twitch video is not remembered as done",
          vod._finished(vod._item("twitch", "9", "Now", "https://www.twitch.tv/videos/9", 1, 0, "archive", live=True)) is False)
    # silence unused
    check("a baseline record keeps its flag", base["baseline"] is True)


def test_gate():
    with quiet(), patch.object(vod, "_recording", return_value=False), patch.object(vod, "_live_demand", return_value=False), \
            patch.object(storage, "used_bytes", return_value=0):
        vod._PAUSE.clear()
        check("an idle machine may clip a published video", vod.may_run() is True)
    with quiet(), patch.object(vod, "_recording", return_value=True), patch.object(vod, "_live_demand", return_value=False):
        check("a live recording keeps the machine", vod.blocked_reason() == "recording" and vod.may_run() is False)
    with quiet(), patch.object(vod, "_recording", return_value=False), patch.object(vod, "_live_demand", return_value=True):
        check("a live channel that still needs a slot comes first", vod.blocked_reason() == "live")
    with patch.object(vod, "_recording", return_value=False), patch.object(vod, "_live_demand", return_value=False), \
            patch.object(load, "busy", return_value=True), patch.object(load, "render_disk_full", return_value=False), \
            patch.object(load, "disk_tight", return_value=False):
        check("a busy processor waits", vod.blocked_reason() == "cpu")
    with patch.object(vod, "_recording", return_value=False), patch.object(vod, "_live_demand", return_value=False), \
            patch.object(load, "busy", return_value=False), patch.object(load, "render_disk_full", return_value=False), \
            patch.object(load, "disk_tight", return_value=True):
        check("a tight disk waits", vod.blocked_reason() == "disk")
    with quiet(), patch.object(vod, "_recording", return_value=False), patch.object(vod, "_live_demand", return_value=False), \
            patch.object(storage, "used_bytes", return_value=50 * 10 ** 9), patch.object(config, "STORAGE_BUDGET_GB", 40):
        check("a folder over its budget waits", vod.blocked_reason() == "budget")
    with patch.object(config, "VOD_WATCH", False):
        check("the pass can be turned off", vod.blocked_reason() == "off")


def test_queue_lets_live_and_ordinary_work_pass():
    q = jobs._FairQueue()
    jobs._jobs["vod-job"] = {"id": "vod-job", "user": "u", "watch_vod": "twitch:1", "status": "queued", "stage": "Waiting"}
    jobs._jobs["plain-job"] = {"id": "plain-job", "user": "u", "status": "queued", "stage": "Waiting"}
    q.put(("job", "vod-job", None), user="u")
    q.put(("job", "plain-job", None), user="u")
    got = []

    def take():
        got.append(q.get()[1])

    with quiet(), patch.object(vod, "may_run", return_value=False):
        worker = threading.Thread(target=take)
        worker.start()
        worker.join(3)
    check("an ordinary video starts while a published video waits for a live stream", got == ["plain-job"])
    q.done()
    with quiet(), patch.object(vod, "may_run", return_value=True):
        worker = threading.Thread(target=take)
        worker.start()
        worker.join(3)
    check("the published video starts once the machine is free", got == ["plain-job", "vod-job"])
    q.done()
    jobs._jobs.pop("vod-job", None)
    jobs._jobs.pop("plain-job", None)


def test_blocked_reads():
    check("an address outside the allowed hosts is refused before any connection",
          _raises(lambda: vod._read("https://example.com/nope"), "blocked"))
    check("a non-https address is refused", _raises(lambda: vod._read("http://www.youtube.com/feed"), "blocked"))
    check("a user and password in the address are refused",
          _raises(lambda: vod._read("https://user:secret@www.youtube.com/feed"), "blocked"))


def test_sources_and_fallback():
    vod._CACHE.clear()
    vod._TOKEN.update(id="", value="", until=0)
    feed = Feed()
    cid, items = vod.fetch_youtube("https://www.youtube.com/@VodTester", "", feed)
    check("a handle without a key is read from the page, then the official feed",
          cid == CHANNEL and [i["id"] for i in items] == [OLD]
          and feed.paths == ["www.youtube.com/@VodTester", f"www.youtube.com/feeds/videos.xml"])
    vod._CACHE.clear()
    feed.paths.clear()
    os.environ["PEAKCUT_YOUTUBE_API_KEY"] = "fixture-key-not-real"
    try:
        cid, _items = vod.fetch_youtube("https://www.youtube.com/@VodTester", "", feed)
        joined = " ".join(feed.paths)
        check("a key uses the official Data API and does not open the channel page",
              cid == CHANNEL and "www.googleapis.com" in joined and "/youtube/v3/channels" in joined
              and "@VodTester" not in joined and "fixture-key" not in joined)
    finally:
        os.environ["PEAKCUT_YOUTUBE_API_KEY"] = ""
        vod._CACHE.clear()
    feed.paths.clear()
    cid, items = vod.fetch_youtube(f"https://www.youtube.com/channel/{CHANNEL}", "", feed)
    check("a channel id goes straight to the RSS feed",
          cid == CHANNEL and feed.paths == ["www.youtube.com/feeds/videos.xml"] and items[0]["id"] == OLD)

    calls = []

    def helix_read(url, **kwargs):
        path = urlsplit(url).path
        calls.append(path)
        data = kwargs.get("data") or b""
        if path == "/oauth2/token":
            check("the Twitch secret is sent as the body, not stored on the result",
                  b"client_secret=" in data and b"fixture-secret" in data)
            return 200, b'{"access_token":"fixture-token-value","expires_in":4000}'
        if path == "/helix/users":
            return 200, b'{"data":[{"id":"42","login":"vodtester"}]}'
        if "type=archive" in url:
            return 200, b'{"data":[{"id":"501","type":"archive","title":"A","created_at":"2026-12-08T00:00:00Z","duration":"10m0s"}]}'
        return 200, b'{"data":[{"id":"502","type":"upload","title":"B","created_at":"2026-12-09T00:00:00Z","duration":"1m0s"}]}'

    os.environ["PEAKCUT_TWITCH_CLIENT_ID"] = "fixture-id"
    os.environ["PEAKCUT_TWITCH_CLIENT_SECRET"] = "fixture-secret"
    vod._TOKEN.update(id="", value="", until=0)
    try:
        items, fallback = vod.fetch_twitch("vodtester", helix_read)
        check("Twitch uses Helix when credentials are set",
              fallback == "" and [i["id"] for i in items] == ["502", "501"] and "/helix/users" in calls
              and "/gql" not in calls)
        calls.clear()

        def fail_helix(url, **_kwargs):
            path = urlsplit(url).path
            calls.append(path)
            if path == "/oauth2/token":
                return 503, b""
            return 200, (b'{"data":{"user":{"archives":{"edges":[{"node":{"id":"601","title":"G","publishedAt":"2026-12-08T00:00:00Z","lengthSeconds":30}}]},'
                         b'"uploads":{"edges":[]}}}}')

        vod._TOKEN.update(id="", value="", until=0)
        items, fallback = vod.fetch_twitch("vodtester", fail_helix)
        check("Helix failing falls back to the public query",
              fallback.startswith("helix_") and items[0]["id"] == "601" and calls[-1] == "/gql")
    finally:
        os.environ["PEAKCUT_TWITCH_CLIENT_ID"] = ""
        os.environ["PEAKCUT_TWITCH_CLIENT_SECRET"] = ""
        vod._TOKEN.update(id="", value="", until=0)


def test_scan_once_and_drafts():
    vod._CACHE.clear()
    feed = Feed()
    with ctx.as_user(UID), quiet(), patch.object(vod, "_read", feed), \
            patch.object(vod, "_recording", return_value=False), patch.object(vod, "_live_demand", return_value=False), \
            patch.object(storage, "used_bytes", return_value=0):
        creator = creators.create(
            {"name": "Vod Tester", "channel": "https://www.youtube.com/@VodTester", "layout": "full_gameplay",
             "auto_watch": True, "min_len": 15, "max_len": 60},
            watchlist={"key": "youtube:@vodtester", "priority": "C", "order": 1})
        first = vod.scan([creator])
        check("the first look queues nothing", first["queued"] == 0)
        book = vod._load_book()[creator["channel"]]
        check("the first look remembers the video that was already there",
              book["baseline"] and book["ids"] == ["youtube:" + OLD] and book["channel_id"] == CHANNEL)
        vod._CACHE.clear()
        feed.ids = [OLD, NEW]
        second = vod.scan([creator])
        check("a newly published video is queued once", second["queued"] == 1 and second["reason"] == "queued")
        job = jobs.get(second["job"])
        check("the job is the existing video path, marked so it is not queued again",
              job["kind"] == "video" and job["watch_vod"] == "youtube:" + NEW
              and job["source"]["url"] == f"https://www.youtube.com/watch?v={NEW}"
              and job["source"]["type"] == "url" and job["options"]["layout"] == "full_gameplay"
              and job["watch_channel"] == creator["channel"])
        vod._CACHE.clear()
        third = vod.scan([creator])
        check("a restart of the list does not queue the same video", third["queued"] == 0)
        # Drop the remembered id and show that the job alone is enough after a restart.
        vod._CACHE.clear()
        channels = vod._load_book()
        channels[creator["channel"]]["ids"] = ["youtube:" + OLD]
        vod._save_book(channels)
        vod.reconcile()
        check("a job left on disk is remembered again after a restart",
              "youtube:" + NEW in vod._load_book()[creator["channel"]]["ids"])
        vod._CACHE.clear()
        fourth = vod.scan([creator])
        check("the restored id is not queued a second time", fourth["queued"] == 0)

        accounts.save_settings({"watch_buffer": True})
        clip = {"id": "clip01", "score": 50, "status": "done", "version": 1, "title": "Gameplay moment",
                "hook": "Gameplay moment", "description": "", "hashtags": []}
        job["clips"].append(clip)
        with patch.object(buffer, "review_issues", return_value=[]), patch.object(buffer, "create") as create, \
                patch.object(posting, "enqueue") as enqueue:
            watchlist.on_clip_ready(job, clip)
            check("a scored clip is queued as a Buffer draft", clip.get("watch_export", {}).get("state") == "queued")
            posting.on_clip_ready(job, clip)
            watchlist.export_round()
            check("Buffer is not called, and the clip is not posted directly",
                  create.call_count == 0 and enqueue.call_count == 0)
        plain = {"id": "clip02", "score": 0, "status": "done", "version": 1, "title": "Quiet"}
        watchlist.on_clip_ready(job, plain)
        check("a clip with no score does not become a draft", "watch_export" not in plain)

        # The download must not start while a live stream has the machine.
        with patch.object(vod, "may_run", return_value=True):
            taken = jobs._q.get()
        jobs._q.done()
        with patch.object(vod, "may_run", return_value=False):
            waited = jobs._vod_wait(job)
        check("the published video stops and waits instead of keeping the worker",
              taken[1] == job["id"] and waited and job["status"] == "queued"
              and job["stage"] == jobs._VOD_WAIT)

        loud = np.full(80, -60.0)
        loud[40] = -12.0
        found = brain.gameplay_candidates(loud, 80, 2, 15, 60)
        check("a synthetic loud spike is a highlight the draft path can accept",
              bool(found) and found[0]["score"] > 0 and found[0].get("evidence") == "audio_only")

        feed.paths.clear()
        with patch.object(config, "YOUTUBE_VOD", False):
            vod.scan([creator])
        check("turning YouTube off does not read the feed", feed.paths == [])
        with patch.object(config, "VOD_WATCH", False):
            stopped = vod.scan([creator])
        check("turning the whole pass off does nothing", stopped["reason"] == "off")

        # A failed list must not pretend the channel was seen.
        other = creators.create(
            {"name": "Kick Tester", "channel": "https://kick.com/vodtester", "layout": "full_gameplay", "auto_watch": True},
            watchlist={"key": "kick:vodtester", "priority": "C", "order": 2})
        vod._CACHE.clear()
        feed.fail = "http_403"
        missed = vod.scan([other])
        check("a refused list is not treated as an empty channel",
              missed["queued"] == 0 and "https://kick.com/vodtester" in vod._load_book()
              and not vod._load_book()["https://kick.com/vodtester"].get("baseline"))


def test_live_still_starts_when_a_vod_is_the_load():
    with ctx.as_user(UID):
        rows = creators.all_creators()
        creator = next(c for c in rows if c["name"] == "Vod Tester")
        jobs._jobs["running-vod"] = {"id": "running-vod", "user": UID, "status": "running", "kind": "video",
                                     "watch_vod": "youtube:" + NEW, "creator": creator["id"]}
        started = []

        def start(c, *_a, **_k):
            started.append(c["id"])
            return {"id": "live-job"}

        def offline(*_a, **_k):
            return {"live": False, "title": "", "started": None, "embed": ""}

        def online(*_a, **_k):
            return {"live": True, "title": "GTA night", "started": 1_700_000_000, "embed": "vodtester", "viewers": 20}

        try:
            with quiet(), patch.object(load, "busy", return_value=True), patch.object(profiles_live(), "live_shared", offline), \
                    patch.object(live, "start_session", start):
                watchlist.poll([creator])
            check("a busy processor does not start a recording when nobody is live", started == [])
            jobs._jobs.pop("running-vod", None)
            with quiet(), patch.object(load, "busy", return_value=True), patch.object(profiles_live(), "live_shared", online), \
                    patch.object(live, "start_session", start):
                watchlist.poll([creator])
            check("a busy processor still does not start a recording when the load is not a published video", started == [])
            jobs._jobs["running-vod"] = {"id": "running-vod", "user": UID, "status": "running", "kind": "video",
                                         "watch_vod": "youtube:" + NEW, "creator": creator["id"]}
            with quiet(), patch.object(load, "busy", return_value=True), patch.object(profiles_live(), "live_shared", online), \
                    patch.object(live, "start_session", start):
                check("the published video is what may step aside", vod.live_may_preempt() is True)
                watchlist.poll([creator])
            check("a live channel starts while a published video is the heavy work", started == [creator["id"]])
            plain = {"id": "plain-running", "user": UID, "status": "running", "kind": "video", "creator": creator["id"]}
            jobs._jobs["plain-running"] = plain
            check("a video the owner pasted in is not interrupted for this", vod.live_may_preempt() is False)
        finally:
            jobs._jobs.pop("running-vod", None)
            jobs._jobs.pop("plain-running", None)


def profiles_live():
    from studio import profiles
    return profiles


def test_redirect_and_restart_and_download():
    """Redirects, a non-canonical channel after restart, and a download that must not start."""
    import urllib.error
    import urllib.request
    from studio import media

    Guard = getattr(vod, "_Guard", None)
    refused = allowed = False
    if Guard:
        req = urllib.request.Request("https://www.youtube.com/feeds/videos.xml?channel_id=" + CHANNEL)
        try:
            Guard().redirect_request(req, None, 302, "Found", {}, "http://169.254.169.254/latest/meta-data")
        except vod.FetchError as exc:
            refused = exc.code == "blocked"
        try:
            nxt = Guard().redirect_request(
                req, None, 302, "Found", {}, "https://youtube.com/feeds/videos.xml?channel_id=" + CHANNEL)
            allowed = str(getattr(nxt, "full_url", "")).startswith("https://youtube.com/")
        except vod.FetchError:
            allowed = False
    direct = False

    def build(*handlers):
        class Stop:
            def open(self, *args, **kwargs):
                raise urllib.error.URLError("stop")
        build.handlers = handlers
        return Stop()

    build.handlers = ()
    with patch("urllib.request.urlopen", side_effect=AssertionError("direct")), \
            patch("urllib.request.build_opener", build):
        try:
            vod._read("https://www.youtube.com/feeds/videos.xml?channel_id=" + CHANNEL)
        except AssertionError:
            direct = True
        except vod.FetchError:
            direct = False
    uses = Guard is not None and any(isinstance(item, Guard) for item in build.handlers)
    check("a redirect to a link-local address is refused before a connection", refused)
    check("a redirect that stays on an allowed host can continue", allowed)
    check("the video list does not open a redirect by itself", (not direct) and uses)

    raw = "https://youtube.com/@DupTester/videos"
    norm = "https://www.youtube.com/@DupTester"
    with ctx.as_user(UID), quiet(), patch.object(vod, "_read", Feed()), \
            patch.object(vod, "_recording", return_value=False), patch.object(vod, "_live_demand", return_value=False), \
            patch.object(storage, "used_bytes", return_value=0), patch.object(vod, "may_run", return_value=True):
        for existing in list(jobs._jobs.values()):
            if existing.get("watch_vod") and existing.get("status") in ("queued", "running"):
                existing["status"] = "done"
        creator = creators.create(
            {"name": "Dup Tester", "channel": raw, "layout": "full_gameplay", "auto_watch": True},
            watchlist={"key": "youtube:@duptester", "priority": "C", "order": 3})
        vod._CACHE.clear()
        vod._save_book({norm: {"baseline": True, "ids": ["youtube:" + OLD], "error": "", "channel_id": CHANNEL,
                               "fallback": ""}})
        remembered = jobs.create(
            {"type": "url", "url": f"https://www.youtube.com/watch?v={NEW}", "name": "Already queued"},
            {}, creator=creator["id"], enqueue=False,
            extra={"watch_vod": "youtube:" + NEW, "watch_channel": raw})
        remembered["status"] = "done"
        vod.reconcile()
        with jobs._lock:
            jobs._jobs.pop(remembered["id"], None)
            jobs._by_user.get(UID, {}).pop(remembered["id"], None)
        vod._CACHE.clear()
        feed = Feed()
        feed.ids = [OLD, NEW]
        with patch.object(vod, "_read", feed):
            again = vod.scan([creator])
        check("the same video is not queued again when the channel link was not canonical", again["queued"] == 0)

        calls = []

        def info_unknown(url):
            return {"title": "Unknown", "uploader": "u", "duration": 0, "is_live": False,
                    "kind": "video", "thumbnail": "", "bytes": 0}

        def info_huge(url):
            return {"title": "Huge", "uploader": "u", "duration": 600, "is_live": False,
                     "kind": "video", "thumbnail": "", "bytes": 50 * 10 ** 9}

        def grabbed(*args, **kwargs):
            calls.append("download")
            raise AssertionError("downloaded")

        unknown = jobs.create(
            {"type": "url", "url": "https://www.youtube.com/watch?v=ddddddddddd", "name": "Unknown"},
            {}, creator=creator["id"], enqueue=False,
            extra={"watch_vod": "youtube:ddddddddddd", "watch_channel": raw})
        with patch.object(config, "MAX_VIDEO_HOURS", 2), patch.object(media, "info", info_unknown), \
                patch.object(media, "download_audio", grabbed), patch.object(media, "download", grabbed), \
                patch.object(media, "save_thumb", lambda *a, **k: False), patch.object(vod, "may_run", return_value=True):
            try:
                jobs._run_job(unknown)
            except Exception:
                pass
        check("an unknown length is not downloaded when the hour cap is set", calls == [])

        calls.clear()
        huge = jobs.create(
            {"type": "url", "url": "https://www.youtube.com/watch?v=eeeeeeeeeee", "name": "Huge"},
            {}, creator=creator["id"], enqueue=False,
            extra={"watch_vod": "youtube:eeeeeeeeeee", "watch_channel": raw})
        with patch.object(config, "STORAGE_BUDGET_GB", 40), patch.object(storage, "used_bytes", return_value=0), \
                patch.object(media, "info", info_huge), patch.object(media, "download_audio", grabbed), \
                patch.object(media, "download", grabbed), patch.object(media, "save_thumb", lambda *a, **k: False), \
                patch.object(vod, "may_run", return_value=True):
            try:
                jobs._run_job(huge)
            except Exception:
                pass
        check("a video larger than the folder budget is not downloaded", calls == [])

        calls.clear()
        tight = jobs.create(
            {"type": "url", "url": "https://www.youtube.com/watch?v=fffffffffff", "name": "Tight"},
            {}, creator=creator["id"], enqueue=False,
            extra={"watch_vod": "youtube:fffffffffff", "watch_channel": raw})

        def info_tight(url):
            return {"title": "Tight", "uploader": "u", "duration": 600, "is_live": False,
                    "kind": "video", "thumbnail": "", "bytes": 30 * 10 ** 9}

        with patch.object(config, "STORAGE_BUDGET_GB", 40), \
                patch.object(storage, "used_bytes", return_value=20 * 10 ** 9), \
                patch.object(media, "info", info_tight), patch.object(media, "download_audio", grabbed), \
                patch.object(media, "download", grabbed), patch.object(media, "save_thumb", lambda *a, **k: False), \
                patch.object(vod, "may_run", return_value=True):
            try:
                jobs._run_job(tight)
            except Exception:
                pass
            waiting = jobs._q._waiting_vod(("job", tight["id"]))
        check("a video that would cross the budget waits instead of downloading", calls == [] and waiting)

        blocked = getattr(vod, "download_blocked", None)
        stops = False
        if blocked:
            with patch.object(load, "disk_tight", return_value=True), \
                    patch.object(load, "render_disk_full", return_value=False), \
                    patch.object(load, "busy", return_value=False), \
                    patch.object(vod, "_recording", return_value=False), \
                    patch.object(vod, "_live_demand", return_value=False):
                stops = blocked() is True
        check("a download in progress is blocked once the disk reserve is crossed", stops)


def _log_text(cid):
    return [row.get("msg") or "" for row in creators.read_log(cid, 80)]


def test_spare_slot_and_queue():
    """A free slot may clip. A full day remembers every new video and takes turns."""
    now = time.time()
    young = now - 1800
    ancient = now - 10 * 86400

    def item(vid, title, published):
        return vod._item("youtube", vid, title, f"https://www.youtube.com/watch?v={vid}", published, 120, "video")

    with ctx.as_user(UID), quiet(), patch.object(storage, "used_bytes", return_value=0):
        accounts.save_settings({"watch_recordings": 2})
        for creator in creators.all_creators():
            status = creator.get("watch_status") or {}
            if status.get("state") == "live" and creator.get("auto_watch") and creator.get("channel"):
                creators.watch_status(creator["id"], creator["channel"], {
                    "state": "offline", "live_since": 0, "broadcast": "",
                    "title": "", "embed": "", "started": None})
        with patch.object(live, "recording_count", return_value=1):
            check("one recording leaves a slot free, so a published video may start",
                  vod.blocked_reason() == "" and vod.may_run() is True and vod.download_blocked() is False)
        with patch.object(live, "recording_count", return_value=2):
            check("every recording slot full keeps a published video waiting",
                  vod.blocked_reason() == "recording" and vod.download_blocked() is True)
        alpha = creators.create(
            {"name": "Fair Alpha", "channel": "https://www.youtube.com/channel/UCfairaaaaaaaaaaaaaaaaaa",
             "layout": "full_gameplay", "auto_watch": True},
            watchlist={"key": "youtube:fair-a", "priority": "B", "order": 4})
        beta = creators.create(
            {"name": "Fair Beta", "channel": "https://www.youtube.com/channel/UCfairbbbbbbbbbbbbbbbbbb",
             "layout": "full_gameplay", "auto_watch": True},
            watchlist={"key": "youtube:fair-b", "priority": "C", "order": 5})
        _, alpha_url = watchlist.channel_url(alpha["channel"])
        _, beta_url = watchlist.channel_url(beta["channel"])
        creators.watch_status(beta["id"], beta["channel"], {
            "state": "live", "live_since": now - 120, "broadcast": "beta-live",
            "title": "Live", "embed": "", "started": now - 120})
        with patch.object(live, "recording_count", return_value=1):
            check("a live channel that can take the free slot comes first", vod.blocked_reason() == "live")
        with patch.object(live, "recording_count", return_value=1), \
                patch.object(live, "active_for", side_effect=lambda cid: object() if cid == beta["id"] else None):
            check("the channel already being recorded does not block the spare slot", vod.blocked_reason() == "")
        creators.watch_status(beta["id"], beta["channel"], {
            "state": "offline", "live_since": 0, "broadcast": "",
            "title": "", "embed": "", "started": None})

        for existing in jobs.all_jobs():
            if existing.get("watch_vod") and existing.get("status") in ("queued", "running"):
                existing["status"] = "done"
        lists = {
            alpha_url: [item("fairaaa0000", "Old alpha", ancient)],
            beta_url: [item("fairbbb0000", "Old beta", ancient)],
        }

        def fake_listing(_platform, url, _channel_id=""):
            return "", list(lists.get(url, [])), "", ""

        with patch.object(vod, "listing", side_effect=fake_listing), patch.object(vod, "_recording", return_value=True):
            vod.scan([alpha, beta])
        with patch.object(config, "VOD_QUEUE_MAX", 2), patch.object(vod, "listing", side_effect=fake_listing), \
                patch.object(vod, "_recording", return_value=True):
            lists[alpha_url] = [item("fairaaa0000", "Old alpha", ancient),
                                item("fairaaa1111", "Alpha one", young),
                                item("fairaaa2222", "Alpha two", young + 10)]
            lists[beta_url] = [item("fairbbb0000", "Old beta", ancient),
                               item("fairbbb1111", "Beta one", young + 20)]
            capped = vod.scan([creators.get(alpha["id"]), creators.get(beta["id"])])
        queued_keys = [row["key"] for row in vod._load_state()["queue"]]
        check("a full queue drops the busiest channel's oldest video and keeps the other channel",
              capped["queued"] == 0 and capped["reason"] == "recording"
              and queued_keys == ["youtube:fairaaa2222", "youtube:fairbbb1111"],
              f"reason={capped['reason']} keys={queued_keys}")
        check("dropping a video is written on that channel",
              any("list of videos waiting to be clipped is full" in msg for msg in _log_text(alpha["id"])))

        state = vod._load_state()
        state["queue"] = []
        state["drops"] = []
        state["turn"] = ""
        vod._save_state(state)
        lists[alpha_url] = [item("fairaaa0000", "Old alpha", ancient),
                            item("fairaaa3333", "Alpha kept", young)]
        lists[beta_url] = [item("fairbbb0000", "Old beta", ancient),
                           item("fairbbb2222", "Beta kept", young + 5)]
        with patch.object(vod, "listing", side_effect=fake_listing), patch.object(vod, "_recording", return_value=True):
            vod.scan([creators.get(alpha["id"]), creators.get(beta["id"])])
            lists[alpha_url] = [item("fairaaa0000", "Old alpha", ancient)]
            again = vod.scan([creators.get(alpha["id"]), creators.get(beta["id"])])
            remembered = [row["key"] for row in vod._load_state()["queue"]]
            line = vod.overview()["line"]
        check("a video that has left the short list is still waiting",
              again["queued"] == 0 and remembered == ["youtube:fairaaa3333", "youtube:fairbbb2222"])
        check("the watchlist can say how many videos are waiting and why",
              "2 new videos waiting" in line and "Every recording slot is in use" in line)

        aged_logs = sum("older than" in msg for msg in _log_text(alpha["id"]))
        lists[alpha_url] = [item("fairaaa0000", "Old alpha", ancient),
                            item("fairaaa9999", "Alpha ancient", ancient)]
        with patch.object(config, "VOD_MAX_AGE_HOURS", 48), patch.object(vod, "listing", side_effect=fake_listing), \
                patch.object(vod, "_recording", return_value=True):
            vod.scan([creators.get(alpha["id"])])
            vod.scan([creators.get(alpha["id"])])
        book = vod._load_book()[alpha_url]
        check("a video past the age limit is remembered, not queued, and logged once",
              "youtube:fairaaa9999" in book["ids"]
              and "youtube:fairaaa9999" not in [row["key"] for row in vod._load_state()["queue"]]
              and sum("older than" in msg for msg in _log_text(alpha["id"])) == aged_logs + 1)
        check("the watchlist names the video that was left out",
              "Left out: Alpha ancient" in vod.overview()["line"])

        with patch.object(vod, "listing", side_effect=fake_listing), patch.object(vod, "_recording", return_value=False), \
                patch.object(vod, "_live_demand", return_value=False):
            first = vod.scan([creators.get(alpha["id"]), creators.get(beta["id"])])
            started = jobs.get(first["job"]) if first.get("job") else None
            if started:
                started["status"] = "done"
            second = vod.scan([creators.get(alpha["id"]), creators.get(beta["id"])])
            other = jobs.get(second["job"]) if second.get("job") else None
            if other:
                other["status"] = "done"
        check("channels take turns, and a video no longer on the list can still start",
              first["queued"] == 1 and second["queued"] == 1
              and started and started["watch_vod"] == "youtube:fairaaa3333"
              and other and other["watch_vod"] == "youtube:fairbbb2222"
              and vod._load_state()["queue"] == [])


def test_switched_off_source_stays_queued():
    """A source switched off after a video was noticed must not start that video."""
    now = int(time.time())
    cases = (
        ("YouTube", "YOUTUBE_VOD", "https://www.youtube.com/channel/UCoffyoutubeaaaaaaaaaaaa",
         "youtube", "ytoffvid111", "https://www.youtube.com/watch?v=ytoffvid111"),
        ("Twitch", "TWITCH_VOD", "https://www.twitch.tv/offtwitchvod",
         "twitch", "910111213", "https://www.twitch.tv/videos/910111213"),
        ("Kick", "KICK_VOD", "https://kick.com/offkickvod",
         "kick", "kickoffvid1", "https://kick.com/video/kickoffvid1"),
    )
    with ctx.as_user(UID), quiet(), patch.object(storage, "used_bytes", return_value=0):
        for existing in jobs.all_jobs():
            if existing.get("watch_vod") and existing.get("status") in ("queued", "running"):
                existing["status"] = "done"
        for label, flag, channel, platform, vid, url in cases:
            creator = creators.create(
                {"name": f"Off {label}", "channel": channel, "layout": "full_gameplay", "auto_watch": True},
                watchlist={"key": f"{platform}:off", "priority": "C", "order": 9})
            _, canonical = watchlist.channel_url(channel)
            key = f"{platform}:{vid}"
            state = vod._load_state()
            state["queue"] = [vod._queue_row({
                "key": key, "url": url, "title": f"Waiting {label}", "published": now - 600,
                "duration": 90, "kind": "video", "channel": canonical, "creator": creator["id"],
                "noticed": now - 30})]
            state["turn"] = ""
            vod._save_state(state)

            def boom(*_a, **_k):
                raise AssertionError("a switched-off source must not be listed")

            with patch.object(config, flag, False), patch.object(vod, "_recording", return_value=False), \
                    patch.object(vod, "_live_demand", return_value=False), patch.object(vod, "listing", side_effect=boom):
                started = vod.scan([creators.get(creator["id"])])
            waiting = [row["key"] for row in vod._load_state()["queue"]]
            made = [job for job in jobs.all_jobs() if job.get("watch_vod") == key and job.get("status") != "done"]
            check(f"a waiting {label} video does not start after that source is switched off",
                  started["queued"] == 0 and key in waiting and made == [],
                  f"result={started} queue={waiting}")

        # The switched-off video still leaves when it is older than the limit.
        state = vod._load_state()
        aged = [row for row in state["queue"] if row["key"] == "kick:kickoffvid1"]
        check("the switched-off Kick video is still waiting to age out", bool(aged))
        if aged:
            aged[0]["published"] = now - 10 * 86400
            aged[0]["noticed"] = now - 10 * 86400
            vod._save_state(state)
            kick = next(c for c in creators.all_creators() if c["name"] == "Off Kick")
            with patch.object(config, "KICK_VOD", False), patch.object(config, "VOD_MAX_AGE_HOURS", 48), \
                    patch.object(vod, "_recording", return_value=False), \
                    patch.object(vod, "_live_demand", return_value=False):
                vod.scan([kick])
            check("a switched-off video still ages out of the queue",
                  "kick:kickoffvid1" not in [row["key"] for row in vod._load_state()["queue"]])

        # Creating the job is the moment the row leaves. A missing creator does not drop it.
        keeper = creators.create(
            {"name": "Still Here", "channel": "https://www.twitch.tv/stillherevod",
             "layout": "full_gameplay", "auto_watch": True},
            watchlist={"key": "twitch:still", "priority": "C", "order": 10})
        _, keep_url = watchlist.channel_url(keeper["channel"])
        state = vod._load_state()
        state["queue"] = [vod._queue_row({
            "key": "twitch:555444333", "url": "https://www.twitch.tv/videos/555444333",
            "title": "Orphan", "published": now - 100, "duration": 60, "kind": "archive",
            "channel": keep_url, "creator": "deleted-creator", "noticed": now - 10})]
        state["turn"] = ""
        vod._save_state(state)
        with patch.object(vod, "_recording", return_value=False), patch.object(vod, "_live_demand", return_value=False):
            orphan = vod.scan([keeper])
        check("a waiting video whose creator is gone stays in the queue",
              orphan["queued"] == 0 and "twitch:555444333" in [row["key"] for row in vod._load_state()["queue"]])


def main():
    config.user_dir(UID).mkdir(parents=True, exist_ok=True)
    test_parsers()
    test_choose_once()
    test_gate()
    test_queue_lets_live_and_ordinary_work_pass()
    test_blocked_reads()
    test_sources_and_fallback()
    test_scan_once_and_drafts()
    test_live_still_starts_when_a_vod_is_the_load()
    test_redirect_and_restart_and_download()
    test_spare_slot_and_queue()
    test_switched_off_source_stays_queued()
    print("\n%d failed" % len(fails) if fails else "\nALL PASSED", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
