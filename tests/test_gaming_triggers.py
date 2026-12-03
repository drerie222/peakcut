"""Spoken trigger phrases on a gaming stream.

The words are heard with the local speech model and then forgotten. They must open one clip around
that moment, and they must not become subtitles, a quote or a hook. Nothing here contacts a
platform, a paid model or a second copy of the speech model.
"""
import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-trigger-")
os.environ.update(DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765",
                  PEAKCUT_UPDATE_CHECK="0", PEAKCUT_FETCH_MODEL="0", PEAKCUT_AI_KEY="", PEAKCUT_AI_KEY_FILE="",
                  PEAKCUT_AI_MODELS="", PEAKCUT_ASR_URL="", PEAKCUT_GAMING_TRIGGERS="1", PEAKCUT_LOW_RESOURCE="1")
sys.path.insert(0, ".")
from studio import brain, config, creators, jobs, live, load, speaker, transcribe

fails = []
dirs = []
TOKEN = "zephyrquote"


def check(name, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   got {got!r}"))
    if not ok:
        fails.append(name)


def fresh(title, settings=None, **job_extra):
    folder = tempfile.mkdtemp(prefix="pc-trigger-live-")
    dirs.append(folder)
    job = {"title": title, "uploader": "someone", "dir": folder, "creator": "", "ai": {}, "kind": "live",
           "source": {"url": "", "name": title}, "clips": [], "options": {"captions": True, "layout": "full_gameplay"}}
    job.update(job_extra)
    base = dict(creators.DEFAULTS)
    if settings:
        base.update(settings)
    return live.Session(job, base)


def feed(session, seconds):
    n = int(seconds * live.SR)
    session.pending.extend(bytes(n * 2))
    session.samples += n


def phrase(at, *words):
    """Word timings starting at `at`. The token is never one of the trigger words."""
    out = [{"w": TOKEN, "s": round(at, 2), "e": round(at + 0.3, 2)}]
    t = at + 0.4
    for word in words:
        out.append({"w": word, "s": round(t, 2), "e": round(t + 0.25, 2)})
        t += 0.35
    out.append({"w": TOKEN, "s": round(t, 2), "e": round(t + 0.3, 2)})
    return out


def listen(session, words):
    """One pass of the gaming listener. The paid model and the remote speech path cannot run."""
    script = [dict(w) for w in words]

    def local(_audio):
        return [dict(w) for w in script]

    with patch.object(transcribe, "transcribe_here", side_effect=local) as local_asr, \
            patch.object(transcribe, "transcribe", side_effect=AssertionError("stay on this machine")), \
            patch.object(brain, "ask_ai", side_effect=AssertionError("no paid call")), \
            patch.object(brain, "describe", side_effect=AssertionError("no quote from game audio")):
        heard = session._transcribe_step()
    return heard, local_asr


def leaked(blob):
    return TOKEN in blob


def open_clip(session):
    with patch.object(jobs, "enqueue_recording_render", return_value=True) as queued, \
            patch.object(brain, "ask_ai", side_effect=AssertionError("no paid call")), \
            patch.object(brain, "describe", side_effect=AssertionError("no quote from game audio")):
        session._manual_step()
    clip = session.job["clips"][-1]
    return clip, queued


@contextmanager
def lane(free):
    yield free


check("gaming triggers default to on", 'env("PEAKCUT_GAMING_TRIGGERS", "1")' in Path("studio/config.py").read_text(encoding="utf-8"))
check("the switch is documented", "PEAKCUT_GAMING_TRIGGERS" in Path(".env.example").read_text(encoding="utf-8"))
check("the running setting is on", config.GAMING_TRIGGERS, True)
check("the unused live transcript search is gone", hasattr(brain, "find_live_clips"), False)

gaming = fresh("GTA VI night")
feed(gaming, 8)
heard, asr = listen(gaming, phrase(1.0, "clip", "that", "clip", "that"))
check("a spoken clip-that flags one moment without creating an automatic clip", heard and asr.called
      and gaming.said and not gaming.manual and not gaming.job["clips"])
req = dict(gaming.said)
check("the review names only the built-in trigger", req["why"], 'Someone said "clip"')
check("the recognised words are not kept on the session", gaming.words, [])
check("the recognised words are not written beside the recording", (gaming.dir / "words.json").exists(), False)
gaming.said = None  # the flag is consumed by the ordinary candidate queue
gaming.t_done = gaming.samples / live.SR
gaming.clip_last(6)
clip, queued = open_clip(gaming)
saved = (gaming.dir / "job.json").read_text(encoding="utf-8")
gaming._publish()
captions, source = speaker.captions(gaming.job, clip, gaming.dir / "missing.ts", 0)
blob = " ".join((saved, str(clip), str(gaming.job.get("live")), str(captions)))
check("a manual button still queues a clip without the protected words", queued.called and clip["status"] == "queued")
check("the hook is empty", clip["hook"], "")
check("a heading check still finds no quote", speaker.hook(clip), "")
check("there is no description and no highlighted word", clip["description"] == "" and clip["highlight_words"] == [])
check("the title is the stream title", TOKEN not in clip["title"] and "GTA" in clip["title"])
check("the manual clip remains unscored", clip["score"], 0)
check("subtitles for the mixed track are empty", captions == [] and source == "mixed")
check("the transcript token is not in the clip, the saved job, the live card or the subtitles", leaked(blob), False)
check("the live card is not showing a transcript", gaming.job["live"]["lines"] == [] and gaming.job["live"]["words"] == 0)

feed(gaming, 8)
again, _ = listen(gaming, phrase(0.2, "clip", "that"))
check("a second shout inside the cooldown does not open another candidate", again and len(gaming.job["clips"]) == 1 and not gaming.manual and not gaming.said)
check("the cooldown does not move later just because the phrase was heard again", gaming.last_trigger, req["t"])
later = gaming.last_trigger + 46
gaming._gaming_triggers([{"w": "clip", "s": later, "e": later + 0.2}, {"w": "that", "s": later + 0.3, "e": later + 0.5},
                         {"w": TOKEN, "s": later + 0.8, "e": later + 1.1}])
check("a shout after the cooldown can open one more candidate", bool(gaming.said) and not gaming.manual)
check("that later candidate still does not keep the other words", leaked(str(gaming.said)), False)

quiet = fresh("GTA VI night")
feed(quiet, 8)
heard, asr = listen(quiet, phrase(1.0, "the", "getaway", "failed"))
check("ordinary game dialogue opens nothing", heard and not quiet.manual and not quiet.said and asr.called)
check("ordinary game dialogue is not stored either", quiet.words == [] and not (quiet.dir / "words.json").exists())

watch = fresh("Just live", {"watchlist": {"key": "twitch:example"}, "trigger_words": ""}, watch_broadcast="broadcast-1",
              options={"captions": True, "layout": "blur"})
feed(watch, 8)
heard, _ = listen(watch, phrase(2.0, "clip", "it"))
check("a watchlist stream with no custom phrases still opens a candidate for clip it", heard and bool(watch.said) and not watch.manual)
check("the watchlist candidate does not carry the surrounding words", leaked(str(watch.said)), False)
check("an empty trigger list still records that someone said clip", watch.said["why"], 'Someone said "clip"')

custom = fresh("GTA VI night", {"trigger_words": "no shot"})
feed(custom, 8)
listen(custom, phrase(1.2, "no", "shot"))
check("a creator phrase opens one candidate", len(custom.manual) == 1 and custom.manual[0]["why"] == 'Someone said "no shot"')
check("only that phrase is named", leaked(str(custom.manual)), False)

capped = fresh("GTA VI night", {"trigger_words":"no shot"})
for moment in (10, 60, 110, 160):
    capped._gaming_triggers([{"w":"no", "s":moment, "e":moment + .2}, {"w":"shot", "s":moment + .2, "e":moment + .4}])
check("three candidates are the most waiting at once", len(capped.manual), 3)

covered = fresh("GTA VI night")
covered.job["clips"] = [{"start": 0, "end": 40}]
covered._gaming_triggers([{"w": "clip", "s": 20, "e": 20.2}, {"w": TOKEN, "s": 21, "e": 21.3}])
check("a phrase on top of a clip already kept does not add another", covered.manual, [])
check("that overlap still starts the cooldown", covered.last_trigger, 20)

busy = fresh("GTA VI night")
feed(busy, 8)

def refuse(_audio):
    return None

with patch.object(transcribe, "transcribe_here", side_effect=refuse) as paused:
    waiting = busy._transcribe_step()
check("a busy model does not open a candidate and does not drop the phrase yet", waiting is False and not busy.manual and paused.called)
check("the words are still not stored while the model is busy", busy.words, [])
heard, _ = listen(busy, phrase(1.0, "clip", "it"))
check("the same audio opens a candidate once the model is free", heard and bool(busy.said) and not busy.manual)
check("clip it is the phrase that was configured", busy.said["why"], 'Someone said "clip"')

behind = fresh("GTA VI night")
feed(behind, 30)
heard, asr = listen(behind, [{"w": "clip", "s": 0.5, "e": 0.8}, {"w": "that", "s": 0.9, "e": 1.2}])
check("audio older than the short window is skipped instead of stopping the recording",
      heard and behind.t_done > 18 and len(behind.pending) < live.SR * 12 * 2 and bool(behind.said) and not behind.manual)
check("the skipped stretch still does not leave a transcript", behind.words, [])

off = fresh("GTA VI night")
feed(off, 8)
with patch.object(config, "GAMING_TRIGGERS", False), \
        patch.object(transcribe, "transcribe_here", side_effect=AssertionError("listening is off")), \
        patch.object(transcribe, "transcribe", side_effect=AssertionError("listening is off")):
    dropped = off._transcribe_step()
check("the off switch drops the audio without listening", dropped and off.t_done == 8 and not off.pending)
check("the off switch opens no candidate and keeps no words", not off.manual and not off.words and not off.said)

talk = fresh("morning everyone", {"layout": "auto"}, options={"captions": True, "layout": "blur"})
feed(talk, 8)
talk_words = [{"w": "hello", "s": 0.5, "e": 0.8}, {"w": TOKEN, "s": 1.0, "e": 1.4}]
with patch.object(transcribe, "transcribe", return_value=[dict(w) for w in talk_words]) as remote, \
        patch.object(transcribe, "transcribe_here", side_effect=AssertionError("talk streams keep the normal path")):
    talk._transcribe_step()
check("a talk stream still stores its transcript", remote.called and any(w["w"] == TOKEN for w in talk.words))
check("a talk stream still writes the transcript file", TOKEN in (talk.dir / "words.json").read_text(encoding="utf-8"))

silent = np.zeros(live.SR, dtype=np.int16)
loud = np.full(live.SR, 3000, dtype=np.int16)
with patch.object(transcribe, "_take_now") as take, patch.object(transcribe, "_new") as built:
    check("silence does not wake the speech model", transcribe.transcribe_here(silent) == [] and not take.called and not built.called)
with patch.object(load, "try_heavy", lambda: lane(False)), \
        patch.object(transcribe, "_take_now", side_effect=AssertionError("lane is busy")) as take, \
        patch.object(transcribe, "_new", side_effect=AssertionError("no second copy")) as built:
    check("a busy machine does not start the speech model", transcribe.transcribe_here(loud) is None and not take.called and not built.called)
with patch.object(load, "try_heavy", lambda: lane(True)), \
        patch.object(transcribe, "_take_now", return_value=None) as take, \
        patch.object(transcribe, "_take", side_effect=AssertionError("would wait for another copy")), \
        patch.object(transcribe, "_new", side_effect=AssertionError("no second copy")) as built:
    check("a free lane still will not build a second copy", transcribe.transcribe_here(loud) is None and take.called and not built.called)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)
for folder in dirs:
    shutil.rmtree(folder, ignore_errors=True)
sys.exit(1 if fails else 0)
