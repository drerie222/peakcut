"""A gaming clip with one mixed track keeps that sound and does not invent a speaker.

The pictures and the voices are made here with ffmpeg. No downloaded stream, no model download.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np

work = tempfile.TemporaryDirectory(prefix="pc-mixed-audio-")
os.environ.update(PEAKCUT_DATA=work.name, DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_LOW_RESOURCE="1",
                  PEAKCUT_OUT_FPS="12", PEAKCUT_AI_KEY="", PEAKCUT_AI_KEY_FILE="", PEAKCUT_AI_MODELS="",
                  PEAKCUT_ASR_URL="", PEAKCUT_VOICE="0", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
sys.path.insert(0, ".")
from studio import brain, ctx, jobs, media, render, speaker, transcribe

fails = []
GAME_HZ = 1000


def check(name, condition):
    print(("PASS " if condition else "FAIL ") + name, flush=True)
    if not condition:
        fails.append(name)


def centre_mix():
    rate = 16000
    t = np.arange(rate * 2) / rate
    streamer = np.sin(2 * np.pi * 180 * t)
    character = np.sin(2 * np.pi * 240 * t + 0.4)
    left = right = 0.5 * (streamer + character)
    swapped = 0.5 * (character + streamer)
    return left, right, swapped


def fixture(path):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=12",
                    "-f", "lavfi", "-i", f"sine=frequency={GAME_HZ}:sample_rate=48000",
                    "-f", "lavfi", "-i", "flite=voice=slt:text=That jump was close",
                    "-filter_complex",
                    "[1:a]volume=0.45,atrim=0:5[tone];[2:a]volume=0.2,apad=whole_dur=5[voice];"
                    "[tone][voice]amix=inputs=2:duration=longest:normalize=0[a]",
                    "-map", "0:v", "-map", "[a]", "-t", "5", "-filter_threads", "1", "-threads", "1",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(path)],
                   check=True, timeout=40)


def tone_strength(path, hz):
    wav = Path(work.name) / f"{path.stem}-heard.wav"
    media.extract_audio(path, wav)
    audio = media.load_audio(wav).astype(np.float32)
    wav.unlink(missing_ok=True)
    if len(audio) < 8000:
        return 0.0, 0.0
    chunk = audio[len(audio) // 3: len(audio) // 3 + 16000]
    if len(chunk) < 8000:
        chunk = audio[:16000]
    spec = np.abs(np.fft.rfft(chunk * np.hanning(len(chunk))))
    freqs = np.fft.rfftfreq(len(chunk), 1 / 16000)
    pick = (freqs > hz - 30) & (freqs < hz + 30)
    strength = float(spec[pick].max()) if pick.any() else 0.0
    rms = float(np.sqrt(np.mean(chunk ** 2)))
    return strength, rms


def make_job(path, mic):
    job = jobs.create({"type": "file", "name": "Synthetic mixed stream", "path": str(path)},
                      {"layout": "full_gameplay"}, enqueue=False)
    job.update(source_path=str(path), width=320, height=180, duration=5, game="gta6", game_mic_track=mic)
    clip = dict(id=f"mix{mic}", status="queued", start=0.2, end=4.6, score=88, title="A racing finish",
                description="", hashtags=[], hook='"I GOT YOU"', layout="full_gameplay", captions=True,
                style="clean", evidence="visual", peak_sec=2.0, facecam_checked=True)
    job["clips"].append(clip)
    return job, clip


def render_mixed(path, mic):
    job, clip = make_job(path, mic)
    heard = [{"s": 0.5, "e": 0.9, "w": "Jump", "c": 0.99}, {"s": 0.9, "e": 1.2, "w": "was", "c": 0.99},
             {"s": 1.2, "e": 1.6, "w": "close", "c": 0.97}, {"s": 1.6, "e": 2.1, "w": "Drive", "c": 0.95}]
    with (patch.object(transcribe, "transcribe", side_effect=AssertionError("mixed audio must not be transcribed")),
          patch.object(brain, "english_captions", side_effect=AssertionError("mixed words must not be rewritten"))):
        jobs.render_one(job, clip, heard)
    ass_path = Path(job["dir"]) / "clips" / f"{clip['id']}.ass"
    ass = ass_path.read_text(encoding="utf-8") if ass_path.exists() else ""
    out = Path(job["dir"]) / "clips" / f"{clip['id']}.mp4"
    return clip, ass, out


def main():
    left, right, swapped = centre_mix()
    check("two centre-panned voices leave no side signal that could name the streamer",
          float(np.max(np.abs(left - right))) < 1e-6 and np.array_equal(left, swapped))
    check("the render keeps the first audio stream and does not substitute another",
          render.soundtrack_args() == ["-map", "0:a:0"])
    check("a mixed track produces no words, before any model is asked", speaker.mix_words() == ([], "mixed"))

    bare = {"kind": "video", "game": "gta6", "source": {"type": "file"}, "game_mic_track": 0}
    clip = {"start": 0, "end": 4, "layout": "full_gameplay"}
    with patch.object(transcribe, "transcribe", side_effect=AssertionError("mixed audio must not be transcribed")):
        words, source = speaker.captions(bare, clip, Path("/no/such.ts"), 0)
    check("captions for a mixed file never call the speech model", words == [] and source == "mixed")
    check("a quoted hook is still refused on that clip", speaker.hook({"hook": '"Drive to the garage"'}) == "")

    source_path = Path(work.name) / "mixed.mp4"
    fixture(source_path)
    streams = media.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                         "-of", "csv=p=0", str(source_path)], timeout=10).split()
    check("the fixture is a single mixed track, the shape most streams have", len(streams) == 1)

    render.install_fonts()
    with ctx.as_user("mixed01"):
        mixed, ass, out = render_mixed(source_path, 0)
        strength, rms = tone_strength(out, GAME_HZ) if out.exists() else (0.0, 0.0)
        check("one mixed track is rendered with its live sound, not silence and not a vocal stem",
              mixed["status"] == "done" and mixed.get("speech_source") == "mixed"
              and mixed.get("audio_source") == "programme" and mixed.get("hook") == ""
              and rms > 1000 and strength > 1000)
        check("confident words from the mix are not burned in as the streamer",
              "Jump" not in ass and "Drive" not in ass and ",Cap," not in ass)

        missing, miss_ass, miss_out = render_mixed(source_path, 2)
        miss_strength, miss_rms = tone_strength(miss_out, GAME_HZ) if miss_out.exists() else (0.0, 0.0)
        check("a microphone that is not in the file does not drop the live mix or borrow its words",
              missing["status"] == "done" and missing.get("speech_source") == "mic_unavailable"
              and missing.get("audio_source") == "programme" and miss_rms > 1000 and miss_strength > 1000
              and "Jump" not in miss_ass and "Drive" not in miss_ass)
    return bool(fails)


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        work.cleanup()
