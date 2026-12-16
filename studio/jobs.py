"""Job pipeline: get video -> audio -> transcript -> AI picks -> rendered clips. One heavy task at a time."""
import collections
import json
import os
import math
import queue
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import brain, config, creators, ctx, facecam, games, load, media, quality, reactions, render, roman, safe, speaker, transcribe, usage

class _FairQueue:
    """Whose video is next. Each person has their own line and the lines take turns, so someone who adds ten
    videos does not make everyone else wait behind all ten. Small tasks (re-making one clip) go first."""

    def __init__(self):
        self.cv = threading.Condition()
        self.quick = collections.deque()
        self.lines = {}                       # user -> their waiting videos, oldest first
        self.turn = collections.deque()       # users with something waiting, in the order they will be served
        self.epoch = 0                        # goes up whenever the line moves
        self._pos = (0.0, {})
        self.running = 0                      # videos being worked on right now
        self.last_start = 0.0
        self.held = False                     # videos are waiting only because the machine is near full

    def _room(self) -> bool:
        """Admit the first video if storage and memory allow it. Further workers also need CPU headroom."""
        if self.running == 0:
            if config.LOW_RESOURCE and (load.render_disk_full() or load.memory_low()):
                return False
            return True
        return self.running < config.JOB_WORKERS and time.time() - self.last_start > 6 and not load.busy()

    def _waiting_vod(self, item) -> bool:
        """A published video that should keep waiting while a live stream needs the machine."""
        if not item or item[0] != "job":
            return False
        job = _jobs.get(item[1])
        if not job or not job.get("watch_vod"):
            return False
        from . import vod
        if job.get("vod_bytes") and vod.room_for(job.get("vod_bytes")) != "ok":
            return True
        return not vod.may_run()

    def _admit(self) -> bool:
        """True when the user at the front has a video that may start.

        Published videos wait behind an ordinary video from the same person, and they
        wait entirely while a live recording needs the processor or the disk. The
        lines are only rearranged while this lock is held."""
        seen = 0
        limit = len(self.turn)
        while self.turn and seen < limit:
            user = self.turn[0]
            line = self.lines.get(user)
            if not line:
                self.turn.popleft()
                continue
            held = collections.deque()
            while line and self._waiting_vod(line[0]):
                held.append(line.popleft())
            if line:
                line.extend(held)
                return True
            self.lines[user] = held
            for item in held:
                job = _jobs.get(item[1])
                if job and job.get("stage") != _VOD_WAIT:
                    job["stage"] = _VOD_WAIT
                    ctx.bump(job.get("user"))
            self.turn.rotate(-1)
            seen += 1
        return False

    def done(self):
        with self.cv:
            self.running = max(0, self.running - 1)
            self.cv.notify_all()

    def put(self, item, user=None):
        with self.cv:
            if user is None:
                self.quick.append(item)
            else:
                if user not in self.lines:
                    self.lines[user] = collections.deque()
                    self.turn.append(user)
                self.lines[user].append(item)
            self.epoch += 1
            self.cv.notify()

    def get(self, quick_only=False):
        with self.cv:
            while True:
                if self.quick:
                    self.epoch += 1
                    return self.quick.popleft()
                if not quick_only and self.turn:
                    if not self._room():
                        if not self.held:
                            self.held = True
                            self.epoch += 1
                    elif self._admit():
                        if self.held:
                            self.held = False
                            self.epoch += 1
                        break
                    elif self.held:
                        # Room on the machine, but the waiting videos are published ones
                        # standing aside for a live stream. That is not a full queue.
                        self.held = False
                        self.epoch += 1
                elif self.held:
                    self.held = False
                    self.epoch += 1
                self.cv.wait(1.0)             # looked at again every second: the line moves the moment there is room
            self.epoch += 1
            self.held = False
            self.running += 1
            self.last_start = time.time()
            user = self.turn.popleft()
            item = self.lines[user].popleft()
            if self.lines[user]:
                self.turn.append(user)
            else:
                del self.lines[user]
            return item

    def ahead(self) -> dict:
        """job id -> how many videos will start before it. Worked out at most once a second."""
        with self.cv:
            if time.time() - self._pos[0] < 1:
                return self._pos[1]
            out, lines, order, n = {}, {u: list(q) for u, q in self.lines.items()}, list(self.turn), 0
            depth = 0
            while order:
                nxt = []
                for u in order:
                    if depth < len(lines[u]):
                        out[lines[u][depth][1]] = n
                        n += 1
                        if depth + 1 < len(lines[u]):
                            nxt.append(u)
                order, depth = nxt, depth + 1
            self._pos = (time.time(), out)
            return out


_VOD_WAIT = "Waiting while a live stream has the machine"
_q = _FairQueue()
_live_q: "queue.Queue" = queue.Queue(config.MAX_QUEUED_RENDERS)   # producers pause when live renders fall behind
_jobs: dict = {}
_by_user: dict = {}                       # user -> {job id: job}: listing one person's videos never scans everyone's
_lock = threading.RLock()
on_clip_ready: list = []   # callbacks (job, clip), run once when a clip first finishes

DEFAULTS = {"max_clips": 6, "min_len": 15, "max_len": 60, "style": "bounce", "layout": "auto", "quality": 720,
            "range_start": None, "range_end": None, "captions": True}


LIMITS = {"max_clips": (1, 20), "min_len": (5, 120), "max_len": (10, 180), "quality": (360, 1080)}


def clean_options(options) -> dict:
    """Only known settings, each inside its allowed range. Raises ValueError on nonsense."""
    out = {}
    for k, v in (options if isinstance(options, dict) else {}).items():
        if k == "captions":
            if not isinstance(v, bool):
                raise ValueError("Captions must be on or off.")
            out[k] = v
            continue
        if k not in DEFAULTS or v in ("", None):
            continue
        if k in LIMITS:
            lo, hi = LIMITS[k]
            v = max(lo, min(hi, int(float(v))))
        elif k == "style":
            v = v if v in render.STYLES else DEFAULTS["style"]
        elif k == "layout":
            v = v if v in render.LAYOUTS else "auto"
        else:                                    # range_start, range_end: seconds into the video
            v = float(v)
            if not math.isfinite(v) or v < 0:
                raise ValueError("That part of the video isn't valid.")
        out[k] = v
    if out.get("range_end") is not None and out["range_end"] <= out.get("range_start", 0):
        raise ValueError("The end of the chosen part must be after its start.")
    return out


def job_dir(jid) -> Path:
    return Path(_jobs[jid]["dir"])


HIDDEN = ("dir", "user", "source_path", "recover", "candidates", "recording_offsets", "recording_probe_part",
          "quiet_reviews", "vod_bytes")


