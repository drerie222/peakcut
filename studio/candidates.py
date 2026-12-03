"""A small durable queue of gameplay moments awaiting visual review or rendering."""
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import ai_limits, brain, config, ctx, entertainment, facecam, jobs, load, usage

_lock = threading.RLock()
_budget_lock = threading.Lock()
_running = set()
_SEGMENT = re.compile(r"p\d+_\d+\.ts")
_PENDING = {"waiting", "accepted", "failed"}
_MAX_HISTORY = 40
# Mean luma change between sampled frames. Frozen, black and menu frames sit under this.
# Quiet play still moves, so it can be sent on. This check spends no AI call.
QUIET_MOTION = 1.5
_QUIET_WAIT = 120  # a missed quiet moment is not worth holding the queue longer than this


def sample_times(start, end):
    """Five moments spread through a quiet window, on the stream clock."""
    span = end - start
    return [round(start + span * frac, 1) for frac in (0.08, 0.30, 0.52, 0.74, 0.92)]


def _quiet_jobs(job):
    """A restarted recording of the same broadcast shares one hourly quiet-review budget."""
    broadcast = job.get("watch_broadcast")
    if not broadcast:
        return [job]
    return [other for other in jobs.all_jobs()
            if other.get("user") == job.get("user") and other.get("watch_broadcast") == broadcast]


def quiet_recent(job, now=None):
    now = time.time() if now is None else now
    return sorted(at for record in _quiet_jobs(job) for at in record.get("quiet_reviews", []) if at > now - 3600)


def quiet_room(job, now=None):
    """True when another quiet-scene vision call is still inside this stream's hourly cap."""
    limit = config.QUIET_REVIEWS_PER_HOUR
    if limit <= 0:
        return False
    return len(quiet_recent(job, now)) < limit


def quiet_resume_at(job, now=None):
    """When the next quiet review may be tried. 0 means one can be tried now."""
    now = time.time() if now is None else now
    limit = config.QUIET_REVIEWS_PER_HOUR
    if limit <= 0:
        return now + 3600
    times = quiet_recent(job, now)
    if len(times) < limit:
        return 0
    return times[-limit] + 3600


def charge_quiet(job, now=None):
    """Count one quiet-scene vision attempt. False when the hourly cap is already used up."""
    now = time.time() if now is None else now
    with _budget_lock:
        if not quiet_room(job, now):
            return False
        job["quiet_reviews"] = [at for at in job.get("quiet_reviews", []) if at > now - 3600] + [now]
        stats = job.setdefault("pipeline", {})
        stats["quiet_reviews"] = stats.get("quiet_reviews", 0) + 1
        jobs.save(job)
        return True


def _folder(job, entry):
    return Path(job["dir"]) / "candidates" / entry["id"]


def _segments(job, entry):
    folder = _folder(job, entry)
    return [(folder / name, a, b) for name, a, b in entry["segments"] if _SEGMENT.fullmatch(name)]


def _finish(job, entry, state, reason):
    entry.update(state=state, reason=reason)
    jobs.save(job)
    if state not in _PENDING:
        shutil.rmtree(_folder(job, entry), ignore_errors=True)


