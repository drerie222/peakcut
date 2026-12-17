"""One synthetic live stream, from the first loud second to a Buffer draft.

ffmpeg builds the picture, the facecam and the sound on this machine. The real
recording clock, spike watcher, highlight queue, renderer, caption burn-in,
retention sweep and draft export all run. Buffer, Discord and the vision model
are stand-ins: nothing is published, no paid service is called, and no stream
is downloaded.

Two separate events are planted. A loudness jump, then a chat burst from
several people. Each one should become exactly one draft. Asking the exporter
again must not create a second draft for the same clip.

The speech model stays unloaded. The gaming listener still runs and is given
silence, so it cannot store words. Captions come from the separate microphone
track through the real burn-in, with a stand-in transcript in place of
Parakeet. Run `python tests/probelauf.py` for the same path plus the resource
line this file already prints.
"""
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

data = tempfile.TemporaryDirectory(prefix="pc-e2e-")
os.environ.update(
    PEAKCUT_DATA=data.name, DATABASE_URL="", PEAKCUT_ACCOUNTS="1",
    PEAKCUT_PUBLIC_URL="https://peakcut.example.test", PEAKCUT_FETCH_MODEL="0",
    PEAKCUT_UPDATE_CHECK="0", PEAKCUT_VERIFY_EMAIL="0", PEAKCUT_VOICE="0",
    PEAKCUT_AUDIBLE_CAPTIONS="0", PEAKCUT_QUALITY_SPARE="0", PEAKCUT_DRAFT_ONLY="1",
    PEAKCUT_AI_KEY="", PEAKCUT_AI_KEY_FILE="", PEAKCUT_AI_MODELS="",
    DISCORD_CLIPS_WEBHOOK_URL="", DISCORD_LIVE_WEBHOOK_URL="", DISCORD_STATUS_WEBHOOK_URL="",
    BUFFER_API_KEY="fake-key-for-tests", BUFFER_TIKTOK_CHANNEL_ID="gaming-channel",
    PEAKCUT_GAMING_TRIGGERS="1", PEAKCUT_VOD_WATCH="1")
sys.path.insert(0, ".")

import httpx
import sqlalchemy as sa
from unittest.mock import patch

from studio import (
    accounts, ai, auth, buffer, candidates, config, creators, ctx, db, discord_clips,
    entertainment, jobs, live, media, posting, render, storage, transcribe, vod, watchlist,
)

# A short stream is enough: the watcher needs a minute of baseline, then two
# events far enough apart that the built-in gap lets both through, and enough
# tail for the second cut to sit fully inside the recording.
SECONDS = 150
LOUD_START, LOUD_END = 62, 67
CHAT_START, CHAT_END = 128, 136
MIN_LEN, MAX_LEN = 15, 18
PEOPLE = ("ada", "ben", "cio", "dax", "emi", "fox")
CAPTION = ({"w": "nice", "s": 1.1, "e": 1.5}, {"w": "shot", "s": 1.5, "e": 2.0})
FEEDS = {"clips": "/sim-clips", "live": "/sim-live", "status": "/sim-status"}

fails = []
heard = {"n": 0}
reviews = []
buffer_calls = []
discord_sent = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or not detail else "   " + detail), flush=True)
    if not ok:
        fails.append(name)