def public(job) -> dict:
    """What the browser may see: no server paths, no owner id."""
    out = {k: v for k, v in job.items() if k not in HIDDEN}
    out["source"] = {k: v for k, v in job["source"].items() if k != "path"}
    out["clips"] = [{k: v for k, v in c.items() if k not in ("src", "fixed_words", "fixed_for")} for c in job["clips"]]
    if job.get("candidates"):
        out["candidates"] = [{k: entry[k] for k in ("id", "start", "end", "signal", "state", "reason", "due", "analysis", "review")
                              if k in entry} for entry in job["candidates"]]
    ai = job.get("ai") or {}
    out["ai"] = {"tokens": ai.get("tokens", 0), "note": ai.get("note", ""), "used": bool(ai.get("model"))}   # never the model, never raw errors
    if job.get("status") == "queued":
        n = _q.ahead().get(job["id"])
        if n:
            out["stage"] = (f"High demand right now: {n} video{'s' if n != 1 else ''} ahead of yours" if _q.held else
                            f"Waiting in line: {n} video{'s' if n != 1 else ''} ahead of yours")
        elif n == 0 and _q.held:
            out["stage"] = "High demand right now: yours is next"
    return out


def save(job):
    ctx.bump(job.get("user"))
    with _lock:
        d = Path(job["dir"])
        for _ in range(5):
            try:
                text = json.dumps(job, indent=1)
                break
            except RuntimeError:  # changed mid-dump by another thread
                time.sleep(0.05)
        else:
            return
        tmp = d / "job.json.tmp"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(d / "job.json")


def _set(job, **kw):
    with _lock:
        job.update(kw)
    save(job)


def _remap(path, folder: Path):
    """Paths saved before data moved into per-user folders (or on another machine): find the file by name."""
    if path and not Path(path).exists():
        cand = folder / Path(str(path).replace("\\", "/")).name
        if cand.exists():
            return str(cand)
    return path


def _load_file(f: Path, uid: str):
    try:
        job = json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    job.update(dir=str(f.parent), user=uid)
    job.setdefault("kind", "video")
    job.setdefault("creator", None)
    job.setdefault("options", {}).setdefault("captions", True)
    if job.get("source_path"):
        job["source_path"] = _remap(job["source_path"], f.parent)
    if job.get("source", {}).get("path"):
        job["source"]["path"] = _remap(job["source"]["path"], f.parent)
    if job.get("status") in ("queued", "running") and job.get("kind") != "live":
        # Picked up again as soon as the server is back (jobs.start), from the last finished part of the transcript.
        job.update(status="queued", stage="Picking up where it stopped", error=None, resume=True)
    if job.get("status") == "live":
        job.update(status="done", stage="Recording paused by a server update", was_live=True)
    buffered = job.get("kind") == "live" and any((f.parent / "buffer").glob("*.ts"))
    for c in job.get("clips", []):
        c.setdefault("captions", job["options"]["captions"])
        if c.get("src"):
            c["src"] = _remap(c["src"], f.parent / "clips")
        if c.get("status") in ("rendering", "queued"):
            if c.get("candidate") and any(entry["id"] == c["candidate"] and entry["state"] == "accepted"
                                          for entry in job.get("candidates", [])):
                c["status"] = "queued"
            elif buffered and not c.get("src"):
                c["status"] = "queued"  # the stream is still on disk: live.recover() finishes these
                job["recover"] = True
            elif job.get("resume"):
                c["status"] = "queued"  # the video is being picked up again: this clip is made then
            elif job.get("kind") == "live" and c.get("src") and Path(c["src"]).is_file():
                c["status"] = "queued"
                job.setdefault("remake", []).append(c["id"])
            elif job.get("kind") != "live" and ((f.parent / "words.json").is_file()
                                                or speaker.protected(job, c)):
                c["status"] = "queued"  # a single clip being re-made: jobs.start() makes it again
                job.setdefault("remake", []).append(c["id"])
            else:
                c.update(status="error", error="Interrupted by a restart. Open it and press Save and re-make.")
    _jobs[job["id"]] = job
    _by_user.setdefault(uid, {})[job["id"]] = job


def load_user(uid: str):
    d = config.USERS_DIR / uid
    for f in list((d / "jobs").glob("*/job.json")) + list((d / "creators").glob("*/*/*/job.json")):
        _load_file(f, uid)


def load_all():
    for d in config.USERS_DIR.iterdir():
        if d.is_dir():
            load_user(d.name)


def all_jobs() -> list:
    """Every user's jobs. Only for background work; never send this to a browser."""
    with _lock:
        return list(_jobs.values())


def list_jobs():
    u = ctx.uid()
    with _lock:
        return sorted((dict(j) for j in _by_user.get(u, {}).values()), key=lambda j: -j["created"])


def get(jid):
    """The job, only if it belongs to whoever this code is running for."""
    job = _jobs.get(jid)
    return job if job and job["user"] == ctx.uid() else None


def busy_count() -> int:
    u = ctx.uid()
    return sum(1 for j in list(_by_user.get(u, {}).values()) if j["kind"] == "video" and j["status"] in ("queued", "running"))


def waiting_total() -> int:
    return sum(1 for j in list(_jobs.values()) if j["kind"] == "video" and j["status"] == "queued")


def queue_epoch() -> int:
    return _q.epoch


def running_now() -> int:
    return _q.running


_JOB_EXTRA = {"watch_vod", "watch_channel", "watch_video", "title"}


def create(source: dict, options: dict, enqueue=True, creator=None, kind="video", extra=None) -> dict:
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:10]
    c = creators.get(creator) if creator else None
    if c:
        d = creators.root(c["id"]) / ("live" if kind == "live" else "videos") / jid
        base = {**DEFAULTS, **{k: c[k] for k in ("max_clips", "min_len", "max_len", "style", "layout", "captions")}}
        base["layout"] = creators.layout_preference(c)
    else:
        d, base, creator = config.user_dir(ctx.uid()) / "jobs" / jid, dict(DEFAULTS), None
    opts = {**base, **clean_options(options)}
    if c and c.get("watchlist"):
        opts["layout"] = render.choose_layout(opts["layout"], gaming=True)
    if opts["min_len"] >= opts["max_len"]:
        opts["min_len"] = max(5, opts["max_len"] - 5)
    job = {"id": jid, "user": ctx.uid(), "kind": kind, "creator": creator, "dir": str(d), "created": time.time(), "source": source,
           "options": opts, "status": "queued", "stage": "Waiting", "progress": 0.0,
           "title": source.get("name", ""), "uploader": "", "duration": 0, "clips": [], "error": None, "ai": {}}
    if c:
        job["game_mic_track"] = c.get("game_mic_track", 0)
    for key, value in (extra or {}).items():
        if key in _JOB_EXTRA and value:
            job[key] = value
    d.mkdir(parents=True)
    with _lock:
        _jobs[jid] = job
        _by_user.setdefault(job["user"], {})[jid] = job
    save(job)
    if enqueue:
        _q.put(("job", jid, None), user=job["user"])
    return job


