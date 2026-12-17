"""The install check. Temporary folders and stand-in programs only. No network and no real key."""
import io
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")
from studio import doctor

fails = []
REPO = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="pc-doctor-"))
GOOD = {"ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe", "version": (6, 1, 1),
        "encoders": {"libx264", "aac"}, "filters": {"ass"}, "error": ""}
BIG = lambda _path: (200 * 10 ** 9, 100 * 10 ** 9)
AI = "ai-secret-value-should-not-print"
BUFFER = "buffer-secret-value-should-not-print"
PASSWORD = "correct-horse-battery-staple"


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


def text_of(items):
    return "\n".join(item.detail + " " + item.title for item in items)


def level(items, code):
    found = [item.level for item in items if item.code == code]
    return found[0] if found else ""


def run(env, **kw):
    root = kw.pop("root", tmp)
    ffmpeg = kw.pop("ffmpeg", GOOD)
    disk = kw.pop("disk", BIG)
    writable = kw.pop("writable", lambda _path: "ok")
    return doctor.collect(env, root=root, disk=disk, ffmpeg_info=ffmpeg, writable=writable,
                          read_ai=kw.pop("read_ai", lambda _path: None), **kw)


def local(**extra):
    env = {"PEAKCUT_HOST": "127.0.0.1", "PEAKCUT_ACCOUNTS": "0", "PEAKCUT_DATA": str(tmp / "data"),
           "PEAKCUT_LOW_RESOURCE": "1"}
    env.update(extra)
    return env


check("ffmpeg 6.1.1 is read from its banner", doctor.parse_version("ffmpeg version 6.1.1-3ubuntu5 Copyright") == (6, 1, 1))
check("an n-prefix version still counts", doctor.parse_version("ffmpeg version n4.4") == (4, 4, 0))
check("4.3 is recognized as itself", doctor.parse_version("ffmpeg version 4.3.2") == (4, 3, 2))
check("the encoder and the filter names come from the columns",
      doctor.parse_encoders(" V....D libx264              libx264 H.264\n A....D aac                  AAC") == {"libx264", "aac"}
      and "ass" in doctor.parse_filters(" ... ass               V->V       Render ASS"))
argv = doctor.ffmpeg_argv("/usr/bin/ffmpeg")
check("ffmpeg is only asked about itself",
      [cmd[1:] for cmd in argv] == [["-hide_banner", "-version"], ["-hide_banner", "-encoders"], ["-hide_banner", "-filters"]]
      and all("http" not in " ".join(cmd) and "://" not in " ".join(cmd) for cmd in argv))

report = doctor.Report()
doctor.check_python(report, (3, 9, 0))
check("Python 3.9 is refused", report.items[0].level == "error" and report.items[0].code == "python")

quiet = run(local())
check("a loopback install with nothing wrong has no error", not doctor.failed(quiet))
check("sign-in can stay off on this computer", level(quiet, "accounts") == "ok")
check("direct posting is named, not treated as a server mistake", level(quiet, "drafts") == "ok" and "PEAKCUT_DRAFT_ONLY=1" in text_of(quiet))

old = run(local(), ffmpeg=dict(GOOD, version=(4, 3, 2)))
check("ffmpeg older than 4.4 is an error", level(old, "ffmpeg") == "error" and "4.4" in text_of(old))
border = run(local(), ffmpeg=dict(GOOD, version=(4, 4, 0)))
check("ffmpeg 4.4 is new enough", level(border, "ffmpeg") == "ok")
bare = run(local(), ffmpeg=dict(GOOD, filters=set(), encoders={"aac"}))
check("a build without libx264 and ass is an error", level(bare, "ffmpeg") == "error" and "libx264" in text_of(bare))
missing = run(local(), ffmpeg=dict(GOOD, ffmpeg="", ffprobe=""))
check("a missing ffmpeg is an error and names the package", level(missing, "ffmpeg") == "error" and "apt install ffmpeg" in text_of(missing))