def enqueue(job, settings, segments, start, end, peak, signal, *, quiet=False, context=None):
    """Keep hard links before the recorder advances its rolling buffer."""
    with _lock:
        history = job.setdefault("candidates", [])
        if brain._overlaps(start, end, job["clips"] + [c for c in history
                           if c["state"] in _PENDING | {"rendered"} or c.get("reviewed")]):
            return False
        pending = sum(c["state"] in _PENDING for j in jobs.all_jobs() for c in j.get("candidates", []))
        quiet_pending = sum(1 for c in history if c.get("quiet") and c["state"] in _PENDING)
        # Leave room for a loudness or chat jump, and keep only one quiet window at a time.
        if (load.disk_full() or pending >= config.LIVE_CANDIDATES
                or (quiet and (quiet_pending >= 1 or pending >= max(1, config.LIVE_CANDIDATES - 1)))):
            stats = job.setdefault("pipeline", {})
            stats["candidate_overload"] = stats.get("candidate_overload", 0) + 1
            return False
        bounds = [(p, a, b) for p, a, b in segments if b > start - 8 and a < end + 8
                  and _SEGMENT.fullmatch(p.name)]
        if (not bounds or bounds[0][1] > start + 2 or bounds[-1][2] < end - 1
                or any(nxt[1] - prev[2] > 1 for prev, nxt in zip(bounds, bounds[1:]))):
            stats = job.setdefault("pipeline", {})
            stats["candidate_missing_media"] = stats.get("candidate_missing_media", 0) + 1
            return False
        now = time.time()
        entry = dict(id=uuid.uuid4().hex[:16], start=start, end=end, peak=peak, signal=signal,
                     created=now, due=now, state="waiting", attempts=0, min_score=settings["min_score"],
                     min_gap=settings["min_gap_min"] * 60, per_hour=settings["live_per_hour"],
                     layout=settings["layout"], style=settings["style"], segments=[])
        if quiet:
            entry.update(quiet=True, analysis="not_called", min_len=settings["min_len"], max_len=settings["max_len"])
        if context is not None:
            entry.update(review_context=context, analysis="not_called", min_len=settings["min_len"], max_len=settings["max_len"])
        folder = _folder(job, entry)
        try:
            folder.mkdir(parents=True)
            for path, a, b in bounds:
                os.link(path, folder / path.name)
                entry["segments"].append((path.name, a, b))
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)
            stats = job.setdefault("pipeline", {})
            stats["candidate_missing_media"] = stats.get("candidate_missing_media", 0) + 1
            return False
        history.append(entry)
        finished = [c for c in history if c["state"] not in _PENDING]
        for old in finished[:-_MAX_HISTORY]:
            history.remove(old)
        jobs.save(job)
        return True


def _render(job, entry, clip):
    from . import creators, live
    try:
        session = live.Session(job, creators.get(job["creator"]) or creators.DEFAULTS)
        session.ended = True
        session.segments = _segments(job, entry)
        if clip.get("src") and Path(clip["src"]).is_file():
            jobs.render_one(job, clip, [])
        else:
            session._render(clip)
    except Exception:
        clip.update(status="error", error="The saved highlight could not be rendered.")
    finally:
        with _lock:
            _running.discard(entry["id"])
            done = clip.get("status") == "done"
            if clip.get("status") == "held":
                _finish(job, entry, "held", clip["error"])
            else:
                _finish(job, entry, "rendered" if done else "failed",
                        entry.get("reason", "") if done else "Rendering failed. Retry this highlight.")


def _dispatch(job, entry, clip):
    if entry["id"] not in _running:
        _running.add(entry["id"])
        if not jobs.try_submit_live(lambda: _render(job, entry, clip)):
            _running.discard(entry["id"])


def _quiet_drop(job, entry, analysis, reason):
    entry["analysis"] = analysis
    _finish(job, entry, "rejected", reason)


def _quiet_defer(job, entry, exc):
    """A short provider pause can be retried once. A long one is dropped so the queue does not sit for hours."""
    with _lock:
        entry["attempts"] += 1
        wait = exc.retry_at - time.time()
        if wait > _QUIET_WAIT or entry["attempts"] >= 2:
            _quiet_drop(job, entry, "skipped_busy",
                        "The quiet review was dropped because the AI service asked for a long wait.")
            return
        entry.update(due=max(time.time() + 5, exc.retry_at), analysis="api_failed", wait_reason=exc.reason,
                     reason="The AI service was busy. One short retry is scheduled.")
        jobs.save(job)


def _quiet_fail(job, entry):
    with _lock:
        entry["attempts"] += 1
        if entry["attempts"] >= 2:
            _quiet_drop(job, entry, "api_failed", "The quiet review was dropped after the AI service failed.")
            return
        entry.update(due=time.time() + 30, analysis="api_failed", wait_reason="",
                     reason="The AI service did not answer. One retry is scheduled.")
        jobs.save(job)