def enqueue(job):
    save(job)
    _q.put(("job", job["id"], None), user=job["user"])


def submit(fn):
    """Run any heavy task (a render, a cleanup) on the single worker, in order."""
    _q.put(("fn", ctx.bind(fn), None))


def submit_live(fn):
    """Live-stream renders and cleanups: their own worker, so a long video can never hold them up."""
    _live_q.put(ctx.bind(fn))
    with _recording_render_lock:
        _recording_render_lock.notify()



def try_submit_live(fn):
    try:
        _live_q.put_nowait(ctx.bind(fn))
    except queue.Full:
        return False
    with _recording_render_lock:
        _recording_render_lock.notify()
    return True


# Clips found while recording wait here. The recorder never blocks on this line:
# a full render queue skips the moment and the stream keeps going.
_recording_renders = collections.deque()
_recording_render_lock = threading.Condition(threading.RLock())


def enqueue_recording_render(fn) -> bool:
    """Queue one live clip. False when four are already waiting, without making the recorder wait."""
    with _recording_render_lock:
        if len(_recording_renders) >= config.MAX_QUEUED_RENDERS:
            return False
        _recording_renders.append(ctx.bind(fn))
        _recording_render_lock.notify()
        return True


def live_waiting():
    with _recording_render_lock:
        extra = len(_recording_renders)
    return _live_q.qsize() + extra


def add_timing(job, stage, seconds):
    with _lock:
        stats = job.setdefault("pipeline", {})
        stats[stage + "_seconds"] = round(stats.get(stage + "_seconds", 0) + seconds, 2)
        stats[stage + "_runs"] = stats.get(stage + "_runs", 0) + 1


RATING_REASONS = ("boring", "wrong_moment", "bad_cut", "no_context", "wrong_captions", "bad_picture")


def rate_clip(job, cid, version, rating, reasons):
    if type(version) is not int or rating not in ("good", "bad") or not isinstance(reasons, list):
        raise ValueError("Choose a clip rating and optional reasons.")
    if len(reasons) > len(RATING_REASONS) or any(reason not in RATING_REASONS for reason in reasons):
        raise ValueError("Choose from the listed reasons.")
    if rating == "good" and reasons:
        raise ValueError("Reasons apply to a bad clip.")
    with _lock:
        clip = next((c for c in job["clips"] if c["id"] == cid), None)
        if not clip:
            raise LookupError("No such clip.")
        if clip.get("status") != "done" or clip.get("version") != version or clip.get("outputs_expired"):
            raise RuntimeError("The clip has changed or is no longer available.")
        ratings = clip.setdefault("ratings", {})
        ratings[str(version)] = {"rating": rating, "reasons": [code for code in RATING_REASONS if code in reasons],
                                 "at": round(time.time())}
        save(job)
        return ratings[str(version)]

def _next_live_task(live_q):
    """A clip from a recording goes first, then the other live work. One runs at a time."""
    with _recording_render_lock:
        while True:
            if _recording_renders:
                return _recording_renders.popleft()
            try:
                return live_q.get_nowait()
            except queue.Empty:
                _recording_render_lock.wait(timeout=0.5)


def _live_worker():
    live_q = _live_q
    while True:
        fn = _next_live_task(live_q)
        try:
            fn()
        except Exception:  # noqa: BLE001
            traceback.print_exc()


def delete(jid):
    with _lock:
        job = _jobs.pop(jid, None)
        if job:
            _by_user.get(job["user"], {}).pop(jid, None)
    if job:
        ctx.bump(job["user"])
        try:
            from . import buffer
            buffer.forget_download(job.get("user") or "", jid)
        finally:
            shutil.rmtree(job["dir"], ignore_errors=True)
    return bool(job)


class RenderQueueFull(ValueError):
    pass


def request_render(jid, cid, changes: dict):
    with _lock, _q.cv:
        if len(_q.quick) >= config.MAX_QUEUED_RENDERS:
            raise RenderQueueFull("The render queue is full. Try again when a clip finishes.")
        _request_render(jid, cid, changes)


def _request_render(jid, cid, changes):
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    if clip.get("raw_expired"):
        raise ValueError("This clip's raw recording has expired. You can still download the finished clip.")
    if clip.get("status") in ("queued", "rendering"):
        raise ValueError("This clip is already being made.")
    new = dict(clip)
    if "captions" in changes:
        new.update(clean_options({"captions": changes["captions"]}))
    for k in ("start", "end"):
        if k in changes:
            new[k] = round(float(changes[k]), 2)
    if "src_offset" in clip:  # live clip: can only move inside the saved piece of stream
        new["start"] = max(new["start"], clip["src_offset"])
        new["end"] = min(new["end"], clip["src_end"])
    if not (math.isfinite(new["start"]) and math.isfinite(new["end"])) or new["start"] < 0:
        raise ValueError("Those times aren't valid.")
    if not 3 <= new["end"] - new["start"] <= 180:
        raise ValueError("A clip can be 3 to 180 seconds long.")
    for k in ("hook", "title", "description", "style", "layout"):
        if k in changes:
            new[k] = str(changes[k])[:{"hook": 60, "title": 100, "description": 2000}.get(k, 20)]
    if new.get("style") not in render.STYLES:
        new["style"] = DEFAULTS["style"]
    if new.get("layout") not in render.LAYOUTS:
        new["layout"] = render.choose_layout(clip.get("layout"), speaker.protected(job, clip))
    clip.update(new, status="queued")
    save(job)
    _q.put(("clip", jid, cid))