open_bind = run({"PEAKCUT_HOST": "0.0.0.0", "PEAKCUT_ACCOUNTS": "0", "PEAKCUT_DATA": str(tmp / "data")})
check("a studio without sign-in on an open address is an error", level(open_bind, "accounts") == "error" and doctor.failed(open_bind))
opt_out = run({"PEAKCUT_HOST": "0.0.0.0", "PEAKCUT_ACCOUNTS": "0", "PEAKCUT_ALLOW_OPEN_BIND": "1", "PEAKCUT_DATA": str(tmp / "data")})
check("the open-bind opt-out is still an error", level(opt_out, "accounts") == "error" and "PEAKCUT_ACCOUNTS=1" in text_of(opt_out))
word = run({"PEAKCUT_HOST": "0.0.0.0", "PEAKCUT_ACCOUNTS": "true", "PEAKCUT_DATA": str(tmp / "data")})
check("only the exact value 1 turns sign-in on", level(word, "accounts") == "error")

server = {"PEAKCUT_HOST": "0.0.0.0", "PEAKCUT_ACCOUNTS": "1", "PEAKCUT_ALLOW_SIGNUP": "0", "PEAKCUT_LOW_RESOURCE": "1",
          "PEAKCUT_DATA": str(tmp / "data"), "PEAKCUT_TRUST_PROXY": "1",
          "PEAKCUT_TRUSTED_PROXIES": "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7",
          "PEAKCUT_MIN_FREE_DISK_GB": "12", "PEAKCUT_DISK_TIGHT_GB": "16",
          "PEAKCUT_RAW_RETENTION_HOURS": "168", "PEAKCUT_CLIP_RETENTION_HOURS": "336", "PEAKCUT_CLIP_HOLD_HOURS": "720",
          "PEAKCUT_STORAGE_BUDGET_GB": "40"}
no_draft = run(server, container=True)
check("a server without draft-only can publish", level(no_draft, "drafts") == "error")
almost = run(dict(server, PEAKCUT_DRAFT_ONLY="true"), container=True)
check("draft-only ignores every value except 1", level(almost, "drafts") == "error")
drafts = run(dict(server, PEAKCUT_DRAFT_ONLY="1"), container=True)
check("draft-only 1 is accepted", level(drafts, "drafts") == "ok" and not any(item.code == "drafts" and item.level == "error" for item in drafts))

bad_flag = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_TRUST_PROXY="true"), container=True)
check("a proxy flag of true is off, and that is an error", level(bad_flag, "proxy") == "error")
bad_token = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_TRUSTED_PROXIES="127.0.0.1,not-an-ip"), container=True)
check("a proxy list entry that is not an address is an error", level(bad_token, "proxy") == "error" and "not-an-ip" in text_of(bad_token))
wide = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_TRUSTED_PROXIES="0.0.0.0/0"), container=True)
check("trusting every address is an error", level(wide, "proxy") == "error")
ignored = run(local(PEAKCUT_TRUST_PROXY="0", PEAKCUT_TRUSTED_PROXIES="127.0.0.1"))
check("a proxy list without the flag is a warning", level(ignored, "proxy") == "warn")
loop_proxy = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_TRUSTED_PROXIES="127.0.0.1,::1"), container=True)
check("only loopback is not enough for Caddy beside the app", level(loop_proxy, "proxy") == "warn" and "Caddy" in text_of(loop_proxy))

letters = run(local(PEAKCUT_RAW_RETENTION_HOURS="nope"))
check("a retention value that is not a number is an error", level(letters, "retention") == "error" and "nope" not in text_of(letters))
negative = run(local(PEAKCUT_CLIP_RETENTION_HOURS="-5"))
check("a negative retention is an error", level(negative, "retention") == "error")
short_hold = run(local(PEAKCUT_CLIP_RETENTION_HOURS="336", PEAKCUT_CLIP_HOLD_HOURS="10"))
check("a hold shorter than the clip lifetime is a warning", level(short_hold, "retention") == "warn" and not doctor.failed(short_hold))
long_link = run(local(PEAKCUT_BUFFER_LINK_HOURS="200"))
check("a Buffer link outside 1 to 168 hours is a warning", level(long_link, "retention") == "warn")

tight_disk = run(local(PEAKCUT_MIN_FREE_DISK_GB="12", PEAKCUT_DISK_TIGHT_GB="16", PEAKCUT_STORAGE_BUDGET_GB="40"),
                 disk=lambda _path: (80 * 10 ** 9, 14 * 10 ** 9))
check("free space under the tight line warns and does not fail",
      level(tight_disk, "disk") == "warn" and not doctor.failed(tight_disk))