def _review_quiet(job, entry):
    """Show one quiet window to the vision model, or drop it without waiting out the hour."""
    start, end = entry["start"], entry["end"]
    if not quiet_room(job):
        with _lock:
            stats = job.setdefault("pipeline", {})
            stats["quiet_skipped_budget"] = stats.get("quiet_skipped_budget", 0) + 1
            _quiet_drop(job, entry, "skipped_budget", "AI not called: the hourly quiet-review budget is used up.")
        return
    try:
        jpeg, frames, activity = facecam.frame_sheet(_segments(job, entry), sample_times(start, end))
    except Exception:  # noqa: BLE001 - unreadable footage is a skip, not a stuck review
        jpeg, frames, activity = b"", [], 0.0
    if not jpeg or len(frames) < 2:
        with _lock:
            _quiet_drop(job, entry, "image_failed", "AI not called: the saved frames could not be read.")
        return
    if activity < QUIET_MOTION:
        with _lock:
            stats = job.setdefault("pipeline", {})
            stats["quiet_skipped_static"] = stats.get("quiet_skipped_static", 0) + 1
            _quiet_drop(job, entry, "skipped_static", "AI not called: the picture barely changed.")
        return
    if not charge_quiet(job):
        with _lock:
            stats = job.setdefault("pipeline", {})
            stats["quiet_skipped_budget"] = stats.get("quiet_skipped_budget", 0) + 1
            _quiet_drop(job, entry, "skipped_budget", "AI not called: the hourly quiet-review budget is used up.")
        return
    wall = time.monotonic()
    try:
        usage.set_context(job.get("creator"), job["title"] or "Live stream")
        clip, reason = brain.judge_quiet(
            jpeg, start, end, job["title"], job.get("game"), frames=frames,
            min_len=entry["min_len"], max_len=entry["max_len"], timeout=config.LIVE_AI_TIMEOUT)
    except ai_limits.Deferred as exc:
        _quiet_defer(job, entry, exc)
        return
    except Exception:  # noqa: BLE001
        _quiet_fail(job, entry)
        return
    finally:
        jobs.add_timing(job, "highlight_ai", time.monotonic() - wall)
    with _lock:
        stats = job.setdefault("pipeline", {})
        stats["visual_checks"] = stats.get("visual_checks", 0) + 1
        if not clip or clip["score"] < entry["min_score"]:
            text = reason if not clip else f"Score {clip['score']} is below the required {entry['min_score']}. {reason}"
            _quiet_drop(job, entry, "no_highlight", text)
            return
        recent = [c for c in job["clips"] if c.get("score", 0) > 0 and c.get("made_at", 0) >= time.time() - 3600]
        if (len(recent) >= entry["per_hour"] or brain._overlaps(clip["start"], clip["end"], job["clips"])
                or any(abs(clip["start"] - c["start"]) < entry["min_gap"] for c in job["clips"])):
            _quiet_drop(job, entry, "no_highlight",
                        "An existing clip overlaps this moment or the clip frequency limit was reached.")
            return
        clip.update(id="moment-" + entry["id"], candidate=entry["id"], status="queued", version=0,
                    evidence="visual", peak_sec=clip.get("peak_sec", entry["peak"]),
                    reason=clip.get("reason") or "Visible action",
                    quality_min_score=entry["min_score"], style=entry["style"], layout=entry["layout"],
                    captions=job["options"].get("captions", True), made_at=time.time())
        job["clips"].append(clip)
        entry["analysis"] = "verified"
        _finish(job, entry, "accepted", clip["reason"])
        _dispatch(job, entry, clip)