def render_one(job, clip, words, *, verified_mic=False):
    d = Path(job["dir"])
    clip["status"] = "rendering"
    save(job)
    try:
        load.wait_for_disk()
        if not clip.get("src") and not job.get("source_path"):
            _piece_again(job, clip)
        off = clip.get("src_offset", 0.0)
        src = Path(clip["src"]) if clip.get("src") else Path(job["source_path"])
        if not clip.get("src"):
            clip["end"] = min(clip["end"], job["duration"])
        gameplay = speaker.protected(job, clip)
        source_issue = None
        render_options = {}
        clip.pop("trimmed_opening", None)
        if gameplay:
            clip["gameplay_source"] = True
            clip["audio_source"] = "programme"  # stream 0, the live mix; a mic track is for words only
            info = media.probe(src)
            width, height = info["width"], info["height"]
            old_crop = clip.get("version", 0) and not clip.get("quality")
            if clip.get("layout") in render.GAMEPLAY_LAYOUTS and (old_crop or not (clip.get("facecam") or clip.get("facecam_checked"))):
                clip.pop("facecam", None)
                box = _facecam(job, src)
                if box:
                    clip["facecam"] = box
                clip["facecam_checked"] = True
            if clip.get("layout") == render.FULL_GAMEPLAY:
                mask = render.gameplay_mask(clip.get("facecam"), width, height)
                source_issue = _prepare_gameplay(job, clip, src, off, strict=True, mask=mask)
                render_options["sar"] = info.get("sample_aspect", 1.0)
            else:
                source_issue = _prepare_gameplay(job, clip, src, off)
            if not clip.get("captions", True):
                words, clip["speech_source"] = [], "disabled"
            elif verified_mic and not clip.get("src"):
                clip["speech_source"] = "isolated_mic"
            else:
                started = time.monotonic()
                words, clip["speech_source"] = speaker.captions(job, clip, src, off)
                if clip["speech_source"] in ("isolated_mic", "attributed", "audible"):
                    add_timing(job, "transcribe", time.monotonic() - started)
            clip["hook"] = speaker.hook(clip)
            clip["highlight_words"] = []   # a visual description must not highlight words from the programme mix
        else:
            width, height = job["width"], job["height"]
        hook = clip.get("hook") or ""
        if not hook and clip.get("layout") == render.FULL_GAMEPLAY:
            hook = speaker.hook({"hook": clip.get("title")})
        local = dict(clip, start=clip["start"] - off, end=clip["end"] - off, hook=roman.to_roman(hook))
        if clip.get("speech_source") == "audible":
            local["style"] = "clean"
        near = _caption_words(job, clip, words, off) if clip.get("captions", True) else []
        caption_issue = None
        if clip.get("entertainment") and near:
            caption_issue = quality.caption_timing_issue(near, local["start"], local["end"])
            if caption_issue:
                near = []
        started = time.monotonic()
        try:
            out = render.render_clip(src, d / "clips", clip["id"], local, near, width, height, **render_options)
        finally:
            add_timing(job, "render", time.monotonic() - started)
        version = clip.get("version", 0) + 1
        if gameplay:
            clip["quality"] = quality.review(d / "clips" / out["file"], {**clip, **out}, version, gameplay=True,
                                             source_issue=source_issue or quality.gameplay_issue(src, clip, off))
            if caption_issue:
                clip["quality"]["issues"].append(caption_issue)
        clip.update(out, status="done", version=version, error=None)
        if clip.get("layout") != render.FULL_GAMEPLAY:
            clip.pop("gameplay_region", None)
            clip.pop("gameplay_mask", None)
        post = {k: clip[k] for k in ("title", "description", "hashtags", "hook", "start", "end", "score")}
        (d / "clips" / f"{clip['id']}.json").write_text(json.dumps(post, indent=1), encoding="utf-8")
        if clip.get("entertainment") and clip["quality"]["issues"]:
            clip.update(status="held", error=" ".join(clip["quality"]["issues"]))
        elif clip["version"] == 1 or (clip.get("entertainment") and not clip.get("ready_once")):
            if clip.get("entertainment"):
                clip["ready_once"] = True
            clip.setdefault("made_at", time.time())
            creators.log(job["creator"], f"Clip ready (score {clip['score']}): {clip['title'] or clip['hook']}")
            save(job)
            for fn in on_clip_ready:
                try:
                    fn(job, clip)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        elif job.get("watch_broadcast") or job.get("watch_vod"):
            from . import watchlist
            watchlist.on_clip_ready(job, clip)
    except Exception as e:  # noqa: BLE001
        clip.update(status="error", error=safe.friendly(e, 400))
        creators.log(job["creator"], f"Clip failed: {safe.friendly(e, 200)}")
    save(job)


def _prepare_gameplay(job, clip, src, offset, *, strict=False, mask=None):
    span = clip["end"] - clip["start"]
    options = {"strict": True, "mask": mask} if strict else {}
    advance = quality.opening(src, clip["start"] - offset, span, **options)
    if advance is None:
        return "No clear video was found at the start of the selected cut."
    if advance:
        cut = round(clip["start"] + advance, 2)
        if clip["end"] - cut < 3 or cut >= clip.get("peak_sec", clip["end"]):
            return "Clearing the black opening would remove the payoff or leave too little video."
        clip.update(start=cut, trimmed_opening=round(advance, 2))
    if clip.get("evidence") in ("audio_only", "chat") and config.ai_ready():
        peak = clip["peak_sec"]
        start, end = clip["start"], clip["end"]
        try:
            jpeg = facecam.frame_strip([(src, offset, end)], (max(start, peak - 4), peak, min(end - 0.25, peak + 4)))
            found, _ = brain.judge_gameplay(jpeg, start, end, job["title"], job.get("game"), config.LIVE_AI_TIMEOUT)
        except Exception:  # an optional visual check cannot make the local clip fail
            found = None
        if found:
            clip.update(found, evidence="visual")
    return None


def _caption_words(job, clip, words, off):
    span = [round(clip["start"], 2), round(clip["end"], 2), "en2"]      # "en2": captions made always-English
    isolated = speaker.protected(job, clip)
    if isolated and not words:
        clip.pop("fixed_for", None)
        clip.pop("fixed_words", None)
        return []
    if clip.get("speech_source") == "audible":
        span[2] = "audible-v1"
    elif clip.get("speech_source") == "attributed":
        span[2] = "voice-v1"
    elif isolated:
        span[2] = "isolated-mic-v1"
    if clip.get("fixed_for") == span and clip.get("fixed_words") and not any(
            roman.needs_roman(w.get("w", "")) for w in clip["fixed_words"]):
        raw = clip["fixed_words"]          # already tidied for this exact span: no second AI call
    else:
        raw = [w for w in words if clip["start"] - 1 <= w["s"] <= clip["end"] + 1]
        try:
            usage.set_context(job.get("creator"), job.get("title") or "")
            lang = job.get("lang") or ("the stream's language" if job.get("watch_broadcast") else "")
            raw = brain.english_captions(raw, lang, job.get("title") or "",
                                         youtube_english=None if isolated else lambda: _english_part(job, clip))
            clip.update(fixed_words=raw, fixed_for=span)
        except Exception:  # noqa: BLE001 - captions still render with the words as heard
            pass
    # the last word on it: whatever was said, nothing is drawn in Hindi or Urdu script
    return [dict(w, s=w["s"] - off, e=w["e"] - off) for w in roman.words(raw)]