def cut_for(marks, window, min_len, max_len):
    """A cut the entertainment reviewer will accept, using only the sampled panels."""
    marks = sorted({round(float(mark), 2) for mark in marks})
    end = min(float(window), float(max_len))
    if end - 0.25 >= min_len:
        end = round(end - 0.25, 2)
    start = 0.0
    span = end - start
    if span + 0.05 < min_len or span - 0.05 > max_len:
        return None
    setup_cap = min(9.0, span * 0.30)
    react_cap = min(10.0, span * 0.35)
    setups = [mark for mark in marks if start <= mark <= start + setup_cap]
    payoffs = [mark for mark in marks if mark >= start + 2 and end - mark >= 1.5]
    reactions = [mark for mark in marks if end - react_cap - 0.05 <= mark <= end]
    for setup in setups:
        for payoff in payoffs:
            if payoff <= setup:
                continue
            for reaction in reactions:
                if reaction <= payoff or end - reaction > react_cap + 0.05:
                    continue
                development = round((setup + payoff) / 2, 2)
                if not setup < development < payoff:
                    continue
                return {
                    "kind": "play", "start": start, "end": end,
                    "setup_at": setup, "development_at": development,
                    "payoff_at": payoff, "reaction_at": reaction,
                    "setup": "A car swings into the lane",
                    "payoff": "It clears the gap",
                    "reaction": "The driver throws both hands up",
                    "evidence": ["frame"],
                    "rubric": {key: 90 for key in entertainment.WEIGHTS},
                }
    return None


def decision_from(prompt):
    section = re.search(r"window start: (.+?) Window:", prompt).group(1)
    marks = [float(part) for part in re.findall(r"\d+(?:\.\d+)?", section)]
    window = float(re.search(r"Window: ([0-9.]+)s", prompt).group(1))
    bounds = re.search(r"Choose a (\d+)\D+(\d+)s cut", prompt)
    found = cut_for(marks, window, int(bounds.group(1)), int(bounds.group(2)))
    if not found:
        return {"reject": "The stand-in could not ground a cut on the sampled panels."}
    return found


def test_review_cut():
    marks = [0.5, 1.8, 10.8, 14.8, 17.5]
    found = cut_for(marks, 18.0, MIN_LEN, MAX_LEN)
    frames = [200 + mark for mark in marks]
    clip, review = entertainment.evaluate(
        found, 200, 218, frames, has_speech=False, min_len=MIN_LEN, max_len=MAX_LEN, game="gta6")
    check("a grounded review accepts the sampled panels",
          bool(clip) and clip["score"] >= 65 and 200 < clip["peak_sec"] < 218,
          "" if clip else str(review))


def write_wav(path, samples, rate):
    pcm = np.clip(samples, -1, 1)
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes((pcm * 32767).astype(np.int16).tobytes())


def programme_pcm():
    """16 kHz audio with one loud patch, in the same units the recorder stores."""
    count = SECONDS * live.SR
    t = np.arange(count) / live.SR
    loud = (t >= LOUD_START) & (t < LOUD_END)
    wave_f = np.where(loud, 0.25, 0.02).astype(np.float32) * np.sin(2 * np.pi * 180 * t)
    return np.clip(wave_f, -1, 1)


def build_stream(folder):
    """Rolling transport-stream pieces, the same shape the recorder writes."""
    folder.mkdir(parents=True, exist_ok=True)
    rate = 48000
    t = np.arange(SECONDS * rate) / rate
    loud = (t >= LOUD_START) & (t < LOUD_END)
    programme = np.where(loud, 0.25, 0.02).astype(np.float32) * np.sin(2 * np.pi * 180 * t)
    mic = (0.08 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    write_wav(folder / "programme.wav", programme, rate)
    write_wav(folder / "mic.wav", mic, rate)
    # Fixed noise seed: the facecam edge must not depend on a fresh random draw.
    video = f"nullsrc=s=640x360:r=8:d={SECONDS},noise=all_seed=7:alls=26:allf=t,drawbox=x=0:y=325:w=640:h=5:color=white@0.35:t=fill"
    graph = "[0:v][1:v]overlay=0:0[base];[base][2:v]overlay=x='40+mod(t*42,460)':y=284[v]"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-f", "lavfi", "-i", video,
         "-f", "lavfi", "-i", f"color=c=0xDD9966:s=152x88:r=8:d={SECONDS}",
         "-f", "lavfi", "-i", f"color=c=0x40AAF0:s=84x32:r=8:d={SECONDS}",
         "-i", str(folder / "programme.wav"), "-i", str(folder / "mic.wav"),
         "-filter_complex", graph, "-map", "[v]", "-map", "3:a:0", "-map", "4:a:0",
         "-t", str(SECONDS), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-g", "8", "-threads", "2", "-c:a", "aac", "-ar", "48000", "-ac", "1",
         "-f", "segment", "-segment_time", "6", "-reset_timestamps", "1",
         "-segment_format", "mpegts", "-segment_list", "made.csv", "-segment_list_type", "csv",
         "p01_%05d.ts"],
        cwd=folder, check=True, timeout=180)
    rows, clock = [], 0.0
    for line in (folder / "made.csv").read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.count(",") < 2:
            continue
        name, start, end = line.split(",")[:3]
        dur = float(end) - float(start)
        if dur <= 0:
            continue
        rows.append((Path(name.strip()).name, float(start), float(end), clock, clock + dur))
        clock += dur
    (folder / "made.csv").unlink()
    (folder / "programme.wav").unlink()
    (folder / "mic.wav").unlink()
    return rows


