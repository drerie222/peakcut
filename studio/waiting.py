"""One list of what is waiting on a person.

The page already polls status and sync. This walks the jobs those answers already hold,
plus the disk and AI-wait flags, and does not call Buffer, Discord or any other service.
A retry is offered only for a failed render, a failed Buffer export, or a failed highlight
whose saved footage is still the existing retry. Held clips stay a manual review. Nothing
here creates a post.
"""
import re
import time

LIMIT = 80
_RETRY = {"render", "export", "candidate"}
_QUIET_FAULTS = {"offline", "stopped", "capture_eof"}
_TERMINAL = re.compile(r"\(([a-z_]+):\s*([a-z0-9_]+)\)")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,24}(?:/[a-z0-9_]{1,24})?")
_PUBLISHED = {"sent", "sending", "scheduled"}
_RANK = {"disk": 0, "rate_limit": 1, "recording_fault": 2, "render_failed": 3, "export_failed": 4,
         "candidate_failed": 5, "held_clip": 6, "held_draft": 7, "buffer_review": 8}

_AI_REASON = {
    "provider_rate": "The AI service asked PeakCut to wait (HTTP 429).",
    "provider_tokens": "The AI service is out of tokens for the moment (HTTP 429).",
    "daily_quota": "The AI service hit its daily quota. PeakCut waits until that window opens.",
    "transient": "The AI service had a temporary fault. PeakCut is waiting before it tries again.",
}


def _text(value, limit=400) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(value or "")).strip()
    return re.sub(r"\s+", " ", text)[:limit]


def _code(value) -> str:
    text = str(value or "").strip().lower()
    match = _CODE.fullmatch(text)
    return match.group(0) if match else ""


def _item(**kw) -> dict:
    retry = kw.get("retry") or ""
    if retry not in _RETRY:
        retry = ""
    return {"id": kw["id"], "kind": kw["kind"], "title": _text(kw.get("title"), 140) or "Needs a person",
            "reason": _text(kw.get("reason")), "code": _code(kw.get("code")),
            "job": kw.get("job") or "", "clip": kw.get("clip") or "", "candidate": kw.get("candidate") or "",
            "creator": kw.get("creator") or "", "open": kw.get("open") or "library", "retry": retry,
            "retry_at": int(kw["retry_at"]) if kw.get("retry_at") else 0, "at": int(kw.get("at") or 0)}


def _title_job(job) -> str:
    return job.get("title") or (job.get("source") or {}).get("name") or "Recording"


def _title_clip(clip, job) -> str:
    return clip.get("title") or clip.get("hook") or _title_job(job)


def _issues(clip) -> str:
    quality = clip.get("quality") or {}
    issues = quality.get("issues") if isinstance(quality, dict) else None
    if isinstance(issues, list) and issues:
        return " ".join(_text(part, 200) for part in issues if str(part or "").strip())
    return _text(clip.get("error"))