full = run(local(PEAKCUT_MIN_FREE_DISK_GB="12", PEAKCUT_STORAGE_BUDGET_GB="40"),
           disk=lambda _path: (80 * 10 ** 9, 2 * 10 ** 9))
check("free space under the reserve is an error", level(full, "disk") == "error" and doctor.failed(full))
overflow = run(local(PEAKCUT_MIN_FREE_DISK_GB="12", PEAKCUT_STORAGE_BUDGET_GB="70"),
               disk=lambda _path: (80 * 10 ** 9, 70 * 10 ** 9))
check("budget plus reserve must fit on the disk", level(overflow, "disk") == "error")

check("an unwritable folder is an error", level(run(local(), writable=lambda _path: "denied"), "data") == "error")
check("a file where the folder should be is an error", level(run(local(), writable=lambda _path: "file"), "data") == "error")
check("a missing parent is an error", level(run(local(), writable=lambda _path: "parent_denied"), "data") == "error")
missing_dir = tmp / "not-created"
check("a missing folder is not created",
      level(doctor.collect(local(PEAKCUT_DATA=str(missing_dir)), root=tmp, disk=BIG, ffmpeg_info=GOOD, probe=True,
                           read_ai=lambda _path: None), "data") == "ok"
      and not missing_dir.exists())
probe_dir = tmp / "probe"
probe_dir.mkdir()
(probe_dir / "keep.txt").write_text("stay")
probed = doctor.collect(local(PEAKCUT_DATA=str(probe_dir)), root=tmp, disk=BIG, ffmpeg_info=GOOD, probe=True,
                        read_ai=lambda _path: None)
check("the write probe is removed and existing files stay",
      not (probe_dir / ".peakcut-doctor-probe").exists() and (probe_dir / "keep.txt").read_text() == "stay"
      and level(probed, "data") == "ok")
old_home = tmp / "old"
old_home.mkdir()
(old_home / "clip.txt").write_text("keep")
new_home = tmp / "new-home"
storage = tmp / "storage.json"
storage.write_text(json.dumps({"path": str(new_home), "move_from": str(old_home)}))
moved = doctor.collect({"PEAKCUT_HOST": "127.0.0.1", "PEAKCUT_STORAGE_FILE": str(storage), "PEAKCUT_LOW_RESOURCE": "1"},
                       root=tmp, disk=BIG, ffmpeg_info=GOOD, probe=True, read_ai=lambda _path: None)
check("a stored move is not performed", (old_home / "clip.txt").read_text() == "keep" and not new_home.exists())
check("the stored move is only a warning", any(item.code == "data" and item.level == "warn" and "verschiebt nichts" in item.detail for item in moved))

half = run(local(BUFFER_TIKTOK_CHANNEL_ID="channel-secret-id"))
check("a channel without a Buffer key is an error and the id stays out",
      level(half, "buffer") == "error" and "channel-secret-id" not in text_of(half))
half_key = run(local(BUFFER_API_KEY=BUFFER))
check("a Buffer key without a channel is an error and the key stays out",
      level(half_key, "buffer") == "error" and BUFFER not in text_of(half_key))
short_key = run(local(BUFFER_API_KEY="short", BUFFER_TIKTOK_CHANNEL_ID="channelA"))
check("a short Buffer key is an error and is not repeated", level(short_key, "buffer") == "error" and "short" not in text_of(short_key))
placeholder = run(local(BUFFER_API_KEY="change-me-to-a-long-random-string", BUFFER_TIKTOK_CHANNEL_ID="channelA"))
check("the example Buffer key is an error and is not repeated",
      level(placeholder, "buffer") == "error" and "change-me-to-a-long-random-string" not in text_of(placeholder))
hook = "https://evil.example/hook/secret-token-xyz"
discord = run(local(DISCORD_CLIPS_WEBHOOK_URL=hook))
check("a Discord URL off discord.com is an error and is not repeated",
      level(discord, "discord") == "error" and "secret-token-xyz" not in text_of(discord) and "evil.example" not in text_of(discord))
good_hook = "https://discord.com/api/webhooks/123/discord-secret-token"
good_discord = run(local(DISCORD_CLIPS_WEBHOOK_URL=good_hook))
check("a real Discord webhook shape is accepted and not repeated",
      level(good_discord, "discord") == "ok" and "discord-secret-token" not in text_of(good_discord))