def reveal(folder, rows, upto):
    lines = [f"{name},{start:.6f},{end:.6f}" for name, start, end, _a, b in rows if b <= upto + 0.05]
    target = folder / "p01.csv"
    temporary = folder / "p01.csv.tmp"
    temporary.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
    temporary.replace(target)


def caption_words(audio, on_progress=None):
    if audio is None or len(audio) < 1600:
        return []
    return [dict(word) for word in CAPTION]


def trigger_words(audio):
    heard["n"] += 1
    return []


def fake_see(prompt, image, timeout=None):
    reviews.append(prompt)
    if "Panels top to bottom" not in (prompt or ""):
        return "", 0, 0
    import json
    return json.dumps(decision_from(prompt)), 0, 0


def fake_buffer(url, json=None, **_kwargs):
    if "api.buffer.com" not in str(url):
        raise OSError(f"unexpected request to {url}")
    buffer_calls.append(json)
    query = json["query"]
    if query.lstrip().startswith("query"):
        channel = {"id": "gaming-channel", "service": "tiktok", "isLocked": False, "isDisconnected": False}
        return httpx.Response(200, json={"data": {"channel": channel}})
    draft_id = f"draft-{len(buffer_calls)}"
    return httpx.Response(200, json={"data": {"createPost": {
        "__typename": "PostActionSuccess", "post": {"id": draft_id, "status": "draft"}}}})


def fake_discord(path, payload):
    discord_sent.append((path, payload))
    return None


def tree_rss():
    """Resident memory of this process and every process it started, in KiB."""
    mine = {os.getpid()}
    changed = True
    while changed:
        changed = False
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            pid = int(name)
            if pid in mine:
                continue
            try:
                parent = int(Path(f"/proc/{pid}/stat").read_text().split()[3])
            except (OSError, IndexError, ValueError):
                continue
            if parent in mine:
                mine.add(pid)
                changed = True
    total = 0
    for pid in mine:
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
        except (OSError, IndexError, ValueError):
            continue
    return total