def _when(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _faults(job) -> list:
    return [row for row in job.get("recording_faults") or [] if isinstance(row, dict)]


def _fault(job):
    """The terminal fault code, if this recording actually stopped on one."""
    error = _text(job.get("error"))
    found = _TERMINAL.search(error)
    if found:
        return error, f"{found.group(1)}/{found.group(2)}"
    last = ""
    for row in _faults(job):
        code = _code(row.get("code"))
        phase = _code(row.get("phase"))
        if code:
            last = f"{phase}/{code}" if phase else code
    if not error:
        return "", last
    if last.split("/")[-1] in _QUIET_FAULTS and "not live" in error.lower():
        return "", ""
    return error, last


def _ai_wait(ai, now):
    if not isinstance(ai, dict):
        return None
    reason = _code(str(ai.get("reason") or "").replace("-", "_"))
    try:
        retry_at = float(ai.get("retry_at") or 0)
    except (TypeError, ValueError):
        retry_at = 0
    if not reason or retry_at <= now:
        return None
    return reason, retry_at, _AI_REASON.get(reason, "The AI service is waiting before the next call.")


def collect(job_list, *, disk_full=False, disk_tight=False, ai=None, now=None) -> list:
    """Items that need a person, newest failure first. Disk and a live AI wait stay at the top."""
    now = time.time() if now is None else now
    items = []
    if disk_full or disk_tight:
        full = bool(disk_full)
        items.append(_item(
            id="disk", kind="disk", title="Disk space", open="storage", at=int(now),
            code="disk_full" if full else "disk_tight",
            reason=("The drive PeakCut saves to is near the reserve, so it will not take new videos or renders."
                    if full else
                    "Free space is near the reserve. PeakCut keeps the recording it already has and waits to start another.")))
    waiting = _ai_wait(ai, now)
    if waiting:
        reason, retry_at, text = waiting
        items.append(_item(id="ai", kind="rate_limit", title="AI service", open="usage", at=int(retry_at),
                           code=reason, reason=text, retry_at=retry_at))
    for job in job_list or []:
        if not isinstance(job, dict) or not job.get("id"):
            continue
        _job_items(items, job, now)
    items.sort(key=lambda item: (_RANK.get(item["kind"], 9), -item["at"], item["id"]))
    return items


def _job_items(items, job, now):
    jid, creator = str(job["id"]), str(job.get("creator") or "")
    base = {"job": jid, "creator": creator}
    clips = [c for c in job.get("clips") or [] if isinstance(c, dict) and c.get("id")]
    for entry in job.get("candidates") or []:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        cid = str(entry["id"])
        state = entry.get("state")
        if state == "failed":
            clip = next((c for c in clips if c.get("candidate") == cid), None)
            if not clip or clip.get("status") != "error":
                items.append(_item(
                    id=f"candidate:{jid}:{cid}", kind="candidate_failed", title=_title_clip(clip, job) if clip else _title_job(job),
                    reason=entry.get("reason") or "The highlight failed before it could be finished.",
                    candidate=cid, clip=clip["id"] if clip else "", open="clip" if clip else "creator",
                    retry="candidate", at=entry.get("created") or 0, **base))
        elif state == "waiting" and entry.get("analysis") == "api_failed" and _when(entry.get("due")) > now:
            items.append(_item(
                id=f"rate:{jid}:{cid}", kind="rate_limit", title=_title_job(job), open="creator",
                reason=entry.get("reason") or "The AI service was busy. This highlight waits for another try.",
                code="http_429", candidate=cid, retry_at=entry.get("due"), at=entry.get("due") or 0, **base))
    error, code = _fault(job)
    recording = job.get("kind") == "live" or job.get("watch_broadcast") or job.get("recording_faults")
    if recording and error:
        items.append(_item(
            id=f"recording:{jid}", kind="recording_fault", title=_title_job(job), reason=error, code=code,
            open="creator" if creator else "library",
            at=_faults(job)[-1].get("at", 0) if _faults(job) else job.get("created") or 0, **base))
    elif (recording and job.get("status") == "live" and job.get("stage") == "Reconnecting to the stream"
          and code and code.split("/")[-1] not in _QUIET_FAULTS):
        items.append(_item(
            id=f"recording:{jid}", kind="recording_fault", title=_title_job(job), code=code, open="creator" if creator else "library",
            reason="PeakCut is reconnecting to the stream after a fault. It keeps the recording it already has.",
            at=int(now), **base))
    for clip in clips:
        cid = str(clip["id"])
        export = clip.get("watch_export") if isinstance(clip.get("watch_export"), dict) else {}
        state = export.get("state")
        remote = str(clip.get("buffer_remote_status") or "")
        shared = {**base, "clip": cid, "title": _title_clip(clip, job), "open": "clip", "at": clip.get("made_at") or job.get("created") or 0}
        if clip.get("status") == "held":
            items.append(_item(id=f"held:{jid}:{cid}", kind="held_clip", reason=_issues(clip) or "A quality check held this clip in the editor.", **shared))
            continue
        if clip.get("status") == "error":
            items.append(_item(
                id=f"render:{jid}:{cid}", kind="render_failed",
                reason=clip.get("error") or "The clip could not be rendered.",
                retry="" if clip.get("raw_expired") or clip.get("outputs_expired") else "render", **shared))
        if clip.get("status") != "done":
            continue
        if state == "held":
            items.append(_item(id=f"draft:{jid}:{cid}", kind="held_draft",
                               reason=export.get("error") or _issues(clip) or "A check held the Buffer draft.", **shared))
        elif state == "failed":
            items.append(_item(id=f"export:{jid}:{cid}", kind="export_failed", retry="export",
                               reason=export.get("error") or "The Buffer export failed before a draft was saved.", **shared))
        elif state == "draft" and remote not in _PUBLISHED:
            why = "A Buffer draft is waiting for a person to review it."
            if remote and remote not in {"draft", ""}:
                why = f"Buffer marked this draft {remote.replace('_', ' ')}. It is still waiting for a person."
            items.append(_item(id=f"buffer:{jid}:{cid}", kind="buffer_review", reason=why,
                               code=_code(remote.replace("-", "_")), **shared))
        elif state == "queued" and export.get("error") and _when(export.get("due")) > now:
            items.append(_item(id=f"export-wait:{jid}:{cid}", kind="rate_limit", code="http_429",
                               reason=export.get("error") or "Buffer asked PeakCut to wait before saving the draft.",
                               retry_at=export.get("due"), at=export.get("due") or shared["at"], **shared))


def snapshot(job_list, *, disk_full=False, disk_tight=False, ai=None, now=None) -> dict:
    """The count is the full list. The page receives at most LIMIT rows."""
    items = collect(job_list, disk_full=disk_full, disk_tight=disk_tight, ai=ai, now=now)
    return {"waiting_count": len(items), "waiting": items[:LIMIT]}