check("a tiny AI key is an error and is not repeated",
      level(run(local(PEAKCUT_AI_KEY="qzqzqz", PEAKCUT_AI_MODELS="gemini-2.5-flash")), "ai") == "error"
      and "qzqzqz" not in text_of(run(local(PEAKCUT_AI_KEY="qzqzqz", PEAKCUT_AI_MODELS="gemini-2.5-flash"))))
check("a missing key file is an error",
      level(run(local(PEAKCUT_AI_KEY_FILE=str(tmp / "no-such-key"))), "ai") == "error")
check("an unknown AI service is an error", level(run(local(PEAKCUT_AI_PROVIDER="made-up")), "ai") == "error")
check("a custom service needs an address", level(run(local(PEAKCUT_AI_PROVIDER="custom")), "ai") == "error")
server_ai = run(dict(server, PEAKCUT_DRAFT_ONLY="1"), container=True)
check("a server without an AI key is a warning, not a failure by itself", level(server_ai, "ai") == "warn")
check("this computer may run without an AI key", level(quiet, "ai") == "ok")

profile = tmp / "profile"
(profile / "deploy").mkdir(parents=True)
(profile / "deploy" / "docker-compose.hetzner.yml").write_text("\n".join(row[2] for row in doctor.PROFILE) + "\n")
env_file = profile / ".env"
env_file.write_text("# empty on purpose\n")
env_file.chmod(0o600)
host_env = {"PEAKCUT_DATA": str(profile / "data"), "POSTGRES_PASSWORD": PASSWORD, "PEAKCUT_DOMAIN": "clips.stream.test",
            "PEAKCUT_AI_KEY": AI, "PEAKCUT_AI_MODELS": "gemini-2.5-flash",
            "BUFFER_API_KEY": BUFFER, "BUFFER_TIKTOK_CHANNEL_ID": "channelA"}
host = run(host_env, root=profile, hetzner=True, container=False, disk=lambda _path: (20 * 10 ** 9, 1 * 10 ** 9))
host_text = text_of(host)
check("the host check applies the profile and ignores this computer's free space",
      not doctor.failed(host) and level(host, "drafts") == "ok" and level(host, "accounts") == "ok"
      and level(host, "disk_host") == "ok" and PASSWORD not in host_text and AI not in host_text and BUFFER not in host_text)
huge = run(dict(host_env, PEAKCUT_STORAGE_BUDGET_GB="70"), root=profile, hetzner=True, container=False, disk=BIG)
check("budget plus reserve is checked against the 80 GB profile disk", level(huge, "disk") == "error")
no_password = run(dict(host_env, POSTGRES_PASSWORD="change-me-to-a-long-random-string"), root=profile, hetzner=True, container=False)
check("the example database password is an error and is not repeated",
      level(no_password, "database") == "error" and "change-me-to-a-long-random-string" not in text_of(no_password))
example_domain = run(dict(host_env, PEAKCUT_DOMAIN="clips.example.org"), root=profile, hetzner=True, container=False)
check("the handbook domain is a warning", level(example_domain, "address") == "warn" and not any(item.code == "address" and item.level == "error" for item in example_domain))
broken_profile = tmp / "broken"
(broken_profile / "deploy").mkdir(parents=True)
kept = "\n".join(row[2] for row in doctor.PROFILE if "DRAFT_ONLY" not in row[2])
(broken_profile / "deploy" / "docker-compose.hetzner.yml").write_text(kept + "\n")
(broken_profile / ".env").write_text("#\n")
(broken_profile / ".env").chmod(0o600)
gapped = run(host_env, root=broken_profile, hetzner=True, container=False)
check("a profile file without draft-only is an error", level(gapped, "compose") == "error" and "PEAKCUT_DRAFT_ONLY" in text_of(gapped))
shipped = run({"PEAKCUT_DATA": str(tmp / "data")}, root=REPO, hetzner=True, container=False)
check("the shipped Hetzner file still forces the profile", level(shipped, "compose") != "error")