def _review_engine(job, entry):
    start, end, peak = (entry[key] for key in ("start", "end", "peak"))
    quiet = entry.get("quiet")
    if quiet and not quiet_room(job):
        _quiet_drop(job, entry, "skipped_budget", "AI not called: the hourly quiet-review budget is used up.")
        return
    times = (sample_times(start, end) if quiet else
             [start + .5, max(start + .5, peak - 9), peak, min(peak + 4, end - .5), end - .5])
    wall = time.monotonic()
    try:
        jpeg, frames, speech, digest, motion = entertainment.prepare(_folder(job, entry), _segments(job, entry),
                                                                     start, end, peak, times)
    except Exception:
        jpeg = b""
    finally:
        jobs.add_timing(job, "highlight_prepare", time.monotonic() - wall)
    if not jpeg:
        with _lock:
            entry["analysis"] = "image_failed"
            _finish(job, entry, "failed", "AI not called: the saved frames could not be read.")
        return
    if quiet and motion < QUIET_MOTION and not speech:
        _quiet_drop(job, entry, "skipped_static", "AI not called: the picture barely changed and speech was unavailable.")
        return
    if any(other is not entry and other.get("reviewed") and other.get("digest") == digest
           for record in _quiet_jobs(job) for other in record.get("candidates", [])):
        _quiet_drop(job, entry, "duplicate", "AI not called: this footage and speech were already reviewed.")
        return
    if quiet and not charge_quiet(job):
        _quiet_drop(job, entry, "skipped_budget", "AI not called: the hourly quiet-review budget is used up.")
        return
    wall = time.monotonic()
    try:
        usage.set_context(job.get("creator"), job["title"] or "Live stream")
        clip, review = entertainment.judge(jpeg, frames, speech, entry["review_context"], start, end, job["title"],
                                           job.get("game"), min_len=entry["min_len"], max_len=entry["max_len"])
    except ai_limits.Deferred as exc:
        if quiet:
            _quiet_defer(job, entry, exc)
        else:
            with _lock:
                entry.update(due=max(time.time() + 5, exc.retry_at), reason=exc.reason, analysis="api_failed")
                jobs.save(job)
        return
    except Exception:
        if quiet:
            _quiet_fail(job, entry)
        else:
            with _lock:
                entry["attempts"] += 1
                entry.update(state="failed" if entry["attempts"] >= 3 else "waiting",
                             due=time.time() + 60 * entry["attempts"],
                             reason="The entertainment reviewer did not answer.", analysis="api_failed")
                jobs.save(job)
        return
    finally:
        jobs.add_timing(job, "highlight_ai", time.monotonic() - wall)

    with _lock:
        stats = job.setdefault("pipeline", {})
        stats["visual_checks"] = stats.get("visual_checks", 0) + 1
        stats["visual_seconds"] = round(stats.get("visual_seconds", 0) + time.monotonic() - wall, 2)
        entry.update(reviewed=True, digest=digest, review=review)
        if not clip or clip["score"] < entry["min_score"]:
            reason = review["reason"] if not clip else f"Score {clip['score']} is below the creator's minimum of {entry['min_score']}."
            _quiet_drop(job, entry, "no_highlight", reason)
            return
        a, b = clip["start"], clip["end"]
        recent = [c for c in job["clips"] if c.get("score", 0) > 0 and c.get("made_at", 0) >= time.time() - 3600
                  and c.get("status") not in {"held", "error"}]
        if (len(recent) >= entry["per_hour"] or brain._overlaps(a, b, job["clips"])
                or any(abs(a - c["start"]) < entry["min_gap"] for c in job["clips"])):
            _quiet_drop(job, entry, "duplicate", "A recent clip overlaps this moment or the clip limit was reached.")
            return
        clip.update(id="moment-" + entry["id"], candidate=entry["id"], status="queued", version=0,
                    evidence="visual", gameplay_source=True, quality_min_score=entry["min_score"],
                    style=entry["style"], layout=entry["layout"], captions=job["options"].get("captions", True),
                    made_at=time.time())
        job["clips"].append(clip)
        entry["analysis"] = "verified"
        _finish(job, entry, "accepted", review["reason"])
        _dispatch(job, entry, clip)


