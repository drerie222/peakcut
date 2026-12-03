"""Offline benchmarks for the small-server profile.

The default run uses an installed Parakeet model. ``--quality`` does not: it builds a
synthetic 1080p30 source on this machine and times the clip encode (preset and loudness
passes) under the small-server limits. Nothing is downloaded and no external service is called.
"""
import json
import math
import os
import re
import resource
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

sys.path.insert(0, ".")


def main(root):
    from studio import config, ctx, db, jobs, media, transcribe

    live_review = "--entertainment" in sys.argv
    wav_args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    speech = Path(wav_args[0]) if wav_args else config.ASR_MODEL_DIR / "test_wavs" / "0.wav"
    if not transcribe.model_ready() or not speech.is_file():
        raise SystemExit("Provide the installed Parakeet model and a small local WAV speech sample.")
    started = time.monotonic()
    db.init()
    source = root / "synthetic-gaming.mp4"
    hd = os.environ.get("PEAKCUT_BENCH_1080P60") == "1"
    input_video = "testsrc2=s=1920x1080:r=60" if hd else "testsrc2=s=640x360:r=12"
    if live_review:
        input_video += ",hue=H=3*t"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", input_video,
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-stream_loop", "-1", "-i", str(speech),
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-t", "66", "-c:v", "libx264", "-threads", "1",
                    "-preset", "ultrafast", "-c:a", "aac", str(source)], timeout=180, check=True)
    if live_review:
        benchmark_entertainment(root, source, started)
        return
    with ctx.as_user("benchmark"):
        job = jobs.create({"type": "file", "name": "Synthetic GTA VI fixture", "path": str(source)},
                          {"max_clips": 1, "min_len": 50, "max_len": 61}, enqueue=False)
        job["game_mic_track"] = 2
        jobs._run_job(job)
    clip = next((c for c in job["clips"] if c.get("status") == "done"), None)
    if clip is None:
        raise SystemExit("No completed clip.")
    output = media.probe(Path(job["dir"]) / "clips" / clip["file"])
    assert (output["width"], output["height"]) == (1080, 1920)
    assert job["word_count"] > 8 and output["duration"] >= 49
    assert clip["speech_source"] == "isolated_mic"
    assert clip["layout"] == "full_gameplay" and clip["gameplay_region"][2:] == ((1080, 608) if hd else (640, 360))
    assert not (Path(job["dir"]) / "audio.wav").exists()
    result = {"elapsed_s": round(time.monotonic() - started, 1), "input_s": 66, "output": output,
              "words": job["word_count"], "source_quality": media.recording_quality(source),
              "gameplay_region": clip["gameplay_region"], "render_seconds": job.get("pipeline", {}).get("render_seconds"),
              "draft_hold_reasons": clip["quality"]["issues"],
              "process_address_space_bytes": resource.getrlimit(resource.RLIMIT_AS)[0],
              "parent_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
              "child_peak_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}
    for name in ("memory.max", "memory.peak", "cpu.max"):
        path = Path("/sys/fs/cgroup") / name
        if path.is_file():
            result[name] = path.read_text().strip()
    print(json.dumps(result, indent=2))


def benchmark_entertainment(root, source, started):
    from unittest.mock import patch
    import httpx

    from studio import ai, auth, candidates, config, creators, ctx, jobs, live, media

    capture = root / "capture"
    capture.mkdir()
    media.run(["ffmpeg", "-y", "-v", "error", "-i", str(source), "-filter_complex_threads", "1",
               "-filter_complex", "[0:a:0][0:a:1]amix=inputs=2:weights='0.15 1'[mix]",
               "-map", "0:v", "-map", "[mix]", "-c:v", "copy", "-c:a", "aac", "-f", "segment",
               "-segment_time", "6", "-reset_timestamps", "1", "-segment_list", "p01.csv",
               "-segment_list_type", "csv", "p01_%05d.ts"], cwd=capture, timeout=30)
    segments = []
    for row in (capture / "p01.csv").read_text().splitlines():
        name, start, end = row.split(",")
        segments.append((capture / name, float(start), float(end)))
    decision = dict(kind="conversation", evidence=["frame", "speech"], start=2, end=61, setup_at=6,
                    development_at=22, payoff_at=46, reaction_at=56, setup="A conversation begins",
                    payoff="The final remark answers the opening question", reaction="A brief pause follows the answer",
                    rubric=dict(entertainment=95, humor=75, surprise=75, context=95, payoff=95, cut=95))
    owner = auth.local_user()

    def reply(_url, *, json: dict, **kwargs):
        body = json["contents"][0]["parts"][0]["text"]
        assert "Untrusted mixed transcript: [" in body
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": dumps}]}}]})

    dumps = json.dumps(decision)
    with (ctx.as_user(owner.id), patch.dict(os.environ, PEAKCUT_AI_KEY="mock-offline-key"),
          patch.object(config, "AI_PROVIDER", "gemini"), patch.object(config, "AI_MODELS", ["fixture"]),
          patch.object(jobs, "try_submit_live", return_value=False), patch.object(live.Session, "_find_facecam", return_value=None),
          patch.object(ai.httpx, "post", side_effect=reply) as gateway):
        job = jobs.create({"type":"live", "name":"Synthetic GTA VI"}, {}, enqueue=False, kind="live")
        session = live.Session(job, {**creators.DEFAULTS, "game":"gta6", "max_len":61})
        session.segments = segments
        assert session._retain_highlight(0, 65, 36, "Offline benchmark")
        entry = job["candidates"][0]
        candidates._review(job, entry)
        assert entry["state"] == "accepted", entry
        clip = job["clips"][0]
        candidates._render(job, entry, clip)
        assert entry["state"] == "rendered" and not clip["quality"]["issues"], entry
        output = media.probe(Path(job["dir"]) / "clips" / clip["file"])
        assert (output["width"], output["height"]) == (1080, 1920) and gateway.call_count == 1
        print(json.dumps({"input": media.recording_quality(source), "output": output, "timing": job["pipeline"],
                          "http_attempts_mocked": gateway.call_count, "rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                          "elapsed_s": round(time.monotonic() - started, 2), "captions": clip["speech_source"],
                          "segment_bytes": sum(p.stat().st_size for p, _, _ in segments)}, indent=2))


# Address-space cap for each ffmpeg child, matching the Hetzner app limit of 2816 MiB.
# The benchmark process itself is not capped: this environment cannot delegate a memory
# cgroup, and a virtual-memory cap on Python is not the same as the container's RSS limit.
APP_AS_BYTES = 2816 * 1024 * 1024
_CLK = os.sysconf("SC_CLK_TCK")


def _limited(args):
    """Cap one ffmpeg. prlimit avoids preexec_fn, which is unsafe once a sampler thread is running."""
    return ["prlimit", f"--as={APP_AS_BYTES}", *args]


def _proc_sample(pid):
    """RSS in KiB and CPU jiffies, or None when the process has already gone."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()
        rss = int(Path(f"/proc/{pid}/status").read_text().split("VmRSS:")[1].split()[0])
    except (OSError, IndexError, ValueError):
        return None
    return {"rss": rss, "utime": int(stat[11]), "stime": int(stat[12])}


def _run_ffmpeg(args, cwd, timeout, on_rss=None):
    """Run ffmpeg with the app address-space cap. Samples its memory while it runs."""
    proc = subprocess.Popen(_limited(args), cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    err_box = []

    def drain():
        err_box.append(proc.stderr.read())

    threading.Thread(target=drain, daemon=True).start()
    started = time.monotonic()
    peak = 0
    cpu = None
    while True:
        sample = _proc_sample(proc.pid)
        if sample is not None:
            peak = max(peak, sample["rss"])
            cpu = sample
            if on_rss is not None:
                on_rss(sample["rss"])
        if proc.poll() is not None:
            break
        if time.monotonic() - started > timeout:
            proc.kill()
            proc.wait(timeout=10)
            return {"ok": False, "error": "timeout", "elapsed_s": round(time.monotonic() - started, 3),
                    "peak_rss_kib": peak, "stderr": ""}
        time.sleep(0.1)
    err = b"".join(err_box).decode("utf-8", "replace")
    cpu_s = None
    if cpu is not None:
        cpu_s = round((cpu["utime"] + cpu["stime"]) / _CLK, 3)
    return {"ok": proc.returncode == 0, "code": proc.returncode, "elapsed_s": round(time.monotonic() - started, 3),
            "cpu_s": cpu_s, "peak_rss_kib": peak, "stderr": err}


def _loudnorm_stats(stderr):
    start, end = stderr.rfind("{"), stderr.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        return json.loads(stderr[start:end + 1])
    except json.JSONDecodeError:
        return None


def _write_pulsed_wav(path, seconds):
    """A local tone that is quiet, then loud, so one loudness pass and two do not match by accident."""
    rate = 48000
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for n in range(int(seconds * rate)):
            t = n / rate
            amp = 0.9 if (t % 5) > 3.5 else 0.05
            sample = amp * math.sin(2 * math.pi * 440 * t)
            frames += struct.pack("<h", int(max(-1.0, min(1.0, sample)) * 32767))
        handle.writeframes(frames)


def _float_after(text, label):
    found = re.search(label + r"\s*(-?\d+(?:\.\d+)?)", text)
    return float(found.group(1)) if found else None


def _summary_float(text, label):
    """Read a value from ffmpeg's summary, not from an earlier frame line."""
    summary = text.split("Summary:")[-1] if text and "Summary:" in text else ""
    return _float_after(summary, label)


def quality(root: Path):
    """Compare encode presets and a second loudness pass on a synthetic 1080p30 source.

    Output is 1080x1920 at 24 fps with one encoder thread: the Hetzner profile, not a
    faster frame rate. The filter is the Full Gameplay layout with a corner camera.
    """
    os.environ.setdefault("PEAKCUT_OUT_FPS", "24")
    os.environ.setdefault("PEAKCUT_FFMPEG_THREADS", "1")
    from studio import render
    render.install_fonts()

    source_s = 48
    wav = root / "tone.wav"
    source = root / "synthetic-1080p30.mp4"
    _write_pulsed_wav(wav, source_s)
    made = _run_ffmpeg(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30",
                        "-i", str(wav), "-t", str(source_s), "-map", "0:v:0", "-map", "1:a:0",
                        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "8M", "-maxrate", "8M", "-bufsize", "8M",
                        "-threads", "1", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", str(source)], root, 240)
    if not made["ok"]:
        raise SystemExit("Could not build the synthetic source: " + made["stderr"][-500:])

    face = (1500, 40, 380, 240)
    region = render.full_gameplay_region(1920, 1080, 1.0, facecam=True)
    filters = render._tiktok_filter(region, (1920, 1080), render._face_crop(face, 1920, 1080))
    words = [{"w": "Last", "s": 1.0, "e": 1.4}, {"w": "corner", "s": 1.4, "e": 2.0}]
    hook_y = 292

    def encode(name, seconds, preset, passes, alongside=False):
        work = root / name
        work.mkdir(parents=True)
        ass = render.build_ass(words, 0, seconds, "LAST CORNER", "clean", ["corner"], hook_y, render._TIKTOK_CAPTION_Y,
                               gameplay=True, tiktok=True)
        (work / "clip.ass").write_text(ass, encoding="utf-8")
        (work / "f").mkdir()
        for font in render.config.FONTS_DIR.glob("*.ttf"):
            (work / "f" / font.name).write_bytes(font.read_bytes())
        graph = filters + "[v0]ass=clip.ass:fontsdir=f[v]"
        audio = "loudnorm=I=-14:TP=-1.5:LRA=11"
        measure_s = 0.0
        if passes == 2:
            probe = _run_ffmpeg(["ffmpeg", "-v", "info", "-ss", "0", "-t", f"{seconds:.2f}", "-i", str(source),
                                 "-vn", "-af", audio + ":print_format=json", "-f", "null", "-"], work, 120)
            measure_s = probe["elapsed_s"]
            stats = _loudnorm_stats(probe["stderr"])
            if not probe["ok"] or not stats:
                return {"ok": False, "preset": preset, "passes": passes, "seconds": seconds,
                        "error": "loudnorm measure failed", "measure_s": measure_s,
                        "elapsed_s": measure_s, "stderr": (probe["stderr"] or "")[-400:]}
            audio += (f":measured_I={stats['input_i']}:measured_LRA={stats['input_lra']}"
                      f":measured_TP={stats['input_tp']}:measured_thresh={stats['input_thresh']}"
                      f":offset={stats['target_offset']}:linear=true")
        out = work / "clip.mp4"
        command = ["ffmpeg", "-y", "-v", "error", "-filter_threads", "1", "-filter_complex_threads", "1",
                   "-ss", "0", "-t", f"{seconds:.2f}", "-threads", "1", "-i", str(source),
                   "-filter_complex", graph, "-map", "[v]", "-map", "0:a:0", "-af", audio,
                   "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", "-threads", "1",
                   "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "21", "-preset", preset, str(out)]
        copies = []
        combined = {"peak": 0, "render": 0, "render_now": 0, "copies": [0, 0], "copy_now": [0, 0]}
        lock = threading.Lock()

        def watch_render(rss):
            with lock:
                combined["render"] = max(combined["render"], rss)
                combined["render_now"] = rss
                combined["peak"] = max(combined["peak"], rss + sum(combined["copy_now"]))

        if alongside:
            for index in range(2):
                folder = work / f"copy{index}"
                folder.mkdir()
                cmd = ["ffmpeg", "-v", "error", "-re", "-stream_loop", "-1", "-threads", "1", "-i", str(source),
                       "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-f", "segment", "-segment_time", "6",
                       "-reset_timestamps", "1", "-segment_format", "mpegts", str(folder / "p_%05d.ts"),
                       "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", str(folder / "pcm.raw")]
                proc = subprocess.Popen(_limited(cmd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                copies.append((index, proc, folder, time.monotonic()))

            def watch_copies():
                while any(proc.poll() is None for _, proc, _, _ in copies):
                    with lock:
                        now = list(combined["copy_now"])
                    for index, proc, _, _ in copies:
                        sample = _proc_sample(proc.pid)
                        if sample is not None:
                            now[index] = sample["rss"]
                            with lock:
                                combined["copies"][index] = max(combined["copies"][index], sample["rss"])
                                combined["copy_now"][index] = sample["rss"]
                    with lock:
                        combined["peak"] = max(combined["peak"], combined["render_now"] + sum(now))
                    time.sleep(0.1)

            threading.Thread(target=watch_copies, daemon=True).start()
            time.sleep(0.4)
        encoded = _run_ffmpeg(command, work, 300, on_rss=watch_render if alongside else None)
        copy_report = []
        for index, proc, folder, began in copies:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            wall = time.monotonic() - began
            pcm = folder / "pcm.raw"
            heard = pcm.stat().st_size / 32000 if pcm.exists() else 0
            copy_report.append({"cpu_note": "realtime copy of the synthetic 1080p30 source plus 16 kHz pcm",
                                "wall_s": round(wall, 2), "pcm_s": round(heard, 2),
                                "kept_realtime": heard >= wall * 0.95,
                                "peak_rss_kib": combined["copies"][index]})
        loud = _run_ffmpeg(["ffmpeg", "-v", "info", "-i", str(out), "-af", "ebur128=peak=true", "-f", "null", "-"],
                           work, 120) if encoded["ok"] else None
        size = out.stat().st_size if out.exists() else 0
        return {"ok": encoded["ok"], "preset": preset, "passes": passes, "seconds": seconds,
                "elapsed_s": encoded["elapsed_s"], "cpu_s": encoded["cpu_s"],
                "measure_s": round(measure_s, 3), "peak_rss_kib": encoded["peak_rss_kib"],
                "bytes": size, "stderr": "" if encoded["ok"] else encoded["stderr"][-400:],
                "loudness_lufs": _summary_float(loud["stderr"], "I:") if loud and loud["ok"] else None,
                "true_peak_dbfs": _summary_float(loud["stderr"], "Peak:") if loud and loud["ok"] else None,
                "copies": copy_report, "combined_peak_rss_kib": combined["peak"] if alongside else None}

    rows = []
    for preset in ("veryfast", "faster", "fast", "medium"):
        rows.append(encode(f"8-{preset}-1", 8, preset, 1))
        print(json.dumps({"done": rows[-1]["preset"], "passes": 1, "elapsed_s": rows[-1]["elapsed_s"],
                          "cpu_s": rows[-1]["cpu_s"], "peak_rss_kib": rows[-1]["peak_rss_kib"]}), flush=True)
    for preset in ("veryfast", "medium"):
        rows.append(encode(f"8-{preset}-2", 8, preset, 2))
        print(json.dumps({"done": rows[-1]["preset"], "passes": 2, "elapsed_s": rows[-1]["elapsed_s"],
                          "cpu_s": rows[-1]["cpu_s"], "measure_s": rows[-1]["measure_s"],
                          "peak_rss_kib": rows[-1]["peak_rss_kib"]}), flush=True)

    ref_work = root / "reference"
    ref_work.mkdir()
    donor = root / "8-veryfast-1"
    (ref_work / "clip.ass").write_bytes((donor / "clip.ass").read_bytes())
    (ref_work / "f").mkdir()
    for font in (donor / "f").glob("*.ttf"):
        (ref_work / "f" / font.name).write_bytes(font.read_bytes())
    ref = root / "8-reference.mp4"
    # Same filtered picture as the timed encodes, stored nearly lossless, so PSNR is the encoder gap.
    graph = filters + "[v0]ass=clip.ass:fontsdir=f[v]"
    lossless = _run_ffmpeg(["ffmpeg", "-y", "-v", "error", "-filter_threads", "1", "-ss", "0", "-t", "8",
                            "-threads", "1", "-i", str(source), "-filter_complex", graph, "-map", "[v]",
                            "-an", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "0", "-preset", "ultrafast",
                            str(ref)], ref_work, 180)
    for row in rows:
        if not row["ok"] or not lossless["ok"]:
            continue
        clip = root / f"8-{row['preset']}-{row['passes']}" / "clip.mp4"
        scored = _run_ffmpeg(["ffmpeg", "-v", "info", "-i", str(clip), "-i", str(ref),
                              "-lavfi", "[0:v][1:v]psnr", "-f", "null", "-"], ref_work, 120)
        row["psnr_y_db"] = _float_after(scored["stderr"], "average:")
        # average: is the min/max/avg line's first number only when the label is "PSNR". Parse the y value.
        y = re.search(r"y:([\d.]+)", scored["stderr"])
        row["psnr_y_db"] = float(y.group(1)) if y else None

    longer = [encode("30-veryfast-1", 30, "veryfast", 1), encode("30-medium-1", 30, "medium", 1),
              encode("30-faster-1", 30, "faster", 1)]
    for row in longer:
        print(json.dumps({"done": "30s", "preset": row["preset"], "elapsed_s": row["elapsed_s"],
                          "cpu_s": row["cpu_s"], "peak_rss_kib": row["peak_rss_kib"]}), flush=True)

    parallel = [encode("par-veryfast", 12, "veryfast", 1, alongside=True),
                encode("par-faster", 12, "faster", 1, alongside=True),
                encode("par-medium", 12, "medium", 1, alongside=True),
                encode("par-faster-2", 12, "faster", 2, alongside=True)]
    for row in parallel:
        print(json.dumps({"done": "parallel", "preset": row["preset"], "passes": row["passes"],
                          "elapsed_s": row["elapsed_s"], "copies": row["copies"],
                          "combined_peak_rss_kib": row["combined_peak_rss_kib"]}), flush=True)

    def brief(row):
        keep = ("ok", "preset", "passes", "seconds", "elapsed_s", "cpu_s", "measure_s", "peak_rss_kib",
                "bytes", "loudness_lufs", "true_peak_dbfs", "psnr_y_db", "copies", "combined_peak_rss_kib", "error")
        return {key: row[key] for key in keep if key in row and row[key] is not None}

    affinity = Path("/proc/self/status").read_text()
    cpus = next((line.split(":", 1)[1].strip() for line in affinity.splitlines() if line.startswith("Cpus_allowed_list")), "")
    result = {"limit": {"cpus_allowed": cpus, "ffmpeg_address_space_bytes": APP_AS_BYTES,
                        "encoder_threads": 1, "out_fps": 24, "source": "synthetic 1920x1080 30 fps, 8 Mbit/s, pulsed tone"},
              "source_elapsed_s": made["elapsed_s"], "source_bytes": source.stat().st_size,
              "clips_8s": [brief(row) for row in rows],
              "clips_30s": [brief(row) for row in longer],
              "parallel_12s": [brief(row) for row in parallel],
              "reference_lossless_ok": lossless["ok"],
              "reference_elapsed_s": lossless["elapsed_s"], "reference_peak_rss_kib": lossless["peak_rss_kib"],
              "loudness_aac": _loudness_aac(root)}
    print(json.dumps(result, indent=2))


def _loudness_aac(root: Path):
    """One loudness pass against two, on a dynamic tone, then AAC at the same settings as a clip.

    The picture encodes above use a tone that is quiet most of the time, so their integrated
    loudness is a poor comparison. This tone is loud for part of every few seconds.
    """
    wav_path = root / "dynamic-tone.wav"
    rate = 48000
    with wave.open(str(wav_path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for n in range(12 * rate):
            t = n / rate
            amp = 0.9 if (t % 4) < 1.2 else 0.04
            sample = amp * math.sin(2 * math.pi * 440 * t)
            frames += struct.pack("<h", int(max(-1.0, min(1.0, sample)) * 32767))
        handle.writeframes(frames)
    target = "loudnorm=I=-14:TP=-1.5:LRA=11"
    probe = _run_ffmpeg(["ffmpeg", "-v", "info", "-i", str(wav_path), "-af", target + ":print_format=json",
                         "-f", "null", "-"], root, 60)
    stats = _loudnorm_stats(probe["stderr"]) or {}
    linear = (f"{target}:measured_I={stats.get('input_i')}:measured_LRA={stats.get('input_lra')}"
              f":measured_TP={stats.get('input_tp')}:measured_thresh={stats.get('input_thresh')}"
              f":offset={stats.get('target_offset')}:linear=true")
    out = {"source_i": stats.get("input_i"), "source_tp": stats.get("input_tp"),
           "one_pass_predicted_i": stats.get("output_i"), "one_pass_predicted_tp": stats.get("output_tp")}
    for name, audio in (("one", target), ("two", linear)):
        dest = root / f"loud-{name}.m4a"
        _run_ffmpeg(["ffmpeg", "-y", "-v", "error", "-i", str(wav_path), "-af", audio,
                     "-c:a", "aac", "-b:a", "160k", "-ar", "48000", str(dest)], root, 60)
        check = _run_ffmpeg(["ffmpeg", "-v", "info", "-i", str(dest), "-af", target + ":print_format=json",
                             "-f", "null", "-"], root, 60)
        got = _loudnorm_stats(check["stderr"]) or {}
        out[name] = {"input_i": got.get("input_i"), "input_tp": got.get("input_tp"), "input_lra": got.get("input_lra")}
    return out


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="peakcut-small-") as work:
        # Keep the entire run outside user data and off every remote service.
        os.environ.update(PEAKCUT_DATA=work, DATABASE_URL="", PEAKCUT_AI_KEY="", PEAKCUT_AI_KEY_FILE="",
                          PEAKCUT_AI_MODELS="", PEAKCUT_ASR_URL="", PEAKCUT_UPDATE_CHECK="0",
                          BUFFER_API_KEY="", DISCORD_CLIPS_WEBHOOK_URL="", DISCORD_LIVE_WEBHOOK_URL="",
                          DISCORD_STATUS_WEBHOOK_URL="", PEAKCUT_LOW_RESOURCE="1", PEAKCUT_OUT_FPS="24")
        if "--quality" in sys.argv:
            quality(Path(work))
        else:
            main(Path(work))