container_env = dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_PUBLIC_URL="https://clips.stream.test",
                     DATABASE_URL="postgresql+psycopg://peakcut:" + PASSWORD + "@db:5432/peakcut",
                     PEAKCUT_AI_KEY=AI, PEAKCUT_AI_MODELS="gemini-2.5-flash",
                     BUFFER_API_KEY=BUFFER, BUFFER_TIKTOK_CHANNEL_ID="channelA")
inside = run(container_env, container=True)
inside_text = text_of(inside)
check("a container with the profile has no error and does not print the password",
      not doctor.failed(inside) and PASSWORD not in inside_text and AI not in inside_text and BUFFER not in inside_text)
sqlite = run(dict(container_env, DATABASE_URL="sqlite:////tmp/secret-db-password-value"), container=True)
check("SQLite in the container is an error and the address stays out",
      level(sqlite, "database") == "error" and "secret-db-password-value" not in text_of(sqlite))
blank_url = run(dict(container_env, DATABASE_URL="postgresql+psycopg://peakcut:${POSTGRES_PASSWORD}@db:5432/peakcut"), container=True)
check("an unexpanded database address is an error",
      level(blank_url, "database") == "error" and "POSTGRES_PASSWORD" not in text_of(blank_url) and "unersetzt" in text_of(blank_url))

buf = io.StringIO()
before = dict(os.environ)
code = doctor.main([], env=local(), root=tmp, disk=BIG, ffmpeg_info=GOOD, writable=lambda _path: "ok",
                   container=False, stdout=buf)
shown = buf.getvalue()
check("a quiet local run exits 0", code == 0)
check("the report names OK and does not open with an error",
      any(line.startswith("OK") for line in shown.splitlines())
      and not any(line.startswith("FEHLER") for line in shown.splitlines()))
check("running the check does not change the process environment", dict(os.environ) == before)
help_buf = io.StringIO()
check("help exits 0", doctor.main(["--help"], stdout=help_buf) == 0 and "Exit-Code" in help_buf.getvalue())
check("an unknown switch exits 2", doctor.main(["--publish"], stdout=io.StringIO()) == 2)
bad_buf = io.StringIO()
check("an error exits 1",
      doctor.main([], env={"PEAKCUT_HOST": "0.0.0.0", "PEAKCUT_ACCOUNTS": "0", "PEAKCUT_DATA": str(tmp / "data")},
                  root=tmp, disk=BIG, ffmpeg_info=GOOD, writable=lambda _path: "ok", container=False, stdout=bad_buf) == 1
      and any(line.startswith("FEHLER") for line in bad_buf.getvalue().splitlines()))

loose = tmp / "loose"
loose.mkdir()
(loose / ".env").write_text("PEAKCUT_AI_KEY=super-secret-env-value-123456\nPEAKCUT_AI_MODELS=gemini-2.5-flash\n")
(loose / ".env").chmod(0o644)
loose_buf = io.StringIO()
loose_code = doctor.main([], env={"PEAKCUT_HOST": "127.0.0.1", "PEAKCUT_DATA": str(loose / "data"), "PEAKCUT_LOW_RESOURCE": "1"},
                         root=loose, disk=BIG, ffmpeg_info=GOOD, writable=lambda _path: "ok", container=False, stdout=loose_buf)
loose_text = loose_buf.getvalue()
check("a world-readable .env is a warning and the key stays out of the report",
      loose_code == 0 and "chmod 600" in loose_text and "super-secret-env-value-123456" not in loose_text)

letters_video = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_MAX_VIDEO_HOURS="nope", PEAKCUT_MAX_LIVE_HOURS="6"), container=True)
check("a video-length cap that is not a number is an error",
      level(letters_video, "vod") == "error" and "nope" not in text_of(letters_video) and doctor.failed(letters_video))
