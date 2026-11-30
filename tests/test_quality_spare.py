"""The clearer encode is used only when the machine has room. No network, no real accounts."""
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

work = tempfile.TemporaryDirectory(prefix="pc-quality-")
os.environ.update(PEAKCUT_DATA=work.name, DATABASE_URL="", PEAKCUT_LOW_RESOURCE="1", PEAKCUT_OUT_FPS="12",
                  PEAKCUT_FFMPEG_THREADS="1", PEAKCUT_QUALITY_SPARE="1", PEAKCUT_QUALITY_MIN_FREE_RAM_GB="1",
                  PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="", BUFFER_API_KEY="",
                  DISCORD_CLIPS_WEBHOOK_URL="", DISCORD_LIVE_WEBHOOK_URL="", DISCORD_STATUS_WEBHOOK_URL="")
sys.path.insert(0, ".")

from studio import load, render  # noqa: E402

failures = []
MEASURED = ("{\"input_i\":\"-5.77\",\"input_tp\":\"-0.92\",\"input_lra\":\"10.50\","
            "\"input_thresh\":\"-16.20\",\"target_offset\":\"-0.50\"}")


def check(name, value):
    print(("PASS " if value else "FAIL ") + name, flush=True)
    if not value:
        failures.append(name)


def encode_args(calls):
    return [args for args in calls if args[-1].endswith(".mp4")]


def audio_of(args):
    return args[args.index("-af") + 1]


def render_mocked(calls, *, busy=False, disk=False, ram=2.0, measure=MEASURED, measure_code=0,
                  measure_error=None, busy_after_measure=False, busy_after_encode=False):
    """Run one clip encode with ffmpeg replaced, and return the commands it built."""
    render._spare_cooling = False
    folder = Path(tempfile.mkdtemp(prefix="tier-", dir=work.name))
    out = folder / "out"
    out.mkdir()
    scratch = folder / "work"
    scratch.mkdir()
    busy_flag = {"on": busy}
    slept = []

    def fake_run(args, **kwargs):
        calls.append(list(args))
        if measure_error is not None and args[-1] == "-":
            raise measure_error
        if args[-1] == "-":
            if busy_after_measure:
                busy_flag["on"] = True
            return SimpleNamespace(returncode=measure_code, stderr=measure, stdout="")
        if busy_after_encode and str(args[-1]).endswith(".mp4"):
            busy_flag["on"] = True
        target = Path(kwargs["cwd"]) / args[-1]
        target.write_bytes(b"video")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    def fake_cover(cmd, cwd=None, timeout=3600):
        (Path(cwd) / cmd[-1]).write_bytes(b"cover")
        return ""

    def current_busy():
        return busy_flag["on"]

    with (patch.object(load, "busy", side_effect=current_busy),
          patch.object(load, "render_disk_full", return_value=disk),
          patch.object(load, "ram_free_gb", return_value=ram),
          patch.object(render.subprocess, "run", side_effect=fake_run),
          patch.object(render, "run", side_effect=fake_cover),
          patch.object(load.time, "sleep", side_effect=lambda *_a, **_k: slept.append(1))):
        render._render_in(scratch, Path("synthetic.mp4"), out, "clip", 0, 4, "crop",
                          "[0:v]null[v0];", "")
    return slept


def test_choice():
    os.environ["PEAKCUT_QUALITY_SPARE"] = "1"
    calls = []
    slept = render_mocked(calls)
    check("choosing a tier does not wait, so a recording is never held for that decision", slept == [])
    video = encode_args(calls)
    check("a free machine measures loudness and then encodes once at the clearer preset",
          len(calls) == 2 and calls[0][-1] == "-" and "print_format=json" in " ".join(calls[0])
          and len(video) == 1 and "faster" in video[0] and video[0][video[0].index("-crf") + 1] == "21")
    audio = audio_of(video[0])
    check("the clearer encode uses the measured loudness and a fixed gain",
          "measured_I=-5.77" in audio and "linear=true" in audio and "I=-14" in audio)

    calls = []
    render_mocked(calls, busy=True)
    video = encode_args(calls)
    check("a busy machine keeps the ordinary preset and a single loudness pass",
          len(calls) == 1 and "veryfast" in video[0] and "measured_I" not in audio_of(video[0])
          and audio_of(video[0]) == "loudnorm=I=-14:TP=-1.5:LRA=11")

    os.environ["PEAKCUT_QUALITY_SPARE"] = "0"
    calls = []
    render_mocked(calls)
    video = encode_args(calls)
    check("the switch turns the clearer encode off",
          len(calls) == 1 and "veryfast" in video[0] and "measured_I" not in audio_of(video[0]))
    os.environ["PEAKCUT_QUALITY_SPARE"] = "1"

    calls = []
    render_mocked(calls, ram=0.4)
    video = encode_args(calls)
    check("too little free memory keeps the ordinary encode even when the processor is free",
          len(calls) == 1 and "veryfast" in video[0])

    calls = []
    render_mocked(calls, disk=True)
    video = encode_args(calls)
    check("a full disk keeps the ordinary encode",
          len(calls) == 1 and "veryfast" in video[0])

    calls = []
    render_mocked(calls, measure="not json", measure_code=1)
    video = encode_args(calls)
    check("a failed loudness measurement still finishes at the ordinary tier",
          len(video) == 1 and "veryfast" in video[0] and "measured_I" not in audio_of(video[0]))

    calls = []
    render_mocked(calls, measure_error=subprocess.TimeoutExpired("ffmpeg", 30))
    video = encode_args(calls)
    check("a loudness measurement that runs long is dropped and the clip still encodes",
          len(video) == 1 and "veryfast" in video[0])


