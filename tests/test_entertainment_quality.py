"""Calibrate scoring on paired provider replies and check versioned owner feedback."""
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, ".")
work = tempfile.TemporaryDirectory(prefix="pc-quality2-")
BASE = "https://peakcut.example.test"
os.environ.update(PEAKCUT_DATA=work.name, DATABASE_URL="", PEAKCUT_ACCOUNTS="1", PEAKCUT_PUBLIC_URL=BASE,
                  PEAKCUT_AI_KEY="", PEAKCUT_AI_KEY_FILE="", PEAKCUT_FETCH_MODEL="0", PEAKCUT_UPDATE_CHECK="0")
from studio import ai, ai_limits, auth, brain, candidates, config, ctx, db, entertainment, jobs, media, quality, render, server

failures = []
FRAMES = [110, 125, 140, 155, 168]
RUBRIC = dict(entertainment=95, humor=80, surprise=85, context=95, payoff=95, cut=90)
BASE_DECISION = dict(kind="joke", score=95, title="The crash", start=8, end=58,
                     setup_at=10, development_at=25, payoff_at=40, reaction_at=55,
                     setup="A car approaches a narrow bridge", payoff="The car suddenly goes sideways",
                     reaction="The driver stops and the camera overlay shows laughter",
                     reason="A car goes sideways", evidence=["frame"], rubric=RUBRIC)


def check(name, value):
    print(("PASS " if value else "FAIL ") + name)
    if not value:
        failures.append(name)


def judge(payload):
    with patch.object(ai, "see", return_value=(json.dumps(payload), 0, 0)) as model:
        result = entertainment.judge(b"jpeg", FRAMES, "", "No chat", 100, 175, "Fixture", "gta6", min_len=15, max_len=60)
    return result, model.call_count


def compare():
    tests = [
        ("quiet joke", BASE_DECISION, True),
        ("clutch play", {**BASE_DECISION, "kind":"play", "rubric":{**RUBRIC, "humor":20}}, True),
        ("facecam-backed fail", {**BASE_DECISION, "kind":"fail"}, True),
        ("loud routine driving", {**BASE_DECISION, "rubric":{**RUBRIC, "entertainment":35, "context":35, "payoff":25}}, False),
        ("request to clip without payoff", {**BASE_DECISION, "rubric":{**RUBRIC, "cut":28, "payoff":32}}, False),
        ("cut away before the reaction", {**BASE_DECISION, "end":49}, False),
        ("invented visual payoff", {**BASE_DECISION, "payoff_at":44}, False),
    ]
    old_accepts = new_accepts = old_calls = new_calls = 0
    for label, payload, expected in tests:
        with patch.object(ai, "see", return_value=(json.dumps(payload), 0, 0)) as model:
            old, _ = brain.judge_gameplay(b"jpeg", 100, 175, "Fixture", "gta6")
        (new, audit), calls = judge(payload)
        old_calls += model.call_count
        new_calls += calls
        old_accepts += bool(old and old["score"] >= 80)
        new_accepts += bool(new)
        check(label + " follows the expected outcome", bool(new) == expected and 0 <= audit["score"] <= 100)
    check("paired comparison removes four false positives without losing the three curated positives",
          (old_accepts, new_accepts, old_calls, new_calls) == (7, 3, 7, 7))
    with patch.object(config, "ENTERTAINMENT_GOOD", 75):
        check("configured scoring band boundaries are applied",
              [entertainment.classify(score) for score in (39, 40, 74, 75, 85)] ==
              ["reject", "uncertain", "uncertain", "good", "strong"])
    check("invalid caption ordering is caught locally",
          quality.caption_timing_issue([{"s":2, "e":3}, {"s":1, "e":2}], 0, 6) is not None)


