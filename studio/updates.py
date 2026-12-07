"""Is there a newer PeakCut? Compares the version running here with the latest on GitHub, once a minute.

The version here is the git commit this folder was on when PeakCut started (read straight from .git, no git
program needed). Each minute, in the background, PeakCut asks GitHub which commit the project is on now: one small
request to the same address `git` itself uses, which has no hourly allowance to run out of. Only when that commit
changes does it ask GitHub's API what was added, to show the list. Nothing about this computer or its users is
sent. The owner sees a notice in the dashboard within a minute or two, with no restart.

This looks at commits on a branch, not at GitHub Releases. A repository with no releases is fine. If the branch
cannot be read, or the network is down, the dashboard stays as it was: no notice and no error.

    PEAKCUT_REPO            which repository (owner/name). Also the dashboard's GitHub button.
                            Default: drerie222/peakcut. See config.github_repo.
    PEAKCUT_UPDATE_REPO     older name for the same repository, used only when PEAKCUT_REPO is unset
    PEAKCUT_UPDATE_BRANCH   which branch (default: main)
    PEAKCUT_UPDATE_CHECK=0  never look"""
import os
import re
import threading
import time
from pathlib import Path

import httpx

from . import config

REPO = config.REPO
BRANCH = (config.env("PEAKCUT_UPDATE_BRANCH") or "main").strip()


def updates_on(environ=None) -> bool:
    """True when the check should ask GitHub. Off when the switch is off, or the repository is not owner/name."""
    e = os.environ if environ is None else environ
    if e.get("PEAKCUT_UPDATE_CHECK", "1") == "0":
        return False
    return bool(re.fullmatch(r"[\w.\-]+/[\w.\-]+", config.github_repo(e)))


ON = updates_on()
EVERY = 60
UA = {"User-Agent": "PeakCut-update-check"}
_state = {"checked": 0.0, "result": None, "seen": "", "notes": None}
_lock = threading.Lock()
_started = False


def current() -> str:
    """The commit this folder is on now, or "" when it was not installed with git (a downloaded zip, for example).

    A worktree keeps a file named .git whose first line is "gitdir: <path>". The path is relative to that
    file. The commit itself often lives in the common git directory the worktree names in "commondir", not
    next to the worktree's own HEAD."""
    try:
        return _commit(config.ROOT)
    except (OSError, IndexError):
        return ""


def _commit(root) -> str:
    g = Path(root) / ".git"
    if g.is_file():
        g = _gitdir(g)
    head = (g / "HEAD").read_text(encoding="utf-8").strip()
    if not head.startswith("ref:"):
        return head if re.fullmatch(r"[0-9a-f]{40}", head) else ""
    return _resolve_ref(g, head.split(":", 1)[1].strip())


def _gitdir(git_file):
    """The real git directory a worktree's .git file points at."""
    line = git_file.read_text(encoding="utf-8").splitlines()[0].strip()
    if not line.lower().startswith("gitdir:"):
        raise OSError("not a gitdir pointer")
    raw = line[len("gitdir:"):].strip()
    path = Path(raw)
    if not path.is_absolute():
        path = git_file.parent / path
    return path.resolve()


def _resolve_ref(git_dir, ref: str) -> str:
    """The commit for one ref, here or in the common directory a worktree points at."""
    seen = set()
    current = git_dir
    while current not in seen:
        seen.add(current)
        found = _ref_here(current, ref)
        if found:
            return found
        common = current / "commondir"
        if not common.is_file():
            return ""
        raw = common.read_text(encoding="utf-8").strip()
        nxt = Path(raw)
        if not nxt.is_absolute():
            nxt = current / raw
        current = nxt.resolve()
    return ""


def _ref_here(git_dir, ref: str) -> str:
    loose = git_dir / ref
    if loose.is_file():
        text = loose.read_text(encoding="utf-8").strip()
        if re.fullmatch(r"[0-9a-f]{40}", text):
            return text
    packed = git_dir / "packed-refs"
    if packed.is_file():
        for line in packed.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#") or line.startswith("^"):
                continue
            parts = line.split()
            if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[0-9a-f]{40}", parts[0]):
                return parts[0]
    return ""


RUNNING = current()       # the code in memory: what PeakCut is actually running until it is restarted


def newest() -> str:
    """The commit the project is on right now, from the address git itself asks. "" if it cannot be told."""
    r = httpx.get(f"https://github.com/{REPO}.git/info/refs", params={"service": "git-upload-pack"}, headers=UA, timeout=15)
    if r.status_code != 200:
        return ""                            # a private repository, or GitHub is having a moment
    m = re.search(rb"([0-9a-f]{40}) refs/heads/" + re.escape(BRANCH).encode() + rb"[\x00\n]", r.content)
    return m.group(1).decode() if m else ""


def _what_changed(here: str):
    """(how many commits newer, their first lines, newest first), or None if GitHub's API will not say right now."""
    r = httpx.get(f"https://api.github.com/repos/{REPO}/compare/{here}...{BRANCH}", timeout=20,
                  headers={"Accept": "application/vnd.github+json", **UA})
    if r.status_code != 200:
        return None
    d = r.json()
    notes = []
    for c in reversed(d.get("commits") or []):
        msg = str((c.get("commit") or {}).get("message") or "").strip().splitlines()
        notes.append({"sha": str(c.get("sha") or "")[:7], "title": (msg[0] if msg else "")[:140],
                      "date": str(((c.get("commit") or {}).get("committer") or {}).get("date") or "")[:10]})
    return int(d.get("ahead_by") or 0), notes[:20]


def check(force: bool = False):
    """Look once. Returns what the dashboard should say, or None when this copy is up to date (or it cannot be told)."""
    if not ON:
        return None
    with _lock:
        now = time.time()
        if not force and now - _state["checked"] < EVERY:
            return _state["result"]
        _state["checked"] = now
        here, on_disk = RUNNING, current()
        try:
            top = newest() if here else ""
        except Exception:  # noqa: BLE001 - offline: what was known stays, and it is asked again in a minute
            return _state["result"]
        if not top or top == here:
            _state.update(result=None, seen=top)
            return None
        if top != _state["seen"] or _state["notes"] is None:      # a commit not seen before: ask what it brought, once
            _state["seen"] = top
            try:
                _state["notes"] = _what_changed(here)
            except Exception:  # noqa: BLE001
                _state["notes"] = None
        got = _state["notes"]
        if got and got[0] == 0:
            _state["result"] = None          # this copy has its own newer commits: nothing to fetch
            return None
        _state["result"] = {"current": here[:7], "latest": top[:7], "behind": got[0] if got else None,
                            "notes": got[1] if got else [], "url": f"https://github.com/{REPO}/commits/{BRANCH}",
                            # the new files are already in the folder (git pull was run): only a restart is left
                            "restart": on_disk == top}
        return _state["result"]


def latest():
    """For the pages: what the last look found. Never waits on GitHub."""
    return _state["result"] if ON else None


def start():
    """Look every minute, in the background, for as long as PeakCut runs."""
    global _started
    if not ON or _started:
        return
    _started = True

    def loop():
        while True:
            try:
                check()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(EVERY)
    threading.Thread(target=loop, daemon=True).start()