def folder_size(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


class Peaks:
    def __init__(self, folder):
        self.folder = folder
        self.rss = 0
        self.disk = 0
        self.stop = threading.Event()

    def __enter__(self):
        import resource
        self._resource = resource
        self.t0 = time.perf_counter()
        self.cpu0 = self._cpu()
        self.thread = threading.Thread(target=self._sample, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.stop.set()
        self.thread.join(2)
        self.wall = time.perf_counter() - self.t0
        self.cpu = self._cpu() - self.cpu0
        self.rss = max(self.rss, tree_rss())
        self.disk = max(self.disk, folder_size(self.folder))

    def _cpu(self):
        own = self._resource.getrusage(self._resource.RUSAGE_SELF)
        kids = self._resource.getrusage(self._resource.RUSAGE_CHILDREN)
        return own.ru_utime + own.ru_stime + kids.ru_utime + kids.ru_stime

    def _sample(self):
        while not self.stop.wait(0.4):
            self.rss = max(self.rss, tree_rss())
            self.disk = max(self.disk, folder_size(self.folder))


def _allowed(address):
    host = address[0] if isinstance(address, tuple) else str(address)
    return host in {"127.0.0.1", "::1", "localhost"} or host.startswith("/") or host.startswith("\x00")


def lufs(path):
    probe = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path),
         "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True, timeout=60)
    text = probe.stderr
    opening, closing = text.rfind("{"), text.rfind("}")
    import json
    stats = json.loads(text[opening:closing + 1])
    return float(stats["input_i"]), float(stats["input_tp"])


def state_of(job):
    return (
        f"spikes={getattr(job, 'spikes', '')} "
        f"candidates={[(c.get('signal'), c.get('state'), c.get('reason')) for c in job.get('candidates') or []]} "
        f"clips={[(c.get('id'), c.get('status'), c.get('error')) for c in job.get('clips') or []]} "
        f"error={job.get('error') or (job.get('ai') or {}).get('last_error')}"
    )


def test_pipeline():
    for fn in (discord_clips.enqueue, watchlist.on_clip_ready, posting.on_clip_ready):
        if fn not in jobs.on_clip_ready:
            jobs.on_clip_ready.append(fn)
    owner, _ = auth._create("pipeline@example.test", "Pipeline")
    with db.engine.begin() as cn:
        cn.execute(db.users.update().where(db.users.c.id == owner.id).values(is_admin=True))
    posted = []
    real_enqueue = posting.enqueue

    def spy_enqueue(*args, **kwargs):
        posted.append(args)
        return real_enqueue(*args, **kwargs)

    connect = socket.create_connection
    socket_connect = socket.socket.connect

    def guard_create(address, *args, **kwargs):
        if not _allowed(address):
            raise OSError(f"blocked connection to {address}")
        return connect(address, *args, **kwargs)

    def guard_connect(self, address):
        if not _allowed(address):
            raise OSError(f"blocked connection to {address}")
        return socket_connect(self, address)

    real_sleep = time.sleep

    def quick_sleep(seconds):
        real_sleep(0.01 if seconds > 0.05 else seconds)

    with ctx.as_user(owner.id), \
            patch.object(socket, "create_connection", guard_create), \
            patch.object(socket.socket, "connect", guard_connect), \
            patch.object(live.time, "sleep", quick_sleep), \
            patch.object(transcribe, "transcribe", side_effect=caption_words), \
            patch.object(transcribe, "transcribe_here", side_effect=trigger_words), \
            patch.object(transcribe, "model_ready", return_value=False), \
            patch.object(config, "QUIET_REVIEWS_PER_HOUR", 0), \
            patch.object(posting, "enqueue", spy_enqueue):
        accounts.save_settings({"watch_buffer": True})
        creator = creators.create({
            "name": "Synthetic", "channel": "https://www.twitch.tv/syntheticlab",
            "game": "gta6", "layout": "full_gameplay", "style": "hype", "captions": True,
            "min_len": MIN_LEN, "max_len": MAX_LEN, "min_score": 65, "min_gap_min": 0,
            "live_per_hour": 4, "auto_jump_pct": 60, "ai_only_on_spike": True,
            "game_mic_track": 2, "autopost": True, "buffer_min": 30,
        }, watchlist={"priority": "A", "order": 1})
        job = jobs.create(
            {"type": "live", "name": "Synthetic GTA", "url": "https://www.twitch.tv/syntheticlab"},
            {}, enqueue=False, creator=creator["id"], kind="live")
        job.update(status="live", stage="Recording", watch_broadcast="lab-broadcast",
                   title="GTA VI night race", uploader="Synthetic", game="gta6")
        jobs.save(job)
        session = live.Session(job, creator)
        session.part = 1
        pcm = programme_pcm()
        rows = build_stream(session.buf)
        check("the synthetic recording has picture, two audio tracks and a closed first segment",
              bool(rows) and rows[-1][4] >= SECONDS - 2 and (session.buf / rows[0][0]).is_file())
        if not rows:
            return
        session.watched = 0
        session.spike_notes = []
        original_watch = live.Session._watch_spikes

        def watch():
            before = session.spike
            original_watch(session)
            if session.spike is not before:
                session.spike_notes.append((len(session.db), None if session.spike is None else dict(session.spike), round(session.t_done, 1)))
            session.watched = len(session.db)

        session._watch_spikes = watch
        reveal(session.buf, rows, 0)
        bound = ctx.bind(session._analyze)
        worker = threading.Thread(target=bound, daemon=True, name="e2e-analyze")
        worker.start()
        try:
            for sec in range(SECONDS):
                chunk = pcm[sec * live.SR:(sec + 1) * live.SR]
                data_bytes = (chunk * 32767).astype(np.int16).tobytes()
                level = float(20 * np.log10(np.sqrt((chunk.astype(np.float32) ** 2).mean() + 1e-10)))
                with session.lock:
                    session.pending += data_bytes
                    session.samples += chunk.size
                    session.db.append(level)
                    if CHAT_START <= sec < CHAT_END:
                        for name in PEOPLE:
                            session.chat[sec] += 1
                            session.chat_total += 1
                            session.chat_users.setdefault(sec, set()).add(name)
                        session.chat_on = True
                reveal(session.buf, rows, sec + 1)
                deadline = time.monotonic() + 20
                while session.watched < sec + 1 and time.monotonic() < deadline:
                    real_sleep(0.01)
                if session.watched < sec + 1:
                    raise TimeoutError(f"the spike watcher never saw second {sec}")
        finally:
            reveal(session.buf, rows, 10**6)
            session.ended = True
        worker.join(90)
        if worker.is_alive():
            session.ended = True
            worker.join(30)
        detail = (state_of(job) + f" spikes={session.spikes} held={session.spike} last={session.last_spike} "
                  f"notes={session.spike_notes} verdicts={session.verdicts} pipeline={job.get('pipeline')} "
                  f"t_done={session.t_done:.1f}")
        entries = list(job.get("candidates") or [])
        check("the listener ran and stored no transcript",
              heard["n"] >= 1 and not (session.dir / "words.json").exists(), detail)
        check("loudness and chat each open one candidate",
              len(entries) == 2 and session.spikes == 2, detail)
        if len(entries) != 2:
            return
        loud = next((c for c in entries if "loudness" in c["signal"] and "chat" not in c["signal"]), None)
        chat = next((c for c in entries if "chat" in c["signal"] and "loudness" not in c["signal"]), None)
        check("the two signals stay separate", bool(loud) and bool(chat), detail)
        if not (loud and chat):
            return
        check("the loudness candidate sits on the loud seconds",
              LOUD_START - 3 <= loud["peak"] <= LOUD_END + 3, f"peak={loud['peak']}")
        check("the chat candidate sits on the chat burst",
              CHAT_START - 3 <= chat["peak"] <= CHAT_END + 3, f"peak={chat['peak']}")
        missing = job.get("pipeline", {}).get("candidate_missing_media", 0)
        refused = candidates.enqueue(
            job, creator, session.segments, loud["start"], loud["end"], loud["peak"], loud["signal"])
        check("the same moment is refused before a second review",
              refused is False and job.get("pipeline", {}).get("candidate_missing_media", 0) == missing
              and len(job["candidates"]) == 2)

        threading.Thread(target=jobs._live_worker, daemon=True, name="e2e-render").start()
        with patch.object(config, "ai_ready", return_value=True), \
                patch.object(config, "OUT_FPS", 8), \
                patch.object(ai, "see", side_effect=fake_see), \
                patch.object(discord_clips, "_WEBHOOK_PATH", FEEDS["clips"]), \
                patch.object(discord_clips, "_EVENT_PATHS", {"live": FEEDS["live"], "status": FEEDS["status"]}), \
                patch.object(buffer.httpx, "post", side_effect=fake_buffer):
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                candidates.run_round()
                clips = job.get("clips") or []
                if any(c.get("analysis") == "api_failed" for c in job.get("candidates") or []):
                    break
                if len(clips) >= 2 and all(c.get("status") in {"done", "held", "error"} for c in clips):
                    break
                real_sleep(0.2)
            clips = job.get("clips") or []
            detail = state_of(job)
            check("both moments render",
                  len(clips) == 2 and all(c.get("status") == "done" for c in clips), detail)
            if len(clips) != 2 or any(c.get("status") != "done" for c in clips):
                return
            by_candidate = {c.get("candidate"): c for c in clips}
            for entry, label, moment in ((loud, "loudness", loud["peak"]), (chat, "chat", chat["peak"])):
                clip = by_candidate.get(entry["id"])
                path = Path(job["dir"]) / "clips" / clip["file"]
                info = media.probe(path)
                recorded = media.recording_quality(path)
                span = clip["end"] - clip["start"]
                check(f"the {label} clip is the configured 9:16 frame",
                      (info["width"], info["height"]) == (config.OUT_W, config.OUT_H) == (1080, 1920))
                check(f"the {label} clip lasts inside the creator window",
                      MIN_LEN - 0.05 <= span <= MAX_LEN + 0.05 and abs(info["duration"] - span) <= 1.5,
                      f"span={span:.2f} file={info['duration']:.2f}")
                check(f"the {label} clip covers its detected moment",
                      clip["start"] <= moment <= clip["end"], f"{clip['start']}..{clip['end']} peak={moment}")
                check(f"the {label} clip has encoded sound",
                      recorded.get("audio_codec") == "aac" and recorded.get("audio_hz") == 48000)
                integrated, peak = lufs(path)
                check(f"the {label} clip is near -14 LUFS ({integrated:.2f}, peak {peak:.2f} dBTP)",
                      abs(integrated + 14) <= 1.5 and peak <= -1.0)
                ass = path.with_suffix(".ass").read_text(encoding="utf-8").casefold()
                check(f"the {label} clip burns the microphone captions",
                      clip.get("speech_source") == "isolated_mic" and "nice" in ass and "shot" in ass)
                check(f"the {label} clip keeps the gameplay layout and the facecam",
                      clip.get("layout") == render.FULL_GAMEPLAY and clip.get("facecam_checked") and clip.get("facecam"))
            check("the vision stand-in was asked once per event",
                  sum("Panels top to bottom" in prompt for prompt in reviews) == 2, f"calls={len(reviews)}")
            check("direct posting is not asked, even with autopost on",
                  posted == [] and not posting._posts and config.DRAFT_ONLY)

            before = len(buffer_calls)
            watchlist.export_round()
            mutations = [call for call in buffer_calls if "mutation" in call["query"]]
            check("each event becomes one Buffer draft and nothing is published",
                  len(mutations) == 2 and all(c.get("watch_export", {}).get("state") == "draft" for c in clips)
                  and all("saveToDraft: true" in call["query"] for call in mutations)
                  and all("#GTA6" in call["variables"]["text"] for call in mutations),
                  str([c.get("watch_export") for c in clips]))
            watchlist.export_round()
            check("asking again does not create a second draft",
                  len(buffer_calls) == before + 4 and len(mutations) == 2)
            with patch.object(discord_clips, "_post", side_effect=fake_discord):
                while discord_clips._send_next(FEEDS["clips"]):
                    pass
                while discord_clips._send_next(None, db.discord_events, FEEDS):
                    pass
            drafts = [payload for path, payload in discord_sent
                      if path == FEEDS["clips"] and "draft ready for review" in payload.get("content", "")]
            notices = [payload for path, payload in discord_sent if payload.get("embeds")]
            check("Discord hears about each draft on the stand-in webhook",
                  len(drafts) == 2 and len(notices) == 2
                  and {path for path, _payload in discord_sent} <= set(FEEDS.values()))

            # A published video must not start a download while this stream fills every slot.
            # It is still remembered, so it is not lost when it leaves the short list.
            # The list is a stand-in. Nothing is fetched from Twitch, YouTube or Kick.
            accounts.save_settings({"watch_recordings": 1})
            live.SESSIONS[job["id"]] = session
            session.ingesting = False
            session.finished = False
            session.user_stopped = False
            creators.update(creator["id"], {"auto_watch": True})
            older = vod._item("twitch", "old1", "Already there", "https://www.twitch.tv/videos/111111111",
                              time.time() - 10 * 86400, 90, "archive")
            newer = vod._item("twitch", "new1", "Just published", "https://www.twitch.tv/videos/222222222",
                              time.time() - 3600, 90, "archive")
            listed = {"n": 0}

            def fake_listing(_platform, _url, channel_id=""):
                listed["n"] += 1
                return "", ([older] if listed["n"] == 1 else [older, newer]), "", ""

            with patch.object(vod, "listing", side_effect=fake_listing):
                first = vod.scan([creators.get(creator["id"])])
                second = vod.scan([creators.get(creator["id"])])
            remembered = [row["key"] for row in vod._load_state()["queue"]]
            check("a live recording that fills the slots stops a published-video download",
                  vod.blocked_reason() == "recording" and not vod.may_run(),
                  vod.blocked_reason())
            check("the VOD scan does not queue a download while every slot is taken",
                  listed["n"] == 2 and first["queued"] == 0 and second["queued"] == 0
                  and second["reason"] == "recording"
                  and not any(item.get("watch_vod") for item in jobs.all_jobs()),
                  f"listed={listed['n']} first={first} second={second}")
            check("the new video stays remembered while the slots are full",
                  "twitch:new1" in remembered, str(remembered))
            live.SESSIONS.pop(job["id"], None)

            # The session cleanup has to finish before retention will touch the files.
            deadline = time.monotonic() + 20
            while session.job["id"] in live.SESSIONS and time.monotonic() < deadline:
                real_sleep(0.05)
            now = time.time()
            for clip in clips:
                folder = Path(job["dir"]) / "clips"
                for path in folder.glob(clip["id"] + "*"):
                    os.utime(path, (now - 1000 * 3600, now - 1000 * 3600))
            raw_names = [Path(clip["src"]).name for clip in clips]
            with patch.object(config, "CLIP_RETENTION_HOURS", 24), \
                    patch.object(config, "CLIP_HOLD_HOURS", 24 * 400), \
                    patch.object(config, "RAW_RETENTION_HOURS", 24), \
                    patch.object(config, "STORAGE_BUDGET_GB", 0):
                storage.sweep(now)
                kept = [Path(job["dir"]) / "clips" / clip["file"] for clip in clips]
                raws = [Path(job["dir"]) / "clips" / name for name in raw_names]
                check("retention drops the raw cut and keeps both drafts",
                      all(not path.exists() for path in raws) and all(path.exists() for path in kept)
                      and all(clip.get("raw_expired") for clip in clips))
                clips[0]["buffer_remote_status"] = "sent"
                storage.sweep(now)
                check("a sent draft follows the ordinary clock and the other draft stays",
                      not kept[0].exists() and clips[0].get("outputs_expired") and kept[1].exists()
                      and not clips[1].get("outputs_expired"))


def main():
    db.init()
    render.install_fonts()
    test_review_cut()
    if fails:
        return
    with Peaks(Path(data.name)) as peaks:
        try:
            test_pipeline()
        except Exception as exc:  # the resource line is still useful when the pipeline raises
            import traceback
            traceback.print_exc()
            check("the pipeline finishes", False, str(exc))
    print(
        f"PROBE wall_s={peaks.wall:.1f} cpu_s={peaks.cpu:.1f} "
        f"peak_rss_mib={peaks.rss / 1024:.0f} peak_disk_mib={peaks.disk / (1024 * 1024):.1f}",
        flush=True)


if __name__ == "__main__":
    try:
        main()
    finally:
        db.engine.dispose()
        data.cleanup()
    sys.exit(1 if fails else 0)
