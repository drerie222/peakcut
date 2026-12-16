"""Run the test suite against a throwaway copy of the app.

    python tests/run.py

Starts PeakCut on a spare port with an empty, temporary data folder, runs the tests against it, then stops it and
deletes the folder. Your real data and your running server are never touched. No AI key is needed: the tests cover accounts, permissions, limits and the queue, not clip quality."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("PEAKCUT_TEST_PORT", "8799"))
BASE = f"http://127.0.0.1:{PORT}"


def main() -> int:
    data = Path(tempfile.mkdtemp(prefix="peakcut-test-"))
    env = {**os.environ, "PEAKCUT_DATA": str(data), "PEAKCUT_PORT": str(PORT), "PEAKCUT_PUBLIC_URL": BASE,
           "PEAKCUT_HOST": "127.0.0.1", "PEAKCUT_AUTO_RELOAD": "0", "DATABASE_URL": "",
           "PEAKCUT_ACCOUNTS": "1", "PEAKCUT_FETCH_MODEL": "0", "PEAKCUT_UPDATE_CHECK": "0",                   # these tests are about people signing in; tests/test_local.py covers the default
           # nothing outside this machine is contacted: no AI, email, Google sign-in or Discord
           "DISCORD_CLIPS_WEBHOOK_URL": "", "DISCORD_LIVE_WEBHOOK_URL": "", "DISCORD_STATUS_WEBHOOK_URL": "",
           "PEAKCUT_SMTP_HOST": "", "PEAKCUT_VERIFY_EMAIL": "1",   # the tests cover the confirm-your-email rule
           "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "", "GOOGLE_CLIENT_FILE": "", "PYTHONUNBUFFERED": "1",
           "PEAKCUT_AI_KEY": "", "PEAKCUT_AI_KEY_FILE": "", "PEAKCUT_AI_MODELS": "",
           "BUFFER_API_KEY": "",
           # The throwaway server must not look up real channels. tests/test_vod.py turns this back on
           # and feeds it fixtures.
           "PEAKCUT_VOD_WATCH": "0",
           "PEAKCUT_QUALITY_SPARE": "0",
           "PEAKCUT_UPLOAD_PART_MB": "5", "PEAKCUT_MAX_UPLOAD_MB": "64"}
    log = data / "server.log"
    failed = []
    with log.open("w", encoding="utf-8") as out:
        server = subprocess.Popen([sys.executable, "-m", "studio.server"], cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
    try:
        for _ in range(90):
            try:
                urllib.request.urlopen(BASE + "/healthz", timeout=2)
                break
            except Exception:  # noqa: BLE001
                if server.poll() is not None:
                    print(log.read_text(encoding="utf-8", errors="replace")[-2000:])
                    return 1
                time.sleep(1)
        else:
            print("The test server did not start.")
            return 1
        runs = [("permissions", ["tests/test_permissions.py", BASE, str(ROOT), sys.executable]),
                ("abuse and limits", ["tests/test_abuse.py", BASE, str(ROOT)]),
                ("queue under load", ["tests/test_load_queue.py", str(ROOT)]),
                ("deleting and bulk actions", ["tests/test_delete.py"]),
                ("big uploads in pieces", ["tests/test_upload_parts.py", BASE]),
                ("AI services", ["tests/test_ai.py"]),
                ("no sign-in, and the AI key from the dashboard", ["tests/test_local.py"]),
                ("Hindi and Urdu captions in Roman letters", ["tests/test_roman.py"]),
                ("turning captions off and back on", ["tests/test_captions.py"]),
                ("connecting YouTube, Instagram and TikTok", ["tests/test_connect.py"]),
                ("saving TikTok drafts in Buffer", ["tests/test_buffer.py"]),
                ("Discord clip notifications", ["tests/test_discord_clips.py"]),
                ("gaming watchlist and draft workflow", ["tests/test_watchlist.py"]),
                ("a live stream becomes one draft per moment", ["tests/test_live_pipeline.py"]),
                ("newly published videos and past broadcasts", ["tests/test_vod.py"]),
                ("gaming clip quality and speaker attribution", ["tests/test_clip_quality.py"]),
                ("mixed gaming audio kept, captions withheld", ["tests/test_mixed_audio.py"]),
                ("streamer voice against game dialogue", ["tests/test_voice.py"]),
                ("spoken triggers on a gaming stream", ["tests/test_gaming_triggers.py"]),
                ("full gameplay TikTok layout and rendering", ["tests/test_full_gameplay.py"]),
                ("clearer encode when the processor has room", ["tests/test_quality_spare.py"]),
                ("24x7 quotas, capture and recovery", ["tests/test_24x7.py"]),
                ("Twitch capture reconnect and retained timeline", ["tests/test_twitch_reconnect.py"]),
                ("quiet gaming scenes", ["tests/test_quiet_reviews.py"]),
                ("entertainment scoring, recovery and clip ratings", ["tests/test_entertainment_quality.py"]),
                ("the waiting list", ["tests/test_waiting.py"]),
                ("Hetzner scheduling, resource limits, retention and drafts", ["tests/test_hetzner.py"]),
                ("the install check", ["tests/test_doctor.py"]),
                ("the new-version notice", ["tests/test_updates.py"]),
                ("a jump in loudness or chat", ["tests/test_spikes.py"]),
                ("live chat on YouTube and Kick", ["tests/test_chatfeed.py"]),
                ("chat reactions on a live stream", ["tests/test_reactions.py"]),
                ("chat replay on a past broadcast", ["tests/test_replay.py"]),
                ("no limits by default", ["tests/test_limits.py"]),
                ("captions never overlap, stuck clips, sentence endings", ["tests/test_stuck.py"]),
                ("ad breaks and frozen screens", ["tests/test_static.py"]),
                ("answers that are not quite right", ["tests/test_answer.py"]),
                ("knowing which game a stream is", ["tests/test_games.py"]),
                ("finding the facecam in a gaming stream", ["tests/test_facecam.py"]),
                ("fresh installs: ffmpeg, the speech model, AI errors", ["tests/test_tools.py"]),
                ("the storage folder: full drive, open, move", ["tests/test_storage.py"]),
                ("security: visitor address, email addresses, Google sign-in, prompts", ["tests/test_hardening.py"]),
                ("long logs, the machine monitor, failed recordings, admin day totals", ["tests/test_robustness.py"])]
        for name, args in runs:
            print(f"\n=== {name} ===", flush=True)
            r = subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            lines = (r.stdout + r.stderr).splitlines()
            passed = sum(1 for x in lines if x.startswith("PASS"))
            for x in lines:
                if not x.startswith("PASS") and x.strip():
                    print("  " + x)
            print(f"  {passed} checks passed")
            if r.returncode != 0 or any(x.startswith("FAIL") for x in lines):
                failed.append(name)
    finally:
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
        shutil.rmtree(data, ignore_errors=True)
    print("\nFAILED: " + ", ".join(failed) if failed else "\nAll tests passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
