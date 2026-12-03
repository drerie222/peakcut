"""Where PeakCut keeps everything: one folder, which the owner can see, open and move.

Everything PeakCut makes or downloads lives in one folder: the videos, the clips, the recordings, the list of
creators, the database and the speech model. By default that is the "data" folder inside PeakCut's own folder.
It can be moved (to a bigger drive, for instance) from Settings, Storage: the choice is written to storage.json,
and the next time PeakCut starts it moves what is there and carries on from the new place (see config.py; nothing
is moved while PeakCut is running, when files are open)."""
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import config, load

log = logging.getLogger(__name__)

_used = {"at": 0.0, "bytes": 0}


def _size(folder: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def used_bytes() -> int:
    """How much PeakCut's folder holds. Added up at most once a minute."""
    if time.time() - _used["at"] > 60:
        _used.update(at=time.time(), bytes=_size(config.DATA_DIR))
    return _used["bytes"]


def drive_of(path: Path) -> str:
    p = Path(path).resolve()
    return p.drive or p.anchor or str(p)


def full_message() -> str:
    """What to tell someone when there is no room for a new video: which drive, how much is left, what to do."""
    try:
        free = shutil_free(config.DATA_DIR)
    except OSError:
        free = 0.0
    return (f"The drive PeakCut saves to ({drive_of(config.DATA_DIR)}) is almost full: {free:.1f} GB free, and PeakCut needs "
            f"at least {load.MIN_FREE_DISK_GB:g} GB to make clips safely. Free up some space on that drive, or move "
            f"PeakCut's folder to a bigger drive in Settings, Storage.")


def shutil_free(path: Path) -> float:
    import shutil
    return shutil.disk_usage(path).free / 1e9


def pending() -> str:
    """A new folder that was chosen and takes effect at the next start, or ""."""
    try:
        d = json.loads(config.STORAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    p = str(d.get("path") or "")
    return p if p and Path(p).resolve() != config.DATA_DIR.resolve() else ""


def info(local: bool) -> dict:
    import shutil
    try:
        u = shutil.disk_usage(config.DATA_DIR)
        free, total = u.free / 1e9, u.total / 1e9
    except OSError:
        free, total = 0.0, 0.0
    return {"path": str(config.DATA_DIR.resolve()), "drive": drive_of(config.DATA_DIR), "free_gb": round(free, 1),
            "total_gb": round(total, 1), "used_gb": round(used_bytes() / 1e9, 2), "min_free_gb": load.MIN_FREE_DISK_GB,
            "full": free < load.MIN_FREE_DISK_GB, "tight": load.disk_tight(),
            "fixed": config.DATA_FROM == "env", "pending": pending(),
            "retention": {"raw_hours": config.RAW_RETENTION_HOURS, "clip_hours": config.CLIP_RETENTION_HOURS,
                          "hold_hours": config.CLIP_HOLD_HOURS, "budget_gb": config.STORAGE_BUDGET_GB,
                          "tight_gb": load.DISK_TIGHT_GB, "last": last_cleanup()},
            # opening a folder or showing a "choose folder" window only makes sense on the computer PeakCut runs on
            "local": bool(local)}


def open_folder():
    """Show PeakCut's folder in the computer's file manager."""
    p = str(config.DATA_DIR.resolve())
    if sys.platform == "win32":
        os.startfile(p)                                   # noqa: S606 - the owner's own folder, on their own computer
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


_PICK = ("import tkinter as tk\nfrom tkinter import filedialog\nr = tk.Tk()\nr.withdraw()\nr.attributes('-topmost', True)\n"
         "print(filedialog.askdirectory(title='Choose where PeakCut keeps its videos and clips') or '')\n")


def pick_folder() -> str:
    """The computer's own "choose a folder" window. Returns the folder, or "" if it was closed or cannot be shown."""
    try:
        r = subprocess.run([sys.executable, "-c", _PICK], capture_output=True, text=True, timeout=600,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    out = (r.stdout or "").strip().splitlines()
    return str(Path(out[-1])) if r.returncode == 0 and out and out[-1].strip() else ""


def change(path: str, move: bool = True) -> dict:
    """Choose a new folder. It is checked now (it can be made, written to, and has room) and used from the next
    start; with `move`, what is in the current folder is moved there then."""
    if config.DATA_FROM == "env":
        raise ValueError("The folder is set with PEAKCUT_DATA in the .env file. Change it there, or remove that line to choose it here.")
    raw = str(path or "").strip().strip('"')
    if not raw:
        raise ValueError("Choose a folder.")
    new = Path(os.path.expanduser(raw))
    if not new.is_absolute():
        raise ValueError("Give the whole path of the folder, for example D:\\PeakCut.")
    new, old = new.resolve(), config.DATA_DIR.resolve()
    if new == old:
        raise ValueError("That is the folder PeakCut already uses.")
    if old in new.parents or new in old.parents:
        raise ValueError("Choose a folder that is not inside PeakCut's current folder (or the other way round).")
    try:
        new.mkdir(parents=True, exist_ok=True)
        probe = new / ".peakcut-write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        raise ValueError("PeakCut can't write to that folder. Choose another one, or check the drive is connected.")
    need = used_bytes() / 1e9 if move and drive_of(new) != drive_of(old) else 0.0
    if shutil_free(new) < need + load.MIN_FREE_DISK_GB:
        raise ValueError(f"There isn't enough room there: {shutil_free(new):.1f} GB free, and PeakCut needs about "
                         f"{need + load.MIN_FREE_DISK_GB:.1f} GB.")
    data = {"path": str(new)}
    if move:
        data["move_from"] = str(old)
    tmp = config.STORAGE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(config.STORAGE_FILE)
    return {"path": str(new), "move": bool(move)}


def cancel_change():
    """Forget a chosen folder that has not taken effect yet."""
    if pending():
        if config.DATA_FROM == "chosen":
            config.STORAGE_FILE.write_text(json.dumps({"path": str(config.DATA_DIR.resolve())}, indent=1), encoding="utf-8")
        else:
            config.STORAGE_FILE.unlink(missing_ok=True)


_KEEP_REMOTE = {"draft", "needs_approval", "scheduled", "sending"}
_SIZE_MIN_AGE = 3600          # size pressure does not delete a file that was just written
_TEMP_MAX_AGE = 7200
_report = {"at": 0.0, "removed": 0, "freed_bytes": 0, "clips": 0, "raw": 0, "temps": 0, "kept": 0, "note": ""}


def last_cleanup():
    """What the last cleanup did, for the Storage page. None until one has run."""
    if not _report["at"]:
        return None
    return {"at": _report["at"], "removed": _report["removed"], "freed_gb": round(_report["freed_bytes"] / 1e9, 2),
            "clips": _report["clips"], "raw": _report["raw"], "temps": _report["temps"], "kept": _report["kept"],
            "note": _report["note"]}


def _remember(now, removed, freed, clips, raw, temps, kept):
    parts = []
    if clips:
        parts.append(f"{clips} finished clip{'s' if clips != 1 else ''}")
    if raw:
        parts.append(f"{raw} raw recording file{'s' if raw != 1 else ''}")
    if temps:
        parts.append(f"{temps} temporary folder{'s' if temps != 1 else ''}")
    if parts:
        note = "Removed " + " and ".join(parts) + f", freeing {freed / 1e9:.2f} GB."
    else:
        note = "Nothing needed removing."
    if kept:
        note += f" {kept} clip{'s' if kept != 1 else ''} stayed because {'they are' if kept != 1 else 'it is'} still in review, approved or drafted."
    _report.update(at=now, removed=removed, freed_bytes=freed, clips=clips, raw=raw, temps=temps, kept=kept, note=note)
    return note


def _clip_kept(job, clip, downloads):
    """Why a finished clip should use the longer clock, or "" when the ordinary clock applies.

    Pending review, a Buffer draft that has not been sent, and a publication that is still
    waiting on a person all stay. "sent" has been handled and follows the ordinary clock."""
    export = clip.get("watch_export") or {}
    state = export.get("state")
    remote = str(clip.get("buffer_remote_status") or "")
    if state in ("held", "queued"):
        return "review"
    if state == "draft" and remote != "sent":
        return "draft"
    if remote in _KEEP_REMOTE:
        return "review"
    if (job["id"], clip["id"], int(clip.get("version") or 0)) in downloads and remote != "sent":
        return "draft"
    issues = (clip.get("quality") or {}).get("issues") or []
    if issues and remote != "sent" and state != "failed":
        return "review"
    return ""


def _open_downloads():
    from . import db
    import sqlalchemy as sa
    try:
        with db.engine.connect() as cn:
            rows = cn.execute(sa.select(db.buffer_drafts.c.job_id, db.buffer_drafts.c.clip_id, db.buffer_drafts.c.version)
                              .where(db.buffer_drafts.c.media_hash.is_not(None),
                                     db.buffer_drafts.c.media_expires_at > time.time())).all()
    except Exception:  # noqa: BLE001 - cleanup still runs when the draft table cannot be read
        return set()
    return {(r.job_id, r.clip_id, int(r.version or 0)) for r in rows}


def _idle_job(job, sessions):
    """A finished job whose files are not in use. Recordings and renders are left alone."""
    from . import jobs
    if job["id"] in sessions or job.get("recover"):
        return False
    if job.get("status") not in ("done", "error"):
        return False
    if any(c.get("status") in ("queued", "rendering") for c in job.get("clips", [])):
        return False
    if any(c.get("state") in ("waiting", "accepted", "failed") for c in job.get("candidates") or []):
        return False
    folder = Path(job["dir"])
    try:
        if jobs._jobs.get(job["id"]) is not job:
            return False
        if not folder.resolve().is_relative_to(config.USERS_DIR.resolve()) or folder.is_symlink():
            return False
    except (OSError, ValueError):
        return False
    return True


def _unlink_file(path: Path, directory: Path):
    """Delete one file PeakCut created. Returns its size, or 0 when it was left in place."""
    if path.parent != directory or directory.is_symlink() or path.is_symlink():
        return 0
    try:
        if not path.is_file():
            return 0
        size = path.stat().st_size
        path.unlink()
        return size
    except OSError:
        return 0


def _output_paths(job, clip):
    folder = Path(job["dir"]) / "clips"
    paths = []
    name = clip.get("file") or ""
    if re.fullmatch(r"[\w-]+\.mp4", name):
        stem = name[:-4]
        paths += [folder / name, folder / f"{stem}.jpg", folder / f"{stem}.ass"]
    cover = clip.get("cover") or ""
    if re.fullmatch(r"[\w-]+\.jpg", cover):
        paths.append(folder / cover)
    src = str(clip.get("src") or "")
    src_path = Path(src) if src else None
    if src_path and re.fullmatch(r"[\w-]+\.src\.(?:ts|mkv)", src_path.name):
        paths.append(folder / src_path.name)
    seen = []
    for path in paths:
        if path not in seen:
            seen.append(path)
    return folder, seen


def prune_outputs(now=None):
    """Delete finished clips that are past their clock. Review, approval and drafts use the longer one."""
    from . import ctx, jobs, live

    now = time.time() if now is None else now
    normal = now - config.CLIP_RETENTION_HOURS * 3600 if config.CLIP_RETENTION_HOURS else None
    hold = now - config.CLIP_HOLD_HOURS * 3600 if config.CLIP_HOLD_HOURS else None
    if normal is None and hold is None:
        return 0, 0, 0
    downloads = _open_downloads()
    removed = freed = kept = 0
    sessions = set(live.SESSIONS)
    for job in jobs.all_jobs():
        with jobs._lock:
            if not _idle_job(job, sessions):
                continue
            changed = False
            for clip in job.get("clips", []):
                if clip.get("status") not in {"done", "held"} or clip.get("outputs_expired"):
                    continue
                why = _clip_kept(job, clip, downloads)
                cutoff = hold if why else normal
                if cutoff is None:
                    if why:
                        kept += 1
                    continue
                folder, paths = _output_paths(job, clip)
                existing = [p for p in paths if p.is_file()]
                if not existing:
                    continue
                try:
                    newest = max(p.stat().st_mtime for p in existing)
                except OSError:
                    continue
                if newest > cutoff:
                    if why:
                        kept += 1
                    continue
                freed_here = sum(_unlink_file(p, folder) for p in existing)
                if not freed_here and any(p.is_file() for p in existing):
                    continue
                clip["outputs_expired"] = True
                clip["retention"] = "Removed to free disk space."
                if any(p.name.endswith((".src.ts", ".src.mkv")) for p in existing):
                    clip["raw_expired"] = True
                removed += 1
                freed += freed_here
                changed = True
            if changed:
                with ctx.as_user(job["user"]):
                    jobs.save(job)
    if removed:
        _used["at"] = 0
    return removed, freed, kept


def _raw_candidates(now, min_age):
    """Old raw pieces of finished recordings, oldest first. Nothing a live session still needs."""
    from . import jobs, live
    found = []
    sessions = set(live.SESSIONS)
    cutoff = now - min_age
    for job in jobs.all_jobs():
        if job.get("kind") != "live":
            continue
        with jobs._lock:
            if not _idle_job(job, sessions):
                continue
            folder = Path(job["dir"])
            paths = []
            for clip in job.get("clips", []):
                if not re.fullmatch(r"[\w-]+", clip.get("id") or ""):
                    continue
                name = Path(clip.get("src") or "").name
                if name not in {f"{clip['id']}.src.ts", f"{clip['id']}.src.mkv"}:
                    continue
                path = folder / "clips" / name
                if clip.get("src") == str(path):
                    paths.append((path, folder / "clips", clip))
            buf = folder / "buffer"
            if buf.is_dir() and not buf.is_symlink():
                for path in buf.glob("p*"):
                    if re.fullmatch(r"p\d+(?:_\d+\.ts|\.csv)", path.name):
                        paths.append((path, buf, None))
            for path, directory, clip in paths:
                try:
                    if path.is_file() and not path.is_symlink() and path.stat().st_mtime <= cutoff:
                        found.append((path.stat().st_mtime, path, directory, job, clip))
                except OSError:
                    continue
    found.sort(key=lambda item: item[0])
    return found


def _output_candidates(now, downloads):
    """Finished clips the ordinary clock already allows to go, oldest first. Review and drafts are not included."""
    from . import jobs, live
    found = []
    sessions = set(live.SESSIONS)
    cutoff = now - _SIZE_MIN_AGE
    for job in jobs.all_jobs():
        with jobs._lock:
            if not _idle_job(job, sessions):
                continue
            for clip in job.get("clips", []):
                if clip.get("status") not in {"done", "held"} or clip.get("outputs_expired"):
                    continue
                if _clip_kept(job, clip, downloads):
                    continue
                folder, paths = _output_paths(job, clip)
                existing = [p for p in paths if p.is_file()]
                if not existing:
                    continue
                try:
                    oldest = min(p.stat().st_mtime for p in existing)
                except OSError:
                    continue
                if oldest <= cutoff:
                    found.append((oldest, job, clip))
    found.sort(key=lambda item: item[0])
    return found


def _over_limit():
    budget = config.STORAGE_BUDGET_GB * 1e9
    over_budget = bool(budget) and used_bytes() > budget
    return over_budget or load.disk_tight() or load.render_disk_full()


def _relieve_size(now):
    """When the folder or the disk is over its limit, drop the oldest ordinary files first."""
    from . import ctx, jobs
    if not _over_limit():
        return 0, 0, 0, 0
    downloads = _open_downloads()
    raw_n = clip_n = freed = kept = 0

    def still_over():
        _used["at"] = 0
        if raw_n or clip_n:
            load.refresh_disk()
        return _over_limit()

    for _mtime, path, directory, job, clip in _raw_candidates(now, _SIZE_MIN_AGE):
        if not still_over():
            break
        size = _unlink_file(path, directory)
        if not size:
            continue
        raw_n += 1
        freed += size
        if clip is not None and clip.get("src") == str(path):
            clip["raw_expired"] = True
            with ctx.as_user(job["user"]):
                jobs.save(job)
    for _mtime, job, clip in _output_candidates(now, downloads):
        if not still_over():
            break
        folder, paths = _output_paths(job, clip)
        size = sum(_unlink_file(p, folder) for p in paths)
        if not size and any(p.is_file() for p in paths):
            continue
        clip["outputs_expired"] = True
        clip["retention"] = "Removed to free disk space."
        if any(p.name.endswith((".src.ts", ".src.mkv")) for p in paths):
            clip["raw_expired"] = True
        with ctx.as_user(job["user"]):
            jobs.save(job)
        clip_n += 1
        freed += size
    if _over_limit():
        kept = _count_kept(downloads)
    return raw_n, clip_n, freed, kept


def _count_kept(downloads):
    from . import jobs, live
    sessions = set(live.SESSIONS)
    kept = 0
    for job in jobs.all_jobs():
        with jobs._lock:
            if job["id"] in sessions:
                continue
            for clip in job.get("clips", []):
                if clip.get("status") == "done" and not clip.get("outputs_expired") and _clip_kept(job, clip, downloads):
                    kept += 1
    return kept


def _prune_temps(now):
    """Leftover render folders from a crash. Live ones are only a few minutes old and are left alone."""
    removed = 0
    roots = [config.TMP_DIR, Path(tempfile.gettempdir())]
    seen = set()
    for root in roots:
        try:
            root = root.resolve()
        except OSError:
            continue
        if root in seen or not root.is_dir():
            continue
        seen.add(root)
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for path in children:
            if not re.fullmatch(r"pk[A-Za-z0-9_]+", path.name):
                continue
            try:
                if path.is_symlink() or not path.is_dir() or path.stat().st_mtime > now - _TEMP_MAX_AGE:
                    continue
                shutil.rmtree(path)
                removed += 1
            except OSError:
                continue
    return removed


def sweep(now=None, reason="schedule"):
    """Apply the age clocks, then the size limit. Returns the note shown on the Storage page."""
    now = time.time() if now is None else now
    raw_age = prune_recordings(now)
    clips, freed, kept = prune_outputs(now)
    temps = _prune_temps(now)
    extra_raw, extra_clips, extra_freed, pressure_kept = _relieve_size(now)
    kept = max(kept, pressure_kept)
    note = _remember(now, raw_age + clips + extra_raw + extra_clips + temps, freed + extra_freed,
                     clips + extra_clips, raw_age + extra_raw, temps, kept)
    if _report["removed"] or (kept and reason == "disk"):
        try:
            free = shutil_free(config.DATA_DIR)
        except OSError:
            free = 0.0
        log.info("%s PeakCut is using %.1f GB, with %.1f GB free.", note, used_bytes() / 1e9, free)
    return _report["removed"]


def prune_recordings(now=None):
    """Expire only PeakCut's own raw live files. The MP4, cover, transcript and draft link stay."""
    from . import ctx, jobs, live

    if not config.RAW_RETENTION_HOURS:
        return 0
    cutoff = (time.time() if now is None else now) - config.RAW_RETENTION_HOURS * 3600
    removed = 0

    def expire(path, directory):
        if path.parent != directory or directory.is_symlink() or path.is_symlink():
            return False
        try:
            if path.is_file() and path.stat().st_mtime <= cutoff:
                path.unlink()
                return True
        except OSError:
            pass
        return False

    for job in jobs.all_jobs():
        if job["kind"] != "live":
            continue
        with jobs._lock:
            if (jobs._jobs.get(job["id"]) is not job or job["id"] in live.SESSIONS or job.get("recover")
                    or job["status"] not in ("done", "error")
                    or any(c.get("status") in ("queued", "rendering") for c in job["clips"])):
                continue
            folder = Path(job["dir"])
            if not folder.resolve().is_relative_to(config.USERS_DIR.resolve()) or folder.is_symlink():
                continue
            changed = False
            for clip in job["clips"]:
                if not re.fullmatch(r"[\w-]+", clip["id"]):
                    continue
                name = Path(clip.get("src") or "").name
                if name not in {f"{clip['id']}.src.ts", f"{clip['id']}.src.mkv"}:
                    continue
                path = folder / "clips" / name
                if clip.get("src") == str(path) and expire(path, folder / "clips"):
                    clip["raw_expired"] = changed = True
                    removed += 1
            for path in (folder / "buffer").glob("p*"):
                if re.fullmatch(r"p\d+(?:_\d+\.ts|\.csv)", path.name):
                    removed += expire(path, folder / "buffer")
            if changed:
                with ctx.as_user(job["user"]):
                    jobs.save(job)
    if removed:
        _used["at"] = 0
    return removed


def _warn_disk():
    from . import auth, ctx, discord_clips

    for uid in auth.user_ids():
        owner = auth.get_user(uid)
        if owner and owner.is_admin:
            with ctx.as_user(uid):
                day = time.strftime("%Y-%m-%d")
                discord_clips.event("status", f"disk:{day}",
                                    "Free disk space is below the reserve. Recording and new renders are paused.")
            return


def start():
    """Keep cleanup independent of a render that is waiting for storage."""
    def maintain():
        sweep_at = 0.0
        warned = False
        while True:
            try:
                full = load.render_disk_full()
                tight = load.disk_tight()
                if time.time() >= sweep_at or ((full or tight) and not warned):
                    sweep(reason="disk" if (full or tight) else "schedule")
                    sweep_at = time.time() + (300 if (full or tight) else 3600)
                if full and not warned:
                    _warn_disk()
                warned = full or tight
            except Exception:  # noqa: BLE001 - retry next time, without logging private file paths
                log.warning("Could not check the recording retention policy.")
            time.sleep(30)

    threading.Thread(target=maintain, daemon=True, name="recording-retention").start()
