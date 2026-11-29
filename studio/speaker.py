"""A speech transcript identifies words, not who spoke them.

A separate microphone track is trusted. A mixed track is still the sound of the
clip. Words from it are kept only when studio.voice.py can tie them to the
streamer. Everything else stays off the captions unless plain audio captions
are turned on, and even then they are not a quote.
"""
import re
import tempfile
from pathlib import Path

from . import media, transcribe, voice
from .render import GAMEPLAY_LAYOUTS

_QUOTE = re.compile(r"""["“”«»]|(?:^|\s)['‘][^\n]+['’](?:\s|$)|\b(?:I|ME|MY|MINE|WE|OUR)\b""", re.I)


def protected(job, clip):
    return bool(job.get("watch_broadcast") or job.get("game") or clip.get("gameplay_source")
                or clip.get("layout") in GAMEPLAY_LAYOUTS or job.get("options", {}).get("layout") in GAMEPLAY_LAYOUTS)


def declared_track(value):
    return value if type(value) is int and 2 <= value <= 8 else None


def mix_words():
    """No captions for a mixed soundtrack. The clip still plays that soundtrack."""
    return [], "mixed"


def captions(job, clip, src, offset):
    """Read the declared mic stream from this exact cut. FFmpeg fails if that stream is missing.

    Without that stream, nothing is read from the mix. The mix is the sound of
    the clip, not a source of words.
    """
    track = (clip.get("mic_track") if job.get("kind") == "live" else
             job.get("game_mic_track") if job.get("source", {}).get("type") == "file" else None)
    if not declared_track(track):
        if not voice.can_try(job, clip):
            return mix_words()
        start, end = clip["start"] - offset, clip["end"] - offset
        try:
            words, source = voice.caption_mix(job, clip, src, start, end - start)
        except Exception:
            return mix_words()
        return [dict(w, s=w["s"] + clip["start"], e=w["e"] + clip["start"]) for w in words], source
    start, end = clip["start"] - offset, clip["end"] - offset
    try:
        with tempfile.TemporaryDirectory(prefix="pc-mic-") as tmp:
            wav = Path(tmp) / "mic.wav"
            media.extract_audio(src, wav, track=track, start=start, seconds=end - start)
            heard = media.load_audio(wav)
            words = transcribe.transcribe(heard)
            if words:
                voice.remember(voice.channel_key(job), heard.astype("float32") / 32768.0, confirmed=True)
    except Exception:  # audio unavailable: never fall back to audio stream 1 or platform subtitles
        return [], "mic_unavailable"
    words = [dict(w, s=w["s"] + clip["start"], e=w["e"] + clip["start"])
             for w in words if 0 <= w["s"] < end - start]
    return words, "isolated_mic"


def hook(clip):
    """An action heading may describe a scene. It must not purport to quote an unverified speaker."""
    text = (clip.get("hook") or "").strip()
    if _QUOTE.search(text) or text.upper() in ("WAIT FOR IT", "YOU WON'T BELIEVE THIS"):
        return ""
    return " ".join(text.split()[:5])