def test_queue(owner):
    with ctx.as_user(owner.id):
        job = jobs.create({"type":"live", "name":"Test"}, {}, enqueue=False, kind="live")
        source = Path(work.name) / "p01_00000.ts"
        source.write_bytes(b"synthetic")
        settings = {"min_score":70, "min_gap_min":0, "live_per_hour":4, "layout":"full_gameplay",
                    "style":"clean", "min_len":15, "max_len":60}
        for start in [100, 200]:
            candidates.enqueue(job, settings, [(source, start, start + 75)], start, start + 75, start + 40,
                               "Jump: audio", context="No chat")
        first, second = job["candidates"]
        clip, review = entertainment.evaluate(BASE_DECISION, 100, 175, FRAMES, has_speech=False,
                                               min_len=15, max_len=60, game="gta6")
        with (patch.object(entertainment, "prepare", return_value=(b"jpeg", FRAMES, "", "digest", 5)),
              patch.object(entertainment, "judge", side_effect=[ai_limits.Deferred("provider_rate", 10**10), (clip, review)]) as judge_call,
              patch.object(jobs, "try_submit_live", return_value=False)):
            candidates._review(job, first)
            check("rate limiting keeps the footage for a later review",
                  first["state"] == "waiting" and first["due"] >= 10**10 and candidates._segments(job, first)[0][0].exists())
            candidates._review(job, first)
            candidates._review(job, second)
            check("a duplicate digest is rejected before another API call",
                  judge_call.call_count == 2 and second["analysis"] == "duplicate" and len(job["clips"]) == 1)
        check("the review decision and weighted rubric are visible to the owner",
              jobs.public(job)["candidates"][0]["review"]["rubric"]["context"] == 95)
        product = job["clips"][0]
        product.update(src=str(source), src_offset=100, facecam_checked=True, captions=False)
        (Path(job["dir"]) / "clips").mkdir()
        issues = {"version":1, "revision":quality.REVIEW_REVISION, "issues":["The end of the clip is black or unreadable."]}
        with (patch.object(media, "probe", return_value={"width":640, "height":360}),
              patch.object(quality, "gameplay_issue", return_value=None),
              patch.object(quality, "review", return_value=issues),
              patch.object(jobs, "_prepare_gameplay", return_value=None),
              patch.object(render, "render_clip", return_value={"file":"result.mp4"}),
              patch.object(jobs, "on_clip_ready", []) as callbacks):
            announced = []
            callbacks.append(lambda *_: announced.append(True))
            jobs.render_one(job, product, [])
        check("failed render quality prevents the automatic ready and Buffer callbacks",
              product["status"] == "held" and "black" in product["error"] and not announced)
        product.update(status="done", version=1)
        jobs.save(job)
        return job, product


def test_feedback(owner, other, job, clip):
    path = f"/api/jobs/{job['id']}/clips/{clip['id']}/rating"
    viewer = TestClient(server.app, base_url=BASE, cookies={auth.COOKIE:auth.start_session(other.id)})
    client = TestClient(server.app, base_url=BASE, cookies={auth.COOKIE:auth.start_session(owner.id)})
    bad = {"version":1, "rating":"bad", "reasons":["boring", "no_context"]}
    check("another account cannot rate this clip", viewer.put(path, json=bad).status_code == 404)
    check("obsolete render versions are rejected", client.put(path, json={**bad,"version":2}).status_code == 409)
    check("invalid reasons are rejected", client.put(path, json={**bad,"reasons":["invalid"]}).status_code == 400)
    saved = client.put(path, json=bad)
    check("a bad rating stores optional reasons on that exact clip version",
          saved.status_code == 200 and saved.json()["reasons"] == bad["reasons"])
    disk = json.loads((Path(job["dir"]) / "job.json").read_text())
    check("feedback survives reload without changing the model score",
          disk["clips"][0]["ratings"]["1"]["rating"] == "bad" and disk["clips"][0]["score"] == clip["score"])
    good = client.put(path, json={"version":1,"rating":"good"})
    check("a good rating can replace the prior rating", good.status_code == 200 and good.json()["reasons"] == [])


db.init()
owner, _ = auth._create("quality-owner@example.test", "Owner")
other, _ = auth._create("quality-reader@example.test", "Reader")
compare()
test_feedback(owner, other, *test_queue(owner))
sys.exit(bool(failures))
