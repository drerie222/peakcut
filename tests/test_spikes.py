"""A jump in loudness or chat.

The creator's percentage is what counts as a jump. Chat is counted as people when the names can be read,
and as messages when they cannot. Nothing here records a stream or talks to a platform."""
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-spike-")
os.environ.update(DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765",
                  PEAKCUT_UPDATE_CHECK="0", PEAKCUT_FETCH_MODEL="0", PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
from fastapi.testclient import TestClient
from studio import db, live, server

db.init()
fails = []
dirs = []


def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}"))
    if not ok:
        fails.append(n)


def levels(base_amp, loud_amp, n=80, loud_n=5):
    quiet = 20 * math.log10(base_amp)
    loud = 20 * math.log10(loud_amp)
    return [quiet] * (n - loud_n) + [loud] * loud_n


def session(levels_db, settings=None, users=None, messages=None):
    folder = tempfile.mkdtemp(prefix="pc-spike-live-")
    dirs.append(folder)
    job = {"title": "stream", "uploader": "someone", "dir": folder, "creator": "", "ai": {},
           "source": {"url": "", "name": "stream"}, "clips": []}
    s = live.Session(job, dict(settings or {}))
    s.db = list(levels_db)
    if users is not None:
        s.chat_users = users
        s.chat_on = True
        s.chat_total = sum(len(v) for v in users.values()) or 1
    if messages is not None:
        s.chat.update(messages)
        s.chat_on = True
        s.chat_total = sum(messages.values()) or s.chat_total or 1
    return s


def jumped(s):
    s._watch_spikes()
    return s.spike


# 75% louder than the recent average, and loud enough to count.
LOUD = levels(0.04, 0.07)
FLAT = levels(0.01, 0.01)

check("the old per-window chat helper is gone", hasattr(live.Session, "_chat_spike"), False)
usual = jumped(session(LOUD, {"auto_jump_pct": 60}))
check("60 percent, the usual setting, notices a 75 percent jump", usual is not None, True)
check("the reason names the loudness", "loudness" in (usual or {}).get("why", ""), True)
check("200 percent ignores that same jump", jumped(session(LOUD, {"auto_jump_pct": 200})), None)
check("a missing percentage keeps the built-in 60 percent", jumped(session(LOUD, {})) is not None, True)
check("a percentage that is not a number keeps the built-in 60 percent", jumped(session(LOUD, {"auto_jump_pct": "lots"})) is not None, True)
told = session(LOUD, {"auto_jump_pct": 200})
told._watch_spikes()
check("the running average remembers which percentage was used", told.base.get("pct"), 200)

# one person repeating an emote is not a crowd, even when the message counter is huge
one = {t: {"solo"} for t in range(72, 80)}
flood = {t: 40 for t in range(72, 80)}
check("one person sending many messages is not a jump", jumped(session(FLAT, {"auto_jump_pct": 60}, users=one, messages=flood)), None)
many = {t: {f"p{i}" for i in range(4)} for t in range(72, 80)}
crowd = jumped(session(FLAT, {"auto_jump_pct": 60}, users=many))
check("several people talking at once is a jump", crowd is not None and "chat" in crowd["why"], True)

quiet = {t: 1 for t in range(72)}
burst = {t: 10 for t in range(72, 80)}
messages = jumped(session(FLAT, {"auto_jump_pct": 60}, messages={**quiet, **burst}))
check("without names, a burst of messages is still a jump", messages is not None and "chat" in messages["why"], True)

page = Path("web/index.html").read_text(encoding="utf-8")
check("setup shows the jump percentage", 'data-k="auto_jump_pct"' in page, True)

c = TestClient(server.app, base_url="http://127.0.0.1:8765")
made = c.post("/api/creators", json={"name": "Usual"}).json()
check("a new creator starts at 60 percent", made.get("auto_jump_pct"), 60)
edited = c.put(f"/api/creators/{made['id']}", json={"auto_jump_pct": 200}).json()
check("saving a higher percentage keeps it", edited.get("auto_jump_pct"), 200)
held = c.put(f"/api/creators/{made['id']}", json={"auto_jump_pct": 999}).json()
check("a percentage above 300 is saved as 300", held.get("auto_jump_pct"), 300)
low = c.put(f"/api/creators/{made['id']}", json={"auto_jump_pct": 1}).json()
check("a percentage below 20 is saved as 20", low.get("auto_jump_pct"), 20)
recording = session(LOUD, low)
recording._watch_spikes()
check("a recording uses the saved percentage", recording.base.get("pct"), 20)
check("20 percent still notices the 75 percent jump", recording.spike is not None, True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
db.engine.dispose()
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)
for folder in dirs:
    shutil.rmtree(folder, ignore_errors=True)
sys.exit(1 if fails else 0)
