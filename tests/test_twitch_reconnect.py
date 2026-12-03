"""Reproduce the live resolver, FFmpeg exits and timeline with synthetic Twitch inputs."""
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, ".")
work = tempfile.TemporaryDirectory(prefix="pc-twitch-reconnect-")
os.environ.update(PEAKCUT_DATA=work.name, DATABASE_URL="", DISCORD_STATUS_WEBHOOK_URL="")
from studio import creators, live, jobs, media

failures = []
SECRET_URL = "https://twitch.example.test/playlist.m3u8?token=fixture-only"
INFO = {"urls": [SECRET_URL], "title": "Synthetic broadcast", "uploader": "fixture"}


def check(name, value):
    print(("PASS " if value else "FAIL ") + name)
    if not value:
        failures.append(name)


class Capture:
    def __init__(self, path, part, seconds, error, *, segments=True):
        self.stdout = io.BytesIO(bytes(2 * live.SR * seconds))
        self.stderr = io.BytesIO(error.encode())
        self.returncode = 1 if error else 0
        if seconds and segments:
            name = f"p{part:02d}_00000.ts"
            (path / name).write_bytes(b"synthetic segment")
            (path / f"p{part:02d}.csv").write_text(f"{name},0,{seconds}\n")

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode


def session(name):
    folder = Path(work.name) / name
    folder.mkdir()
    job = dict(dir=str(folder), id=name, user="fixture", source={"url":"https://www.twitch.tv/fixture", "name":"Fixture"},
               clips=[], title="Fixture", creator=None, ai={})
    return live.Session(job, creators.DEFAULTS), job


def check_resolution():
    cases = [(TimeoutError("connection timed out"), "timeout"), (Exception("HTTP Error 503: " + SECRET_URL), "http_503"),
             (Exception("The channel is not currently live"), "offline"),
             (Exception("unexpected extractor response"), "resolve_error")]
    for fault, want in cases:
        with patch("yt_dlp.YoutubeDL") as ydl:
            ydl.return_value.__enter__.return_value.extract_info.side_effect = fault
            try:
                live.resolve("https://www.twitch.tv/fixture")
            except live.CaptureUnavailable as exc:
                got = exc.code
                check("the resolver exception contains no signed URL", SECRET_URL not in str(exc))
            except live.NotLive:
                got = "offline"
            check(f"yt-dlp classifies {want}", got == want)
    with patch("yt_dlp.YoutubeDL") as ydl:
        ydl.return_value.__enter__.return_value.extract_info.return_value = {"is_live":True}
        try:
            live.resolve("https://www.twitch.tv/fixture")
        except live.CaptureUnavailable as exc:
            check("live metadata without an address is retryable", exc.code == "missing_stream_address")


def check_recovery():
    s, job = session("resume")
    fresh = {**INFO, "urls": ["https://twitch.example.test/fresh.m3u8?token=second"]}
    offline = live.NotLive("offline")
    # Stable recording, unsuccessful FFmpeg start on a stale URL, one resolver error, partial offline report,
    # resumed recording, then two consecutive offline reports.
    scheduled = [INFO, INFO, live.CaptureUnavailable("timeout"), offline, fresh, offline, offline]
    with (patch.object(live, "resolve", side_effect=scheduled) as resolve,
          patch.object(s.stop_flag, "wait", return_value=False) as waits,
          patch.object(s, "_disk_should_stop", return_value=False),
          patch.object(media, "recording_quality", return_value={"height":720}),
          patch.object(live.subprocess, "Popen", side_effect=[
              Capture(s.buf, 1, 21, "connection reset"),
              Capture(s.buf, 2, 0, "HTTP error 403 " + SECRET_URL),
              Capture(s.buf, 3, 5, "")]) as proc):
        s._ingest_loop()
    check("each retry resolves a fresh address and FFmpeg receives the replacement", resolve.call_count == 7
          and fresh["urls"][0] in proc.call_args.args[0])
    check("attempts count all retried resolutions; success counts only resumed audio", job["recording_reconnect_attempts"] == 6
          and job["recording_reconnects"] == 1)
    check("capture and resolver diagnostics contain only stable codes",
          [k["code"] for k in job["recording_faults"]][:5] ==
          ["network_error", "http_403", "timeout", "offline", "capture_eof"]
          and "token=" not in json.dumps(job))
    check("a confirmed live end does not become an error", s.ended and not job.get("error"))
    check("reconnect delays grow up to the retry bound", [c.args[0] for c in waits.call_args_list] == [2, 4, 8, 16, 30, 30])
    check("the first real segments survive the stale address and keep monotonic media time",
          [(p.name, a, b) for p, a, b in s.segments] == [("p01_00000.ts", 0, 21), ("p03_00000.ts", 21, 26)]
          and all(p.exists() for p, _, _ in s.segments))
    reload = live.Session(job, creators.DEFAULTS)
    reload.part = 3
    reload._scan_segments(recover=True)
    check("the same timeline a restart sees survives a missing middle CSV", reload.segments == s.segments)
    jobs.save(job)
    check("offsets and attempt counters are persisted", json.loads((s.dir / "job.json").read_text())["recording_offsets"]
          == {"1":0.0, "2":21.0, "3":21.0})


def check_endings():
    s, job = session("fatal")
    with (patch.object(live, "resolve", side_effect=[INFO] + [live.CaptureUnavailable("http_503")] * 6) as resolve,
          patch.object(s.stop_flag, "wait", return_value=False),
          patch.object(s, "_disk_should_stop", return_value=False), patch.object(media, "recording_quality", return_value={}),
          patch.object(live.subprocess, "Popen", return_value=Capture(s.buf, 1, 25, "timed out"))):
        s._ingest_loop()
    check("an exhausted reconnect keeps previous media and a technical error, with a finite call ceiling",
          resolve.call_count == 6 and "http_503" in job["error"] and s.segments[0][0].exists())
    with patch.object(jobs, "submit_live", side_effect=lambda fn: fn()), patch.object(live.alerts, "notify"), \
            patch.object(s, "_transcribe_step", return_value=False):
        s.pending.clear()
        s._analyze()
    check("the normal cleanup path preserves the failed recording's retained segments", s.segments[0][0].exists())

    s, job = session("offline")
    with patch.object(live, "resolve", side_effect=live.NotLive("offline")) as resolve, \
            patch.object(s.stop_flag, "wait", return_value=False), patch.object(live.subprocess, "Popen") as proc:
        s._ingest_loop()
    check("an already offline channel performs two polls and no FFmpeg starts",
          resolve.call_count == 2 and not proc.called and "not live" in job["error"])


check_resolution()
check_recovery()
check_endings()
sys.exit(bool(failures))