CLIP_MINUTES = float(config.env("PEAKCUT_CLIP_MINUTES", "15"))     # the longest one clip may take to make


def _wait_for_clips(job, futures, began, workers):
    """Wait for a video's clips, but not for ever. A clip that hangs (a download that stalls, an encoder that
    freezes) used to keep the whole video "in progress", and no other clip could be re-made. Now it is marked as
    failed after CLIP_MINUTES and the video finishes with the clips that did work."""
    left, given_up = list(futures), 0
    late = "This clip took too long and was stopped. Open it and press Save and re-make to try again."
    while left:
        still = []
        for f, clip in left:
            if f.done():
                f.result()
                continue
            t = began.get(clip["id"])
            if (t and time.time() - t > CLIP_MINUTES * 60) or (not t and given_up >= workers):
                given_up += 1
                clip.update(status="error", error=late)
                creators.log(job["creator"], f"Clip stopped after {CLIP_MINUTES:g} minutes: {clip.get('title') or clip.get('hook') or clip['id']}")
                save(job)
                continue
            still.append((f, clip))
        left = still
        if left:
            time.sleep(1)


def _english_part(job, clip):
    """YouTube's English captions for just this clip, for a video in another language. Fetched once per video."""
    if (job.get("source") or {}).get("type") != "url":
        return None
    f = Path(job["dir"]) / "words_en.json"
    if f.is_file():
        en = json.loads(f.read_text(encoding="utf-8"))
    else:
        try:
            en = media.youtube_english_words(job["source"]["url"]) or []
        except Exception:  # noqa: BLE001 - YouTube often refuses its translations: the AI translates instead
            en = []
        f.write_text(json.dumps(en), encoding="utf-8")       # asked once per video, refused or not
    return [w for w in en if clip["start"] - 0.5 <= w["s"] <= clip["end"] + 0.5]


LONG_VIDEO = 40 * 60   # above this, fetch only the pieces that become clips
PAD = 8                # seconds kept either side of a fetched piece, so clips can be re-trimmed


def _piece_again(job, clip):
    """Remaking a clip whose own piece of the video was never fetched (its first try failed) and whose whole video
    is not here: fetch the piece now, cut exactly at the asked time, so no sound matching is needed."""
    src = job.get("source") or {}
    if src.get("type") != "url" or not src.get("url"):
        raise RuntimeError("The original video is no longer here, so this clip can't be made again. Add the video again.")
    d = Path(job["dir"])
    want = max(0.0, clip["start"] - PAD)
    until = clip["end"] + PAD if not job.get("duration") else min(job["duration"], clip["end"] + PAD)
    try:
        piece = media.download_section(src["url"], d / "clips", f"{clip['id']}.src", want, until,
                                       int(job["options"]["quality"]), exact=True, watch=bool(job.get("watch_vod")))
        meta = media.probe(piece)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Could not fetch this part of the video: {safe.friendly(e, 250)}") from e
    clip.update(src=str(piece), src_offset=round(want, 2), src_end=round(want + meta["duration"], 2))
    clip["end"] = min(clip["end"], clip["src_end"])
    job.setdefault("width", meta["width"])
    job.setdefault("height", meta["height"])


def _fetch_piece(job, clip, full_audio):
    """Long videos: download just this clip's stretch and pin down exactly where it starts."""
    d = Path(job["dir"])
    o = job["options"]
    try:
        want = max(0.0, clip["start"] - PAD)
        piece = media.download_section(job["source"]["url"], d / "clips", f"{clip['id']}.src", want,
                                       min(job["duration"], clip["end"] + PAD), int(o["quality"]),
                                       watch=bool(job.get("watch_vod")))
        wav = d / "clips" / f"{clip['id']}.wav"
        media.extract_audio(piece, wav)
        part = media.load_audio(wav)
        wav.unlink(missing_ok=True)
        meta = media.probe(piece)
        off = media.find_offset(full_audio, part, want)
        clip.update(src=str(piece), src_offset=round(off, 2), src_end=round(off + meta["duration"], 2))
        clip["start"], clip["end"] = max(clip["start"], clip["src_offset"]), min(clip["end"], clip["src_end"])
        job.setdefault("width", meta["width"])
        job.setdefault("height", meta["height"])
    except Exception as e:  # noqa: BLE001
        clip.update(status="error", error=f"Could not fetch this part of the video: {safe.friendly(e, 250)}")


BLOCK = 10 * 60         # long videos are transcribed and clipped one block at a time
PROGRESSIVE_FROM = 20 * 60


def _covers(words: list, start: float, end: float) -> bool:
    """Is a borrowed transcript good enough to find clips with? It has to reach the end of the part being clipped
    and have a normal amount of talking in it; otherwise our own model writes the transcript."""
    inside = [w for w in words if start <= w["s"] <= end]
    minutes = max(0.5, (end - start) / 60)
    return len(inside) >= 25 * minutes and inside[-1]["s"] >= start + 0.85 * (end - start)


def _facecam(job, path=None) -> list | None:
    """Where the webcam is in the source: once for the whole video, for every clip of it.

    Only a sure answer is used. A box that is a scoreboard drawn over the game would
    put a picture of a scoreboard in the corner of the clip. One frame is also shown to
    the AI, which tells a person from a game character better than any measurement can;
    what it says is measured again on the picture, so it cannot do any harm."""
    path = path or job.get("source_path")
    if not path or not Path(path).is_file():
        return None
    try:
        box = facecam.detect(path, ask=brain.look_for_facecam)
    except Exception:  # noqa: BLE001 - a missing facecam is not a failure
        return None
    if not box or box.get("conf") != "high":
        return None
    job["facecam"] = [box["x"], box["y"], box["w"], box["h"]]
    return job["facecam"]


def _vod_wait(job, fetch=None, *, force=False) -> bool:
    """Stop a published video so a live recording or the disk can use the machine. It is queued again."""
    if not job.get("watch_vod"):
        return False
    from . import vod
    if not force and vod.may_run():
        return False
    job["resume"] = True
    _set(job, status="queued", stage=_VOD_WAIT, error=None)
    with _q.cv:
        line = _q.lines.get(job["user"])
        queued = line and any(item[0] == "job" and item[1] == job["id"] for item in line)
    if not queued:
        _q.put(("job", job["id"], None), user=job["user"])
    if fetch is not None:
        fetch.shutdown(wait=False, cancel_futures=True)
    return True


