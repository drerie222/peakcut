"""Measure local ways of pulling a streamer out of a mixed gaming track.

Everything here is synthetic: ffmpeg tones and flite voices. Nothing is downloaded.
The production clip path does not run these probes. They are here to show why a
confidence score, a centre split or a dialogue filter cannot decide who spoke,
and what they cost on two CPUs.

    taskset -c 0,1 python tests/eval_mixed_speech.py
"""
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
sys.path.insert(0, ".")


def run(cmd, timeout=60):
    subprocess.run(cmd, check=True, timeout=timeout)


def read_pcm(path):
    import soundfile as sf
    audio, rate = sf.read(path, dtype="float32", always_2d=True)
    return audio, int(rate)


def voice(root, name, who, text):
    path = root / f"{name}.wav"
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"flite=voice={who}:text={text}",
         "-ar", "16000", "-ac", "1", str(path)])
    audio, rate = read_pcm(path)
    return np.asarray(audio[:, 0], dtype=np.float32), rate


def frame_pitch(mono, rate):
    """Median pitch of voiced frames, and how steadily that pitch holds."""
    frame, hop = int(0.04 * rate), int(0.02 * rate)
    lo, hi = max(1, int(rate / 350)), int(rate / 70)
    pitches = []
    for start in range(0, len(mono) - frame, hop):
        seg = mono[start:start + frame].astype(np.float64)
        seg -= seg.mean()
        energy = float(np.sqrt(np.mean(seg ** 2)))
        if energy < 0.02:
            continue
        corr = np.correlate(seg, seg, mode="full")[frame - 1:]
        corr /= (corr[0] + 1e-12)
        lag = lo + int(np.argmax(corr[lo:hi]))
        if corr[lag] > 0.35:
            pitches.append(rate / lag)
    if not pitches:
        return {"frames": 0, "hz": None, "spread": None}
    values = np.asarray(pitches)
    return {"frames": int(len(values)), "hz": round(float(np.median(values)), 1),
            "spread": round(float(np.std(values)), 1)}


def band(mono, rate, hz, width=30):
    if len(mono) < rate:
        return 0.0
    chunk = mono[:rate].astype(np.float64)
    spec = np.abs(np.fft.rfft(chunk * np.hanning(len(chunk))))
    freqs = np.fft.rfftfreq(len(chunk), 1 / rate)
    pick = (freqs > hz - width) & (freqs < hz + width)
    return float(spec[pick].max()) if pick.any() else 0.0


def main():
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="pc-mix-eval-") as work:
        os.environ.update(PEAKCUT_DATA=work, PEAKCUT_ASR_URL="", PEAKCUT_AI_KEY="", PEAKCUT_AI_KEY_FILE="")
        from studio import speaker

        root = Path(work)
        streamer, rate = voice(root, "streamer", "slt", "That jump was close. We made it across.")
        character, _ = voice(root, "character", "rms", "Drive to the garage. The next checkpoint is ahead.")
        delay = int(1.4 * rate)
        size = max(len(streamer), len(character) + delay)
        streamer_pad = np.pad(streamer, (0, size - len(streamer)))
        character_pad = np.pad(character, (delay, size - delay - len(character)))
        centre = 0.5 * (streamer_pad + character_pad)
        # A centre mix copies the same sound to both ears. Left minus right is then silence,
        # so a stereo trick cannot tell the streamer from the character.
        stereo_path = root / "centre.wav"
        import soundfile as sf
        sf.write(stereo_path, np.column_stack([centre, centre]), rate)
        stereo, _ = read_pcm(stereo_path)
        side = float(np.max(np.abs(stereo[:, 0] - stereo[:, 1])))
        labels_same = bool(np.array_equal(centre, 0.5 * (character_pad + streamer_pad)))
        decision = time.perf_counter()
        for _ in range(1000):
            speaker.mix_words()
        decision_us = (time.perf_counter() - decision) / 1000 * 1e6

        streamer_pitch = frame_pitch(streamer, rate)
        character_pitch = frame_pitch(character, rate)
        overlap = frame_pitch(0.5 * (streamer[:min(len(streamer), len(character))]
                                    + character[:min(len(streamer), len(character))]), rate)
        # A gate that accepts "one steady voice" would accept the character alone.
        one_voice = bool(streamer_pitch["hz"] and character_pitch["hz"] and streamer_pitch["spread"] is not None
                         and character_pitch["spread"] < 40 and streamer_pitch["spread"] < 40)

        tone = 0.45 * np.sin(2 * np.pi * 1000 * np.arange(rate * 4) / rate).astype(np.float32)
        spoken = np.pad(streamer, (0, len(tone) - len(streamer))) if len(streamer) < len(tone) else streamer[:len(tone)]
        mixed = (0.55 * tone + 0.25 * spoken).astype(np.float32)
        before = band(mixed, rate, 1000)
        mix_path = root / "mix.wav"
        enhanced = root / "enhanced.wav"
        sf.write(mix_path, np.column_stack([mixed, mixed]), rate)
        enhance_started = time.perf_counter()
        try:
            run(["ffmpeg", "-v", "error", "-y", "-i", str(mix_path), "-af", "dialoguenhance",
                 "-ar", "16000", "-ac", "1", str(enhanced)], timeout=30)
            after_audio, after_rate = read_pcm(enhanced)
            after = band(np.asarray(after_audio[:, 0], dtype=np.float32), after_rate, 1000)
            enhance = {"ok": True, "seconds": round(time.perf_counter() - enhance_started, 3),
                       "tone_before": round(before, 1), "tone_after": round(after, 1),
                       "tone_ratio": round(after / before, 3) if before else None}
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            enhance = {"ok": False, "seconds": round(time.perf_counter() - enhance_started, 3), "error": str(exc)[-200:]}

        asr = None
        try:
            from studio import transcribe
            if transcribe.model_ready():
                pcm = np.rint(np.clip(centre, -1, 1) * 32767).astype(np.int16)
                words = transcribe.transcribe(pcm)
                asr = " ".join(word["w"] for word in words)
        except Exception as exc:  # the model is optional for this measurement
            asr = f"not run ({exc.__class__.__name__})"

        affinity = "0-1"
        try:
            affinity = next(line.split(":", 1)[1].strip() for line in Path("/proc/self/status").read_text().splitlines()
                            if line.startswith("Cpus_allowed_list:"))
        except (OSError, StopIteration):
            pass
        elapsed = time.perf_counter() - started
        usage = resource.getrusage(resource.RUSAGE_SELF)
        children = resource.getrusage(resource.RUSAGE_CHILDREN)
        report = {
            "cpus_visible": os.cpu_count(),
            "cpus_allowed": affinity,
            "elapsed_s": round(elapsed, 3),
            "decision_us": round(decision_us, 3),
            "side_channel_peak": side,
            "labels_do_not_change_the_mix": labels_same,
            "streamer_pitch": streamer_pitch,
            "character_pitch": character_pitch,
            "overlapped_pitch": overlap,
            "one_steady_voice_would_accept_a_character": one_voice,
            "dialoguenhance": enhance,
            "mixed_asr": asr,
            "production_words": speaker.mix_words()[0],
            "production_source": speaker.mix_words()[1],
            "self_max_rss_kib": usage.ru_maxrss,
            "child_max_rss_kib": children.ru_maxrss,
        }
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