def test_pressure_during_the_clip():
    os.environ["PEAKCUT_QUALITY_SPARE"] = "1"
    calls = []
    render_mocked(calls, busy_after_measure=True)
    video = encode_args(calls)
    check("pressure during the measurement keeps this clip on the ordinary encode",
          len(video) == 1 and "veryfast" in video[0] and "measured_I" not in audio_of(video[0]))

    # Three clips in a row. The first clearer encode ends while the processor is full.
    presets = []
    busy_flag = {"on": False}

    def current_busy():
        return busy_flag["on"]

    def fake_cover(cmd, cwd=None, timeout=3600):
        (Path(cwd) / cmd[-1]).write_bytes(b"cover")
        return ""

    def fake_run(args, **kwargs):
        if str(args[-1]).endswith(".mp4"):
            presets.append("faster" if "faster" in args else "veryfast")
            busy_flag["on"] = presets.count("faster") == 1
        if args[-1] == "-":
            return SimpleNamespace(returncode=0, stderr=MEASURED, stdout="")
        (Path(kwargs["cwd"]) / args[-1]).write_bytes(b"video")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    render._spare_cooling = False
    with (patch.object(load, "busy", side_effect=current_busy),
          patch.object(load, "render_disk_full", return_value=False),
          patch.object(load, "ram_free_gb", return_value=2.0),
          patch.object(render.subprocess, "run", side_effect=fake_run),
          patch.object(render, "run", side_effect=fake_cover)):
        for name in ("one", "two", "three"):
            folder = Path(tempfile.mkdtemp(prefix="row-", dir=work.name))
            scratch, out = folder / "work", folder / "out"
            scratch.mkdir()
            out.mkdir()
            busy_flag["on"] = False
            render._render_in(scratch, Path("synthetic.mp4"), out, name, 0, 4, "crop", "[0:v]null[v0];", "")
    check("a clearer clip that fills the processor is followed by one ordinary clip, then the clearer tier may return",
          presets == ["faster", "veryfast", "faster"])


def _tone(path, seconds=8):
    rate = 48000
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for n in range(int(seconds * rate)):
            t = n / rate
            amp = 0.9 if (t % 4) < 1.2 else 0.04
            sample = amp * math.sin(2 * math.pi * 440 * t)
            frames += struct.pack("<h", int(max(-1.0, min(1.0, sample)) * 32767))
        handle.writeframes(frames)


def _lufs(path):
    probe = subprocess.run(["ffmpeg", "-v", "info", "-i", str(path),
                            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=60)
    text = probe.stderr
    opening, closing = text.rfind("{"), text.rfind("}")
    stats = json.loads(text[opening:closing + 1])
    return float(stats["input_i"]), float(stats["input_tp"])


def _source(folder):
    tone = folder / "tone.wav"
    _tone(tone)
    source = folder / "synthetic.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=12",
                    "-i", str(tone), "-t", "8", "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1",
                    "-c:a", "aac", "-b:a", "160k", str(source)], check=True, timeout=60)
    return source


def _encode(source, folder, name):
    layout, fg_h, hook_y, cap_y = render.geometry(640, 360, "crop")
    filters = render._filter(layout, fg_h)
    ass = render.build_ass([], 0, 8, "", "clean", [], hook_y, cap_y)
    scratch, out = folder / f"{name}-work", folder / name
    scratch.mkdir()
    out.mkdir()
    render._render_in(scratch, source, out, name, 0, 8, layout, filters, ass)
    return out / f"{name}.mp4"


def test_real_loudness():
    folder = Path(work.name) / "real"
    folder.mkdir()
    source = _source(folder)
    os.environ["PEAKCUT_QUALITY_SPARE"] = "1"
    render._spare_cooling = False
    load._force = False
    try:
        clearer = _encode(source, folder, "clear")
        load._force = True
        render._spare_cooling = False
        ordinary = _encode(source, folder, "plain")
    finally:
        load._force = None
    clear_i, clear_tp = _lufs(clearer)
    plain_i, plain_tp = _lufs(ordinary)
    check("both synthetic clips are real files with a bounded true peak",
          clearer.stat().st_size > 1000 and ordinary.stat().st_size > 1000
          and clear_tp <= -1.5 and plain_tp <= -1.5)
    check("the clearer clip is closer to -14 LUFS than the ordinary one",
          abs(clear_i + 14) + 0.4 < abs(plain_i + 14))


def test_profile_untouched():
    text = (Path(__file__).resolve().parent.parent / "deploy" / "docker-compose.hetzner.yml").read_text(encoding="utf-8")
    check("the Hetzner profile still defaults to 24 fps and does not set the quality switch",
          'PEAKCUT_OUT_FPS: "${PEAKCUT_OUT_FPS:-24}"' in text and "PEAKCUT_QUALITY_SPARE" not in text
          and "PEAKCUT_FFMPEG_THREADS" in text)
    check("the ordinary preset and the single loudness pass are still what a tight machine uses",
          render._ORDINARY_PRESET == "veryfast" and render._LOUDNESS == "loudnorm=I=-14:TP=-1.5:LRA=11")
    os.environ.pop("PEAKCUT_QUALITY_MIN_FREE_RAM_GB", None)
    floor = render._spare_ram_floor()
    os.environ["PEAKCUT_QUALITY_MIN_FREE_RAM_GB"] = "1"
    check("the free-memory floor for the clearer encode defaults to one gigabyte", floor == 1.0)


def main():
    render.install_fonts()
    test_choice()
    test_pressure_during_the_clip()
    test_profile_untouched()
    test_real_loudness()
    return bool(failures)


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        work.cleanup()