negative_video = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_MAX_VIDEO_HOURS="-3", PEAKCUT_MAX_LIVE_HOURS="6"), container=True)
check("a negative video-length cap is an error", level(negative_video, "vod") == "error")
open_video = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_MAX_VIDEO_HOURS="0", PEAKCUT_MAX_LIVE_HOURS="6"), container=True)
check("no video-length cap on a server is a warning", level(open_video, "vod") == "warn" and not any(item.code == "vod" and item.level == "error" for item in open_video))
long_video = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_MAX_VIDEO_HOURS="48", PEAKCUT_MAX_LIVE_HOURS="6"), container=True)
check("a video cap far above the profile is a warning", level(long_video, "vod") == "warn" and "2" in text_of(long_video))
long_live = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_MAX_VIDEO_HOURS="2", PEAKCUT_MAX_LIVE_HOURS="30"), container=True)
check("a live cap far above the profile is a warning", level(long_live, "vod") == "warn")
far_look = run(local(PEAKCUT_VOD_LOOKBACK="99", PEAKCUT_MAX_VIDEO_HOURS="2", PEAKCUT_MAX_LIVE_HOURS="6"))
check("a lookback outside 1 to 20 is a warning", level(far_look, "vod") == "warn" and not doctor.failed(far_look))
bad_look = run(local(PEAKCUT_VOD_LOOKBACK="viel"))
check("a lookback that is not a number is a warning and is not repeated",
      level(bad_look, "vod") == "warn" and "viel" not in text_of(bad_look))
false_switch = run(local(PEAKCUT_VOD_WATCH="false"))
check("only 0 turns the VOD pass off", level(false_switch, "vod") == "warn" and "genau 0" in text_of(false_switch))
half_twitch = run(local(PEAKCUT_TWITCH_CLIENT_ID="twitch-id-secret-should-stay", PEAKCUT_MAX_VIDEO_HOURS="2", PEAKCUT_MAX_LIVE_HOURS="6"))
check("one Twitch application value is a warning and is not repeated",
      level(half_twitch, "vod") == "warn" and "twitch-id-secret-should-stay" not in text_of(half_twitch))
bad_youtube = run(local(PEAKCUT_YOUTUBE_API_KEY="change-me", PEAKCUT_MAX_VIDEO_HOURS="2", PEAKCUT_MAX_LIVE_HOURS="6"))
check("a placeholder YouTube key is a warning and is not repeated",
      level(bad_youtube, "vod") == "warn" and "change-me" not in text_of(bad_youtube))
vod_ok = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_MAX_VIDEO_HOURS="2", PEAKCUT_MAX_LIVE_HOURS="6",
                  PEAKCUT_VOD_LOOKBACK="15", PEAKCUT_VOD_WATCH="1"), container=True)
check("the profile video bounds are in range", level(vod_ok, "vod") == "ok")
bad_queue = run(local(PEAKCUT_VOD_QUEUE_MAX="viel"))
check("a queue size that is not a number is a warning and is not repeated",
      level(bad_queue, "vod") == "warn" and "viel" not in text_of(bad_queue))
huge_queue = run(local(PEAKCUT_VOD_QUEUE_MAX="99", PEAKCUT_MAX_VIDEO_HOURS="2", PEAKCUT_MAX_LIVE_HOURS="6"))
check("a queue size outside 1 to 60 is a warning",
      level(huge_queue, "vod") == "warn" and not doctor.failed(huge_queue))
bad_age = run(local(PEAKCUT_VOD_MAX_AGE_HOURS="viel"))
check("an age limit that is not a number is a warning and is not repeated",
      level(bad_age, "vod") == "warn" and "viel" not in text_of(bad_age))
neg_age = run(local(PEAKCUT_VOD_MAX_AGE_HOURS="-4", PEAKCUT_MAX_VIDEO_HOURS="2", PEAKCUT_MAX_LIVE_HOURS="6"))
check("a negative age limit is a warning and is not repeated",
      level(neg_age, "vod") == "warn" and "-4" not in text_of(neg_age))
no_age = run(dict(server, PEAKCUT_DRAFT_ONLY="1", PEAKCUT_MAX_VIDEO_HOURS="2", PEAKCUT_MAX_LIVE_HOURS="6",
                  PEAKCUT_VOD_LOOKBACK="15", PEAKCUT_VOD_WATCH="1", PEAKCUT_VOD_MAX_AGE_HOURS="0",
                  PEAKCUT_VOD_QUEUE_MAX="30"), container=True)
check("no age limit is allowed", level(no_age, "vod") == "ok" and "ohne Altersgrenze" in text_of(no_age))

rows = [item.public() for item in open_bind if item.level != "ok"]
check("the dashboard shape has a hint and no secret field",
      rows and set(rows[0]) == {"level", "code", "title", "hint"} and "key" not in rows[0]["hint"].lower())

sys.exit(1 if fails else 0)
