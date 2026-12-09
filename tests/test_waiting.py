"""The one list of work that is waiting on a person. Buffer stays a mocked draft."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, ".")
work = tempfile.TemporaryDirectory(prefix="pc-waiting-")
BASE = "https://peakcut.example.test"
os.environ.update(PEAKCUT_DATA=work.name, DATABASE_URL="", PEAKCUT_ACCOUNTS="1", PEAKCUT_PUBLIC_URL=BASE,
                  PEAKCUT_AI_KEY="", PEAKCUT_AI_KEY_FILE="", PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0",
                  PEAKCUT_VERIFY_EMAIL="0", BUFFER_API_KEY="", BUFFER_TIKTOK_CHANNEL_ID="gaming-channel",
                  DISCORD_CLIPS_WEBHOOK_URL="", DISCORD_LIVE_WEBHOOK_URL="", DISCORD_STATUS_WEBHOOK_URL="")
from studio import accounts, ai_limits, auth, buffer, config, ctx, db, jobs, server, waiting, watchlist

failures = []
ORIGIN = {"Origin": BASE}


def check(name, value):
    print(("PASS " if value else "FAIL ") + name)
    if not value:
        failures.append(name)


def _by_kind(rows):
    return {row["kind"]: row for row in rows}


def test_rules():
    now = 1_000_000
    held = {"id": "held1", "status": "held", "title": "The bridge", "made_at": 50,
            "quality": {"issues": ["The end of the clip is black or unreadable."]},
            "error": "The end of the clip is black or unreadable."}
    draft = {"id": "draft1", "status": "done", "title": "Ready", "made_at": 40,
             "watch_export": {"state": "draft"}, "buffer_remote_status": "needs_approval"}
    sent = {"id": "sent1", "status": "done", "title": "Already sent", "made_at": 30,
            "watch_export": {"state": "draft"}, "buffer_remote_status": "sent"}
    parked = {"id": "park1", "status": "done", "title": "Parked", "made_at": 20,
              "watch_export": {"state": "held", "error": "The opening frames are black or unreadable."}}
    broken = {"id": "bad1", "status": "error", "title": "Broken cut", "made_at": 10,
              "error": "The saved highlight could not be rendered."}
    expired = {"id": "old1", "status": "error", "title": "Gone", "raw_expired": True, "error": "The raw recording has expired."}
    clean = {"id": "ok1", "status": "done", "title": "Fine", "made_at": 1}
    job = {"id": "job1", "kind": "live", "creator": "c1", "title": "Night race", "created": 1, "status": "done",
           "error": "The platform could not reconnect (capture: ffmpeg_exit).",
           "recording_faults": [{"phase": "capture", "code": "ffmpeg_exit", "at": 9},
                                {"phase": "capture", "code": "https://cdn.example/secret?sig=1", "at": 8}],
           "clips": [held, draft, sent, parked, broken, expired, clean],
           "candidates": [{"id": "m1", "state": "failed", "created": 7, "reason": "The entertainment reviewer did not answer."},
                          {"id": "m2", "state": "waiting", "analysis": "api_failed", "due": now + 30, "created": 6,
                           "reason": "The AI service was busy."}]}
    quiet = {"id": "job2", "kind": "live", "title": "Offline", "status": "done", "created": 1,
             "error": "This channel is not live right now.",
             "recording_faults": [{"phase": "resolve", "code": "offline", "at": 3}], "clips": []}
    healed = {"id": "job3", "kind": "live", "title": "Back", "status": "live", "stage": "Recording", "created": 1,
              "recording_faults": [{"phase": "capture", "code": "ffmpeg_exit", "at": 4}], "clips": []}
    before = json.dumps([job, quiet, healed])
    rows = waiting.collect([job, quiet, healed], disk_full=False, disk_tight=True, now=now,
                           ai={"reason": "provider_rate", "retry_at": now + 60})
    check("reading the list does not change the jobs", json.dumps([job, quiet, healed]) == before)
    kinds = [row["kind"] for row in rows]
    check("disk and the AI wait lead the list", kinds[:2] == ["disk", "rate_limit"])
    by = {}
    for row in rows:
        by.setdefault(row["kind"], []).append(row)
    check("a tight disk is one row with its code", by["disk"][0]["code"] == "disk_tight" and by["disk"][0]["open"] == "storage" and not by["disk"][0]["retry"])
    check("an AI 429 is shown with when to retry and no button that would call the service",
          by["rate_limit"][0]["code"] == "provider_rate" and by["rate_limit"][0]["retry_at"] == now + 60 and not by["rate_limit"][0]["retry"])
    held_row = next(row for row in rows if row["id"] == "held:job1:held1")
    check("a held clip names the failed check and cannot be retried into a draft",
          "black" in held_row["reason"] and held_row["retry"] == "" and held_row["open"] == "clip")
    check("a Buffer draft waiting for review is listed, and a sent one is not",
          any(row["clip"] == "draft1" and row["kind"] == "buffer_review" and row["code"] == "needs_approval" and not row["retry"] for row in rows)
          and not any(row["clip"] == "sent1" for row in rows))
    check("a held draft stays a manual review",
          any(row["clip"] == "park1" and row["kind"] == "held_draft" and "opening frames" in row["reason"] and not row["retry"] for row in rows))
    check("a failed render can be retried and an expired source cannot",
          any(row["clip"] == "bad1" and row["retry"] == "render" for row in rows)
          and any(row["clip"] == "old1" and row["retry"] == "" for row in rows))
    check("a finished clip with nothing pending is left off the list", not any(row["clip"] == "ok1" for row in rows))
    fault = next(row for row in rows if row["kind"] == "recording_fault")
    check("a terminal recording keeps the fault code and drops the signed address",
          fault["code"] == "capture/ffmpeg_exit" and "sig=" not in json.dumps(rows) and fault["retry"] == "")
    check("going offline, or a fault that already recovered, is not waiting on a person",
          not any(row["job"] in {"job2", "job3"} for row in rows))
    check("a failed highlight and a 429 wait on a highlight are both visible",
          any(row["candidate"] == "m1" and row["retry"] == "candidate" for row in rows)
          and any(row["candidate"] == "m2" and row["code"] == "http_429" and not row["retry"] for row in rows))
    piled = [{"id": "wide", "title": "Wide", "clips": [{"id": f"c{i}", "status": "held", "title": str(i), "error": "Held."} for i in range(90)]}]
    snap = waiting.snapshot(piled)
    check("the count is complete and the payload stays capped", snap["waiting_count"] == 90 and len(snap["waiting"]) == waiting.LIMIT)


def _clip(job, **kw):
    clip = {"id": kw.pop("id"), "status": "done", "title": kw.get("title", "Clip"), "start": 1, "end": 20,
            "style": "clean", "layout": "full_gameplay", "version": 1, "made_at": time.time()}
    clip.update(kw)
    job["clips"].append(clip)
    jobs.save(job)
    return clip


def test_api(owner, other):
    with ctx.as_user(owner.id):
        job = jobs.create({"type": "live", "name": "Night race"}, {}, enqueue=False, kind="live")
        job.update(title="Night race", status="done", creator="c1", watch_broadcast="b1",
                   error="The platform could not reconnect (capture: ffmpeg_exit).",
                   recording_faults=[{"phase": "capture", "code": "ffmpeg_exit", "at": 11}])
        held = _clip(job, id="held1", status="held", title="The bridge",
                     error="The end of the clip is black or unreadable.",
                     quality={"issues": ["The end of the clip is black or unreadable."]})
        _clip(job, id="draft1", title="Buffer clip", watch_export={"state": "draft"}, buffer_remote_status="draft")
        _clip(job, id="park1", title="Parked", watch_export={"state": "held", "error": "Gameplay is black or unreadable midway through the clip."})
        broken = _clip(job, id="bad1", status="error", title="Broken cut", version=0,
                       error="The saved highlight could not be rendered.")
        failed = _clip(job, id="exp1", title="Export", watch_export={"state": "failed", "error": "Buffer returned HTTP 503.", "attempts": 3, "due": 0})
        (Path(job["dir"]) / "clips").mkdir(exist_ok=True)
        (Path(job["dir"]) / "clips" / "clip.mp4").write_bytes(b"synthetic")
        failed["file"] = "clip.mp4"
        source = Path(work.name) / "p01_00000.ts"
        source.write_bytes(b"synthetic")
        from studio import candidates
        added = candidates.enqueue(job, {"min_score": 70, "min_gap_min": 0, "live_per_hour": 4, "layout": "full_gameplay",
                                         "style": "clean", "min_len": 15, "max_len": 60},
                                   [(source, 100, 130)], 100, 130, 115, "Jump")
        check("the failed highlight is kept for a retry", added and job["candidates"])
        moment = job["candidates"][0]
        moment.update(state="failed", reason="Rendering failed. Retry this highlight.")
        jobs.save(job)
        jid = job["id"]
    client = TestClient(server.app, base_url=BASE, cookies={auth.COOKIE: auth.start_session(owner.id)})
    stranger = TestClient(server.app, base_url=BASE, cookies={auth.COOKIE: auth.start_session(other.id)})
    calls = []
    with (patch.object(buffer, "create", side_effect=lambda *a, **k: calls.append("create")),
          patch.object(load_disk(), "disk_tight", return_value=True),
          patch.object(load_disk(), "disk_full", return_value=False)):
        status = client.get("/api/status", headers=ORIGIN)
        body = status.json()
        rows = body["waiting"]
        check("status carries the waiting list without a second poll", status.status_code == 200 and body["waiting_count"] == len(rows) >= 7)
        setup = body.get("setup")
        check("status carries the install check on its own and does not echo the channel id",
              isinstance(setup, list) and "gaming-channel" not in json.dumps(setup)
              and all("retry" not in row for row in setup))
        by = _by_kind(rows)
        check("the API names the held check, the fault code and the Buffer draft",
              "black or unreadable" in next(r["reason"] for r in rows if r["clip"] == "held1")
              and by["recording_fault"]["code"] == "capture/ffmpeg_exit"
              and any(r["kind"] == "buffer_review" and r["clip"] == "draft1" and not r["retry"] for r in rows)
              and any(r["kind"] == "disk" and r["code"] == "disk_tight" for r in rows))
        check("retry is only offered for the failed render, export and highlight",
              {r["retry"] for r in rows if r["retry"]} == {"render", "export", "candidate"})
        sync = client.get("/api/sync", headers=ORIGIN).json()
        check("sync reuses the same list when the jobs are already being sent",
              sync["waiting_count"] == body["waiting_count"] and sync["jobs"][0]["id"] == jid)
        same = client.get("/api/sync?v=" + sync["v"], headers=ORIGIN).json()
        check("an unchanged sync does not rebuild the list", same == {"v": sync["v"]})
        stranger_rows = stranger.get("/api/status", headers=ORIGIN).json()
        check("another account does not see these jobs", stranger_rows["waiting_count"] == 1 and stranger_rows["waiting"][0]["kind"] == "disk")
        refused = client.post(f"/api/jobs/{jid}/clips/held1/retry", headers=ORIGIN)
        check("approving a held clip is not a retry and does not render or post",
              refused.status_code == 409 and held["status"] == "held" and calls == [])
        missing = client.post("/api/posts", json={"job": jid, "clip": "held1", "accounts": ["a"], "now": True}, headers=ORIGIN)
        check("posting a held clip is refused", missing.status_code in {403, 404} and calls == [])
        other_try = stranger.post(f"/api/jobs/{jid}/clips/bad1/retry", headers=ORIGIN)
        check("someone else cannot retry the render", other_try.status_code == 404)
        with patch.object(jobs._q, "put", lambda *a, **k: None):
            retried = client.post(f"/api/jobs/{jid}/clips/bad1/retry", headers=ORIGIN)
        check("retrying a failed render queues the same clip and does not call Buffer",
              retried.status_code == 200 and broken["status"] == "queued" and calls == [])
        exported = client.post(f"/api/jobs/{jid}/clips/exp1/export-retry", headers=ORIGIN)
        check("retrying a failed export only queues it",
              exported.status_code == 200 and failed["watch_export"]["state"] == "queued" and calls == [])
        held_export = client.post(f"/api/jobs/{jid}/clips/park1/export-retry", headers=ORIGIN)
        check("a held draft cannot be retried past the check", held_export.status_code == 409 and calls == [])
        again = client.post(f"/api/jobs/{jid}/candidates/{moment['id']}/retry", headers=ORIGIN)
        check("retrying a failed highlight uses the existing queue and still does not post",
              again.status_code == 200 and moment["state"] == "waiting" and calls == [])
    _draft_not_publish(owner, job, failed)


def load_disk():
    from studio import load
    return load


def _draft_not_publish(owner, job, clip):
    seen = []

    def fake_request(key, query, variables, mutation=False):
        seen.append(query)
        if "createPost" in query:
            return {"createPost": {"__typename": "PostActionSuccess", "post": {"id": "post-1", "status": "draft"}}}
        return {"channel": {"id": "gaming-channel", "service": "tiktok", "isDisconnected": False, "isLocked": False}}

    with db.engine.begin() as cn:
        cn.execute(db.users.update().where(db.users.c.id == owner.id).values(is_admin=True))
    with ctx.as_user(owner.id):
        accounts.save_settings({"watch_buffer": True})
        clip["watch_export"].update(state="queued", due=time.time(), attempts=0, error="")
        with (patch.object(buffer, "review_issues", return_value=[]),
              patch.object(buffer, "_request", side_effect=fake_request),
              patch.object(config, "buffer_api_key", return_value="test-key")):
            watchlist._export(job, clip, clip["watch_export"])
    check("a retried export saves a Buffer draft and does not publish",
          clip["watch_export"]["state"] == "draft" and clip.get("buffer_remote_status") != "sent"
          and any("saveToDraft: true" in query and "createPost" in query for query in seen)
          and not any("shareNow" in query or "publish" in query.lower() for query in seen))


db.init()
owner, _ = auth._create("waiting-owner@example.test", "Owner")
other, _ = auth._create("waiting-other@example.test", "Other")
test_rules()
test_api(owner, other)
sys.exit(1 if failures else 0)
