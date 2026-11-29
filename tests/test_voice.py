"""The streamer's voice can be captioned. A game character's voice cannot.

Pictures and voices are made here with ffmpeg. The separator and the voice
print are the free local models. No creator audio is downloaded.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np

work = tempfile.TemporaryDirectory(prefix="pc-voice-")
os.environ.update(PEAKCUT_DATA=work.name, DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_LOW_RESOURCE="1",
                  PEAKCUT_OUT_FPS="12", PEAKCUT_AI_KEY="", PEAKCUT_AI_KEY_FILE="", PEAKCUT_AI_MODELS="",
                  PEAKCUT_ASR_URL="", PEAKCUT_VOICE="1", PEAKCUT_AUDIBLE_CAPTIONS="0",
                  OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
sys.path.insert(0, ".")
from studio import brain, config, ctx, jobs, media, render, speaker, voice

fails = []
STREAMER = np.array([1, 0, 0, 0, 0, 0, 0, 0], np.float32)
CHARACTER = np.array([0, 1, 0, 0, 0, 0, 0, 0], np.float32)


def check(name, condition):
    print(("PASS " if condition else "FAIL ") + name, flush=True)
    if not condition:
        fails.append(name)


def say(path, who, text):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"flite=voice={who}:text={text}",
                    "-ar", "16000", "-ac", "1", str(path)], check=True, timeout=20)
    import soundfile as sf
    audio, _ = sf.read(path, dtype="float32")
    return np.asarray(audio, dtype=np.float32)


def make_job(creator="hero01"):
    return {"kind": "video", "game": "gta6", "creator": creator, "source": {"type": "file"}, "uploader": "Hero"}


def make_clip(**extra):
    base = {"start": 0, "end": 8, "layout": "full_gameplay", "captions": True,
            "hook": '"I GOT YOU"', "title": "A racing finish", "description": "", "hashtags": [], "score": 80}
    base.update(extra)
    return base


def save_print(creator, vector, confirmed=True):
    voice._print_path(voice.channel_key(make_job(creator))).write_text(json.dumps({
        "vector": [float(x) for x in vector], "confirmed": confirmed, "n": 1}), encoding="utf-8")


def vocal_from(regions):
    parts = [np.full(int(seconds * 16000), value, np.float32) for seconds, value in regions]
    return np.concatenate(parts)


def run_mix(words, vocal, embedder, creator="hero01", facecam=None, motion=None, audible=False):
    def separate(_stereo):
        return vocal

    saved = config.AUDIBLE_CAPTIONS
    config.AUDIBLE_CAPTIONS = audible
    try:
        return voice.caption_mix(make_job(creator), make_clip(facecam=facecam), Path("/unused.wav"), 0,
                                 len(vocal) / 16000, separate=separate, embedder=embedder,
                                 hear=lambda _audio: words, motion=motion)
    finally:
        config.AUDIBLE_CAPTIONS = saved


def test_policy():
    check("a still facecam is not someone talking",
          voice.mouth_talking([(1.0, 1.0), (1.2, 1.1), (0.8, 0.9)]) is False)
    check("a moving mouth with a still forehead counts as talking",
          voice.mouth_talking([(12.0, 1.0), (14.0, 1.2), (11.0, 0.8)]) is True)
    frames = np.zeros((6, 40, 30), np.uint8)
    frames[1:, 24:, :] = 40
    check("synthetic frames agree with that mouth rule",
          voice.mouth_talking(voice.mouth_deltas(frames)) is True)

    bare = make_job()
    check("a mix with no saved voice and no facecam is not sent for captions",
          voice.can_try(bare, make_clip()) is False)
    words, source = speaker.captions(bare, make_clip(), Path("/missing.ts"), 0)
    check("that mix stays uncaptioned and the hook quote is still refused",
          words == [] and source == "mixed" and speaker.hook(make_clip()) == "")

    vocal = vocal_from([(4, 1.0), (4, 0.0)])
    heard = [{"w": "Jump", "s": 0.2, "e": 1.0}, {"w": "close", "s": 1.2, "e": 2.6},
             {"w": "Drive", "s": 4.3, "e": 5.0}, {"w": "garage", "s": 5.2, "e": 7.4}]

    def embedder(piece):
        return STREAMER if float(np.mean(piece)) > 0.5 else CHARACTER

    save_print("hero01", STREAMER)
    got, source = run_mix(heard, vocal, embedder)
    text = " ".join(word["w"] for word in got)
    check("a saved voice keeps the streamer and drops the character",
          source == "attributed" and "Jump" in text and "close" in text and "Drive" not in text and "garage" not in text)

    def moving_mouth(_src, _start, _seconds, _box):
        return [(0.5, 12.0, 1.0), (1.5, 12.0, 1.0), (4.5, 1.0, 1.0), (6.0, 1.0, 1.0)]

    got, source = run_mix(heard, vocal, embedder, facecam=[0, 0, 40, 40], motion=moving_mouth)
    text = " ".join(word["w"] for word in got)
    check("a still mouth removes the words even when the voice matches",
          "Jump" in text and "Drive" not in text and source == "attributed")

    def character_mouth(_src, _start, _seconds, _box):
        return [(0.5, 1.0, 1.0), (1.5, 1.0, 1.0), (4.8, 14.0, 1.0), (6.2, 14.0, 1.0)]

    got, source = run_mix(heard, vocal, embedder, facecam=[0, 0, 40, 40], motion=character_mouth)
    text = " ".join(word["w"] for word in got)
    check("game dialogue is rejected even when the facecam mouth moves",
          "Drive" not in text and "garage" not in text and "Jump" not in text)

    duo = [{"w": "Jump", "s": 0.2, "e": 2.2}, {"w": "again", "s": 4.2, "e": 6.4},
           {"w": "Drive", "s": 8.2, "e": 10.4}]
    long = vocal_from([(4, 1.0), (4, 1.0), (4, 0.0)])
    got, source = run_mix(duo, long, embedder, creator="fresh1", facecam=[0, 0, 20, 20],
                          motion=lambda *_: [(0.4, 12.0, 1.0), (1.4, 12.0, 1.0),
                                             (4.6, 12.0, 1.0), (5.6, 12.0, 1.0),
                                             (8.6, 12.0, 1.0), (9.6, 12.0, 1.0)])
    text = " ".join(word["w"] for word in got)
    saved = voice.load_print("fresh1")
    check("two matching mouth stretches learn the voice and the other voice is left out",
          source == "attributed" and "Jump" in text and "again" in text and "Drive" not in text
          and saved and saved["confirmed"])

    trigger = [{"w": "clip", "s": 0.2, "e": 0.6}, {"w": "that", "s": 0.7, "e": 2.4},
               {"w": "Jump", "s": 3.0, "e": 5.2}]
    got, source = run_mix(trigger, vocal_from([(6, 1.0)]), embedder, creator="trig01")
    text = " ".join(word["w"] for word in got)
    check("the trigger phrase is not captioned, and the same voice after it is",
          "clip" not in text and "that" not in text and "Jump" in text and source == "attributed"
          and voice.load_print("trig01")["confirmed"])

    got, source = run_mix(heard, vocal, embedder, creator="none01", audible=True)
    text = " ".join(word["w"] for word in got)
    check("plain audio captions are opt-in and are not a streamer quote",
          source == "audible" and "Drive" in text and "Jump" in text and speaker.hook(make_clip()) == "")
    got, source = run_mix(heard, vocal, embedder, creator="none02", audible=False)
    check("without that setting an unknown voice is not captioned", got == [] and source == "mixed")


def mix_wav(path, parts):
    import soundfile as sf
    audio = np.concatenate(parts)
    tone = 0.10 * np.sin(2 * np.pi * 1000 * np.arange(len(audio)) / 16000)
    mixed = np.clip(0.8 * audio + tone, -1, 1).astype(np.float32)
    up = np.interp(np.linspace(0, len(mixed) - 1, int(len(mixed) * 44100 / 16000)),
                   np.arange(len(mixed)), mixed).astype(np.float32)
    sf.write(path, np.column_stack([up, up]), 44100)


def test_real_models():
    root = Path(work.name)
    streamer = say(root / "slt.wav", "slt", "That jump was close. We made it across the bridge.")
    character = say(root / "rms.wav", "rms", "Drive to the garage. The next checkpoint is ahead.")
    check("the voice tools download", voice.ensure() and voice.ready())
    voice.remember("real01", streamer, confirmed=True)
    gap = np.zeros(int(0.8 * 16000), np.float32)
    sequential = root / "sequential.wav"
    mix_wav(sequential, [streamer, gap, character])
    split = len(streamer) / 16000
    end = split + 0.8 + len(character) / 16000
    heard = [{"w": "Jump", "s": 0.2, "e": 1.0}, {"w": "close", "s": 1.1, "e": split - 0.15},
             {"w": "Drive", "s": split + 1.0, "e": split + 1.6},
             {"w": "garage", "s": split + 1.8, "e": end - 0.2}]
    got, source = voice.caption_mix(make_job("real01"), make_clip(end=end), sequential, 0, end, hear=lambda _audio: heard)
    text = " ".join(word["w"] for word in got)
    check("real separation keeps the enrolled voice and rejects the character",
          source == "attributed" and "Jump" in text and "close" in text and "Drive" not in text and "garage" not in text)

    n = min(len(streamer), len(character))
    both = root / "overlap.wav"
    mix_wav(both, [0.7 * streamer[:n] + 0.7 * character[:n]])
    overlap_words = [{"w": "Jump", "s": 0.2, "e": 1.0}, {"w": "Drive", "s": 1.1, "e": max(2.2, n / 16000 - 0.2)}]
    got, source = voice.caption_mix(make_job("real01"), make_clip(end=n / 16000), both, 0, n / 16000,
                                    hear=lambda _audio: overlap_words)
    text = " ".join(word["w"] for word in got)
    check("voices on top of each other are not credited to the streamer",
          "Jump" not in text and "Drive" not in text and source == "mixed")

    video = root / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=12",
                    "-i", str(sequential), "-map", "0:v", "-map", "1:a", "-shortest",
                    "-filter_threads", "1", "-threads", "1", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", str(video)], check=True, timeout=40)
    import soundfile as sf
    dur = len(sf.read(sequential, dtype="float32")[0]) / 44100
    render.install_fonts()
    with ctx.as_user("voice01"):
        made = jobs.create({"type": "file", "name": "Synthetic mixed stream", "path": str(video)},
                           {"layout": "full_gameplay"}, enqueue=False)
        made.update(source_path=str(video), width=320, height=180, duration=dur, game="gta6", creator="real01")
        made_clip = make_clip(end=min(8.0, dur - 0.2), facecam_checked=True, style="clean",
                              evidence="visual", peak_sec=1.0)
        made_clip["id"] = "voice"
        made["clips"].append(made_clip)
        kept, kind = voice.caption_mix(made, made_clip, video, 0, made_clip["end"], hear=lambda _audio: [
            {"w": "Jump", "s": 0.2, "e": 1.0}, {"w": "close", "s": 1.1, "e": min(2.8, split - 0.1)},
            {"w": "Drive", "s": split + 1.0, "e": split + 1.5},
            {"w": "garage", "s": split + 1.7, "e": min(made_clip["end"] - 0.15, split + 3.0)}])
        with patch.object(speaker, "captions", return_value=(kept, kind)), \
                patch.object(brain, "english_captions", side_effect=lambda words, *a, **k: words):
            jobs.render_one(made, made_clip, [])
    ass_path = Path(made["dir"]) / "clips" / "voice.ass"
    ass = ass_path.read_text(encoding="utf-8") if ass_path.exists() else ""
    out = Path(made["dir"]) / "clips" / "voice.mp4"
    strength, rms = _tone(out) if out.exists() else (0.0, 0.0)
    burned = " ".join(word["w"] for word in kept)
    check("the rendered clip keeps the live mix and burns only the enrolled words",
          made_clip["status"] == "done" and made_clip.get("audio_source") == "programme"
          and "Jump" in burned and "Drive" not in burned and "Drive" not in ass and "Jump" in ass
          and made_clip.get("hook") == "" and made_clip.get("title") == "A racing finish"
          and rms > 800 and strength > 500)


def _tone(path):
    wav = Path(work.name) / "heard.wav"
    media.extract_audio(path, wav)
    audio = media.load_audio(wav).astype(np.float32)
    wav.unlink(missing_ok=True)
    if len(audio) < 8000:
        return 0.0, 0.0
    chunk = audio[len(audio) // 3: len(audio) // 3 + 16000]
    spec = np.abs(np.fft.rfft(chunk * np.hanning(len(chunk))))
    freqs = np.fft.rfftfreq(len(chunk), 1 / 16000)
    pick = (freqs > 970) & (freqs < 1030)
    return (float(spec[pick].max()) if pick.any() else 0.0), float(np.sqrt(np.mean(chunk ** 2)))


def main():
    test_policy()
    test_real_models()
    return bool(fails)


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        work.cleanup()