def _vod_chat_marks(job, src, options):
    """Chat-replay marks for this video, or nothing when the replay is off, missing or unreadable.

    Loudness is already measured from the audio. This does not measure it again. A failure here
    does not stop the video: the moment picker continues on the signals it already had."""
    if not config.VOD_CHAT or (src or {}).get("type") != "url":
        return []
    try:
        from . import replay
        raw = None
        if job.get("creator"):
            try:
                raw = (creators.get(job["creator"]) or {}).get("auto_jump_pct")
            except Exception:  # noqa: BLE001 - a missing creator still leaves loudness working
                raw = None
        start = float((options or {}).get("range_start") or 0)
        end = float((options or {}).get("range_end") or 0)
        if not end:
            end = float(job.get("duration") or 0)
        return replay.moments(src.get("url") or "", pct=reactions.jump_fraction(raw), start=start, end=end)
    except Exception:  # noqa: BLE001 - chat replay must not stop the video
        return []


def _run_job(job):
    import math
    from concurrent.futures import ThreadPoolExecutor
    if _vod_wait(job):
        return
    d = Path(job["dir"])
    o = job["options"]
    src = job["source"]
    # Which game this is: what the creator set, or what the title says. It decides the extra rules the AI
    # reads and the tags every post carries.
    game = job.get("game") or ""
    if not game and job.get("creator"):
        try:
            game = (creators.get(job["creator"]) or {}).get("game") or ""
        except Exception:  # noqa: BLE001
            game = ""
    if not game:
        game = games.detect(job["title"], src.get("name"))[0] or ""
    if game and job.get("game") != game:
        job["game"] = game
    t0 = time.time()
    notes = []
    face = False       # where the webcam is in the source, found once; False means not looked for yet
    usage.set_context(job["creator"], job["title"] or src.get("name"))
    resuming = bool(job.pop("resume", False))
    if resuming:   # after a restart: keep the transcript parts, clips and AI answers already made, and carry on
        _set(job, status="running", stage="Picking up where it stopped", error=None)
    else:
        _set(job, status="running", stage="Getting the audio", progress=0.03, error=None, clips=[], ai={}, done_blocks=0)
    fetch = ThreadPoolExecutor(1)
    video = None
    if src["type"] == "url":
        # A live stream that started while this was waiting gets the machine before the download.
        if _vod_wait(job, fetch):
            return
        meta = media.info(src["url"])
        if meta["kind"] != "video":
            raise RuntimeError("That link is a channel or playlist, not a single video. Paste the link of one video.")
        if job.get("watch_vod"):
            from . import vod
            if vod.length_blocked(meta["duration"]):
                fetch.shutdown(wait=False)
                raise RuntimeError("That video's length is unknown or over the hour limit, so it was not downloaded.")
            fit = vod.room_for(meta.get("bytes") or 0)
            if fit == "never":
                fetch.shutdown(wait=False)
                raise RuntimeError("That video is larger than the folder budget, so it was not downloaded.")
            if fit == "wait":
                job["vod_bytes"] = int(meta["bytes"])
                _vod_wait(job, fetch, force=True)
                return
        if ((o["range_end"] or meta["duration"]) - (o["range_start"] or 0)) > config.MAX_VIDEO_HOURS * 3600:
            fetch.shutdown(wait=False)
            raise RuntimeError(f"That is longer than {config.MAX_VIDEO_HOURS:g} hours. Choose a shorter part of it under Options.")
        if meta["is_live"]:
            fetch.shutdown(wait=False)
            raise RuntimeError("This link is a live stream, so it would never finish downloading. Open the creator, "
                               "put this link under Setup, and press Start recording instead.")
        _set(job, title=meta["title"], uploader=meta["uploader"], duration=meta["duration"])
        if not game:
            game = games.detect(meta["title"])[0] or ""
            if game:
                job["game"] = game
        if not job.get("thumb") and media.save_thumb(d, url=src["url"]):
            _set(job, thumb=True)
        usage.set_context(job["creator"], meta["title"])
        span = (o["range_end"] or meta["duration"]) - (o["range_start"] or 0)
        pieces = span > LONG_VIDEO or meta["duration"] <= 0
        if _vod_wait(job, fetch):
            return
        watch = bool(job.get("watch_vod"))
        try:
            if not pieces:  # shorter video: fetch all of it in the background while the audio is worked on
                video = fetch.submit(media.download, src["url"], d, int(o["quality"]), watch=watch)
            audio_file = media.download_audio(src["url"], d, lambda p: _set(job, progress=0.03 + 0.1 * p), watch=watch)
        except media.DownloadStopped:
            if meta.get("bytes"):
                job["vod_bytes"] = int(meta["bytes"])
            _vod_wait(job, fetch, force=True)
            return
    else:
        pieces, audio_file = False, Path(src["path"])
        info = media.probe(audio_file)
        if info["duration"] > config.MAX_VIDEO_HOURS * 3600:
            raise RuntimeError(f"That video is longer than {config.MAX_VIDEO_HOURS:g} hours, which is the limit.")
        _set(job, source_path=str(audio_file), width=info["width"], height=info["height"], duration=info["duration"])
        if not job.get("thumb") and media.save_thumb(d, video=audio_file):
            _set(job, thumb=True)
    gameplay = speaker.protected(job, o)
    o["layout"] = render.choose_layout(o["layout"], gaming=gameplay)
    mic = speaker.declared_track(job.get("game_mic_track")) if gameplay and src["type"] == "file" else None
    wav = d / "audio.wav"
    try:
        if mic:
            try:
                media.extract_audio(audio_file, wav, track=mic)
            except RuntimeError:
                mic = None
        if not mic:
            media.extract_audio(audio_file, wav)
        audio = media.load_audio(wav)
    finally:
        wav.unlink(missing_ok=True)
        if src["type"] == "url":
            audio_file.unlink(missing_ok=True)
    speech = not gameplay or bool(mic)
    transcript = d / (f"mic-{mic}-words.json" if mic else "words.json")
    if speech and not transcribe.model_ready() and not transcribe.REMOTE:
        from . import fetch_model
        _set(job, stage="Getting the speech model (one time, about 480 MB)")
        fetch_model.ensure()
    if not job["duration"]:
        job["duration"] = len(audio) / 16000
    lo = int((o["range_start"] or 0) * 16000)
    hi = min(len(audio), int(o["range_end"] * 16000)) if o["range_end"] else len(audio)
    span = (hi - lo) / 16000
    db = media.loudness_per_second(audio[lo:hi])
    from . import replay
    chat_marks = _vod_chat_marks(job, src, o)

    vlock, vstate = threading.Lock(), {}

    def whole_video():
        """Wait for the background download once; retry it, or give up and use pieces."""
        with vlock:
            if "path" not in vstate:
                path = None
                try:
                    path = video.result()
                except media.DownloadStopped:
                    raise
                except Exception as e:  # noqa: BLE001 - sites sometimes refuse a download
                    notes.append(f"Video download refused once ({str(e)[-80:]}), retrying")
                    try:
                        path = media.download(src["url"], d, int(o["quality"]), watch=bool(job.get("watch_vod")))
                    except media.DownloadStopped:
                        raise
                    except Exception as e2:  # noqa: BLE001
                        notes.append(f"Whole-video download failed ({str(e2)[-80:]}), fetching clip parts instead")
                if path:
                    info = media.probe(path)
                    job.update(source_path=str(path), width=info["width"], height=info["height"])
                vstate["path"] = path
            return vstate["path"]

    exact = {}      # clip id -> (from, to, words): our own model's words for just that clip

    began = {}      # clip id -> when work on it started

    def make(clip, words_now):
        load.wait_for_disk()
        began[clip["id"]] = time.time()
        if src["type"] == "url" and (pieces or not whole_video()):
            _fetch_piece(job, clip, audio)
        if clip["status"] != "error" and clip.get("captions", True) and yt and yt[1].lower().startswith("en"):
            # The clip was found with YouTube's transcript. What is shown on screen comes from our own model,
            # run on just this clip: full punctuation, nothing blanked out, timings to the word.
            a0, b0 = max(lo, int((clip["start"] - 1.5) * 16000)), min(hi, int((clip["end"] + 1.5) * 16000))
            try:
                tw = [dict(w, s=round(w["s"] + a0 / 16000, 2), e=round(w["e"] + a0 / 16000, 2)) for w in transcribe.transcribe(audio[a0:b0])]
            except Exception:  # noqa: BLE001 - the clip is still made, with YouTube's words
                tw = []
            if len(tw) >= 3:
                exact[clip["id"]] = (a0 / 16000, b0 / 16000, tw)
                words_now = tw
        if clip["status"] != "error":
            render_one(job, clip, words_now, verified_mic=bool(mic))

    cpus = os.cpu_count() or 4
    renders = None if config.LOW_RESOURCE else ThreadPoolExecutor(2 if cpus < 8 else min(6, cpus // 6))
    futures = []

    def make_clip(clip):
        if renders is None:
            make(clip, words)
        else:
            futures.append((renders.submit(ctx.bind(make), clip, list(words)), clip))

    step = BLOCK * 16000 if span > PROGRESSIVE_FROM else hi - lo
    blocks = [(x, min(hi, x + step)) for x in range(lo, hi, step)] or [(lo, hi)]
    words, tokens, model = [], 0, None
    done_blocks = 0
    yt = None
    if not gameplay and src["type"] == "url" and config.YT_TRANSCRIPT and media.is_youtube(src["url"]):
        try:
            yt = media.youtube_words(src["url"])
        except Exception:  # noqa: BLE001 - no transcript to borrow: ours is written as usual
            yt = None
        if yt and not _covers(yt[0], lo / 16000, hi / 16000):
            yt = None
        job["transcript_from"] = "youtube" if yt else "own"
        job["lang"] = yt[1] if yt else ""          # the language spoken, when YouTube says (decides the captions)
    if resuming:
        try:
            words = json.loads(transcript.read_text(encoding="utf-8")) if speech else []
        except (OSError, ValueError):
            words = []
        done_blocks = min(int(job.get("done_blocks", 0)), len(blocks)) if words or not speech else 0
        tokens, model = int((job.get("ai") or {}).get("tokens", 0)), (job.get("ai") or {}).get("model")
        if done_blocks < len(blocks):     # words past the last finished part are transcribed again
            cut = blocks[done_blocks][0] / 16000
            words = [w for w in words if w["s"] < cut]
        if _vod_wait(job, fetch):
            return
        for c in job["clips"]:            # clips found before the restart that were not finished yet
            if c.get("status") not in ("done", "error"):
                c["status"] = "queued"
                make_clip(c)
        save(job)
    if _vod_wait(job, fetch):
        return
    # The transcript of the next part is written while the AI is still reading this one (the AI is a wait on the
    # network, the transcript is work on this machine), so neither waits for the other.
    ahead = ThreadPoolExecutor(2, thread_name_prefix="ahead")
    heard, now_on = {}, [done_blocks]

    def hear(i):
        if i < len(blocks) and i >= done_blocks and i not in heard:
            a_, b_ = blocks[i]
            last = [0.0]

            def tp(p, i=i, a_=a_, b_=b_):
                if now_on[0] == i and p - last[0] > 0.05:      # only the part being shown moves the bar
                    last[0] = p
                    _set(job, progress=max(job["progress"], 0.14 + 0.78 * ((a_ - lo) + p * (b_ - a_)) / max(1, hi - lo)))
            heard[i] = ahead.submit(ctx.bind(transcribe.transcribe), audio[a_:b_], tp)

    # The ad breaks and static screens of the whole video, found once. It reads the video end to end,
    # so it is done here rather than for each clip, and only when asked for.
    statics = quality.static_ranges(job.get("source_path") or "") if config.SKIP_STATIC else []
    for bi, (a, b) in enumerate(blocks):
        if bi < done_blocks:
            continue                      # transcribed and checked by the AI before the restart
        if _vod_wait(job, fetch):
            ahead.shutdown(wait=False)
            return
        shift = a / 16000
        where = f" (minute {round((a - lo) / 16000 / 60)} of {round(span / 60)})" if len(blocks) > 1 else ""
        if not speech:
            _set(job, stage="Checking gameplay audio levels" + where)
            bw = []
        elif yt:
            _set(job, stage="Reading the transcript" + where)
            bw = [dict(w, s=round(w["s"] - shift, 2), e=round(w["e"] - shift, 2)) for w in yt[0] if a / 16000 <= w["s"] < b / 16000]
        else:
            _set(job, stage="Writing the transcript" + where)
            now_on[0] = bi
            hear(bi)
            if not config.LOW_RESOURCE:
                hear(bi + 1)
            bw = heard.pop(bi).result()
        _set(job, progress=max(job["progress"], 0.14 + 0.78 * (b - lo) / max(1, hi - lo)))
        words += [dict(w, s=round(w["s"] + shift, 2), e=round(w["e"] + shift, 2)) for w in bw]
        if speech:
            transcript.write_text(json.dumps(words), encoding="utf-8")
        _set(job, stage="Finding the best moments" + where, word_count=len(words))
        left = int(o["max_clips"]) - len(job["clips"])
        if left <= 0 or (not gameplay and len(bw) < 8):
            job["done_blocks"] = bi + 1
            save(job)
            continue
        quota = max(1, math.ceil(left / (len(blocks) - bi)))
        s0 = int((a - lo) / 16000)
        length = (b - a) / 16000
        levels = db[s0: s0 + int(length) + 1]
        block_marks = replay.for_block(chat_marks, shift, length)
        if gameplay and len(bw) < 8:
            found = brain.gameplay_candidates(levels, length, quota, int(o["min_len"]), int(o["max_len"]), block_marks)
            ai = {"note": "Mixed gameplay audio is used only to locate peaks for visual review."} if not speech else {}
        else:
            found, ai = brain.find_clips(bw, levels, length, job["title"], job["uploader"], quota,
                                         int(o["min_len"]), int(o["max_len"]), notes.append, game=game,
                                         chat_marks=block_marks)
        tokens += ai.get("tokens", 0)
        model = ai.get("model") or model
        if ai.get("note"):
            notes.append(ai["note"])
        if found and statics:
            # A commercial or a "be right back" slate is not a clip. Any clip that sits mostly inside one
            # is dropped.
            keep = []
            for c in found:
                a_s, b_s = c["start"] + shift, c["end"] + shift
                inside = quality.static_overlap(a_s, b_s, statics)
                if inside > 0.5 * max(1.0, b_s - a_s):
                    notes.append(f"A clip from {round(a_s)}s was left out: it sat in an ad break or a static screen.")
                else:
                    keep.append(c)
            found = keep
        block_clips = []
        for c in found:
            c.update(id=f"clip{len(job['clips']) + 1:02d}", start=round(c["start"] + shift, 2),
                     end=round(c["end"] + shift, 2), style=o["style"], layout=o["layout"],
                     captions=o.get("captions", True), status="queued", version=0)
            if "peak_sec" in c:
                c["peak_sec"] = round(c["peak_sec"] + shift, 2)
            if mic:
                c.setdefault("evidence", "isolated_mic")
            # Only the gameplay layout uses a webcam, so it is only looked for then, and only once: a
            # stream with no webcam is not looked for again on every clip of it.
            if o["layout"] in render.GAMEPLAY_LAYOUTS and face is False:
                face = _facecam(job)
            if face:
                c["facecam"] = face
            if o["layout"] in render.GAMEPLAY_LAYOUTS and face is not False:
                c["facecam_checked"] = True
            job["clips"].append(c)
            block_clips.append(c)
        job["ai"] = {"model": model, "tokens": tokens, "note": "", "log": notes[-5:]}
        job["done_blocks"] = bi + 1       # a restart from here on carries on with the next part
        save(job)
        for c in block_clips:
            if _vod_wait(job, fetch):
                ahead.shutdown(wait=False)
                return
            make_clip(c)
    if futures:
        _set(job, stage="Finishing the clips", progress=max(job["progress"], 0.92))
        _wait_for_clips(job, futures, began, renders._max_workers)
    if exact:           # keep our own words for the clips in the saved transcript, so editing a clip later uses them
        for a_s, b_s, tw in exact.values():
            words = [w for w in words if not a_s <= w["s"] < b_s] + tw
        words.sort(key=lambda w: w["s"])
        transcript.write_text(json.dumps(words), encoding="utf-8")
    if renders is not None:
        renders.shutdown(wait=False)
    ahead.shutdown(wait=False)
    fetch.shutdown(wait=False)
    del audio
    clips = job["clips"]
    if clips and not model and any("chat replay" in (item or "") for item in notes):
        summary = "The AI was unavailable, so clips were picked by loudness and chat replay."
    elif clips and not model:
        summary = "The AI was unavailable, so clips were picked by loudness only."
    else:
        summary = ""
    job["ai"] = {"model": model, "tokens": tokens, "log": notes[-5:], "note": summary}
    stage = "Done" if clips else "Done, but nothing clip-worthy was found"
    _set(job, status="done", stage=stage, progress=1.0, took=round(time.time() - t0))
    try:
        from . import notices
        name = job.get("title") or job["source"].get("name") or "your video"
        notices.add(job.get("user"), "clips", f"{len(clips)} clip{'s' if len(clips) != 1 else ''} ready" if clips else "Nothing clip-worthy found",
                    name, f"/app/creators/{job['creator']}" if job.get("creator") else "/app/videos")
    except Exception:  # noqa: BLE001
        pass
    creators.log(job["creator"], f"Video finished with {len(clips)} clips in {round(time.time() - t0)}s: {job['title']}")


def _worker(quick_only=False):
    while True:
        kind, a, cid = _q.get(quick_only)
        if kind == "fn":
            try:
                a()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            continue
        job = _jobs.get(a)
        if not job:
            if kind == "job":
                _q.done()
            continue
        token = ctx._uid.set(job["user"])  # everything this job does runs as its owner
        try:
            if kind == "job":
                try:
                    _run_job(job)
                except media.DownloadStopped:
                    _vod_wait(job, force=True)
                    continue
            else:
                clip = next(c for c in job["clips"] if c["id"] == cid)
                words = []
                transcript = Path(job["dir"]) / "words.json"
                if clip.get("captions", True) and not speaker.protected(job, clip) and transcript.is_file():
                    words = json.loads(transcript.read_text(encoding="utf-8"))
                render_one(job, clip, words)
        except Exception as e:  # noqa: BLE001
            (Path(job["dir"]) / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
            if kind == "job":
                for c in job["clips"]:
                    if c.get("status") in ("queued", "rendering"):
                        c.update(status="error", error="The video stopped before this clip was made.")
                _set(job, status="error", error=safe.friendly(e), stage="Stopped")
                creators.log(job["creator"], f"Video failed: {safe.friendly(e)[:200]}")
        finally:
            ctx._uid.reset(token)
            if kind == "job":
                _q.done()


def _pick_up_after_restart():
    """Videos and single clips that were being made when the server stopped: queued again, oldest first."""
    waiting = sorted((j for j in all_jobs() if j.get("status") == "queued" and j.get("resume")), key=lambda j: j["created"])
    for j in waiting:
        _q.put(("job", j["id"], None), user=j["user"])
    for j in all_jobs():
        for cid in j.pop("remake", []):
            _q.put(("clip", j["id"], cid))
        if j.get("status") == "done":
            save(j)


def start():
    load.start()
    load_all()
    _pick_up_after_restart()
    for _ in range(max(1, config.JOB_WORKERS)):
        threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_worker, args=(True,), daemon=True).start()   # re-making a single clip never waits behind whole videos
    threading.Thread(target=_live_worker, daemon=True).start()