def _review(job, entry):
    if "review_context" in entry:
        _review_engine(job, entry)
        return
    if entry.get("quiet"):
        _review_quiet(job, entry)
        return
    start, end, peak = (entry[k] for k in ("start", "end", "peak"))
    wall = time.monotonic()
    clip_id = "moment-" + entry["id"]
    try:
        jpeg = facecam.frame_strip(_segments(job, entry), (max(start, peak - 8), peak, min(end - .25, peak + 8)))
        if not jpeg:
            with _lock:
                _finish(job, entry, "failed", "The saved frames could not be read.")
            return
        clip, _ = brain.judge_gameplay(jpeg, start, end, job["title"], job.get("game"), config.LIVE_AI_TIMEOUT)
    except ai_limits.Deferred as exc:
        with _lock:
            entry.update(due=max(time.time() + 5, exc.retry_at), reason=exc.reason)
            jobs.save(job)
        return
    except Exception:
        with _lock:
            entry["attempts"] += 1
            entry.update(due=time.time() + 60 * entry["attempts"], reason="The visual reviewer did not answer.")
            if entry["attempts"] >= 3:
                entry["state"] = "failed"
            jobs.save(job)
        return
    with _lock:
        stats = job.setdefault("pipeline", {})
        stats["visual_checks"] = stats.get("visual_checks", 0) + 1
        stats["visual_seconds"] = round(stats.get("visual_seconds", 0) + time.monotonic() - wall, 2)
        if not clip or clip["score"] < entry["min_score"]:
            _finish(job, entry, "rejected", "The sampled frames did not support a strong setup and payoff.")
            return
        recent = [c for c in job["clips"] if c.get("score", 0) > 0 and c.get("made_at", 0) >= time.time() - 3600]
        if (len(recent) >= entry["per_hour"] or brain._overlaps(start, end, job["clips"])
                or any(abs(start - c["start"]) < entry["min_gap"] for c in job["clips"])):
            _finish(job, entry, "rejected", "An existing clip overlaps this moment or the clip frequency limit was reached.")
            return
        clip.update(id=clip_id, candidate=entry["id"], status="queued", version=0,
                    evidence="visual", peak_sec=peak, reason=clip.get("reason") or "Visible action",
                    quality_min_score=entry["min_score"], style=entry["style"], layout=entry["layout"],
                    captions=job["options"].get("captions", True), made_at=time.time())
        job["clips"].append(clip)
        _finish(job, entry, "accepted", "")
        _dispatch(job, entry, clip)


def run_round():
    now = time.time()
    due = []
    with _lock:
        for job in jobs.all_jobs():
            with ctx.as_user(job["user"]):
                for entry in job.get("candidates", []):
                    if entry["id"] in _running or entry["state"] not in _PENDING:
                        continue
                    if now - entry["created"] >= config.LIVE_CANDIDATE_HOURS * 3600:
                        clip = next((c for c in job["clips"] if c.get("candidate") == entry["id"]), None)
                        if clip and clip.get("status") in ("queued", "rendering"):
                            clip.update(status="error", error="The retained highlight expired before rendering.")
                        _finish(job, entry, "expired", "The temporary highlight footage reached its retention limit.")
                    elif entry["state"] == "accepted":
                        clip = next((c for c in job["clips"] if c.get("candidate") == entry["id"]), None)
                        if clip and clip.get("status") == "done":
                            _finish(job, entry, "rendered", "")
                        elif clip and clip.get("status") == "held":
                            _finish(job, entry, "held", clip["error"])
                        elif clip and jobs.get(job["id"]):
                            _dispatch(job, entry, clip)
                    elif entry["state"] == "waiting" and entry["due"] <= now:
                        due.append((entry["due"], job, entry))
    if config.ai_ready() and due and not load.render_disk_full():
        # A loudness or chat jump is reviewed before a quiet window that became due at the same time.
        _, job, entry = min(due, key=lambda item: (bool(item[2].get("quiet")), item[0]))
        with ctx.as_user(job["user"]):
            _review(job, entry)


def retry(job, candidate_id):
    with _lock:
        entry = next((c for c in job.get("candidates", []) if c["id"] == candidate_id), None)
        if not entry or entry["state"] != "failed":
            return False
        if not _folder(job, entry).is_dir() or time.time() - entry["created"] >= config.LIVE_CANDIDATE_HOURS * 3600:
            return False
        clip = next((c for c in job["clips"] if c.get("candidate") == candidate_id), None)
        if clip:
            clip.update(status="queued", error=None)
        entry.update(state="accepted" if clip else "waiting", due=time.time(), attempts=0, reason="")
        jobs.save(job)
        return True


def start():
    import logging

    def worker():
        # A restart can happen between creating the hard links and saving the queue entry.
        for job in jobs.all_jobs():
            retained = {c["id"] for c in job.get("candidates", []) if c["state"] in _PENDING}
            for folder in (Path(job["dir"]) / "candidates").glob("*"):
                if re.fullmatch(r"[a-f0-9]{16}", folder.name) and folder.name not in retained and not folder.is_symlink():
                    shutil.rmtree(folder, ignore_errors=True)
        while True:
            try:
                run_round()
            except Exception:
                logging.getLogger(__name__).warning("Could not process the saved highlight queue.")
            time.sleep(5)

    threading.Thread(target=worker, daemon=True, name="live-highlight-queue").start()
