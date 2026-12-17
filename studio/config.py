"""All settings come from environment variables (or a .env file next to the project), so the same code runs
on a laptop and on a server. Nothing here is specific to one machine."""
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()
env = os.environ.get


_kept: dict = {}


def _keep(key, make, seconds=60):
    """Settings read from files (keys, the Google client) are looked at once a minute, not on every request."""
    import time
    got = _kept.get(key)
    if not got or time.time() - got[0] > seconds:
        got = _kept[key] = (time.time(), make())
    return got[1]


def _secret(var: str, file_var: str, pattern: str = r"\S{16,}") -> str:
    """A secret given directly (VAR) or as a path to a file holding it (VAR_FILE)."""
    return _keep(("secret", var, file_var), lambda: _read_secret(var, file_var, pattern))


def _read_secret(var: str, file_var: str, pattern: str) -> str:
    if env(var):
        return env(var).strip()
    path = env(file_var)
    if path and Path(path).exists():
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
        m = re.search(pattern, text)
        return m.group(0) if m else text.strip().strip('"')
    return ""


# ---------------------------------------------------------------- where things live
# Everything PeakCut keeps is in one folder. Which one: PEAKCUT_DATA in .env if it is set; otherwise the folder the
# owner chose in Settings, Storage (kept in storage.json); otherwise "data" inside PeakCut's own folder.
STORAGE_FILE = Path(env("PEAKCUT_STORAGE_FILE") or ROOT / "storage.json")


def _move_folder(old: Path, new: Path) -> bool:
    """Move everything from the old folder into the new one. Done at start, before anything is open. True when
    nothing is left behind; anything that could not be moved stays where it was and is tried again next start."""
    import shutil
    if not old.is_dir() or old.resolve() == new.resolve():
        return True
    items = list(old.iterdir())
    if items:
        print(f"\n  Moving PeakCut's folder to {new} ({len(items)} things). This is done once and can take a while...", flush=True)
    done = True
    for item in items:
        target = new / item.name
        try:
            if target.exists() and item.is_dir():
                for sub in item.iterdir():           # the folder is already there (made empty, or half moved): fill it
                    if not (target / sub.name).exists():
                        shutil.move(str(sub), str(target / sub.name))
                if not any(item.iterdir()):
                    item.rmdir()
                else:
                    done = False
            elif not target.exists():
                shutil.move(str(item), str(target))
            else:
                done = False
        except OSError as e:
            print(f"  Could not move {item.name}: {e}", flush=True)
            done = False
    if done:
        try:
            old.rmdir()
        except OSError:
            pass
        print("  Moved.\n", flush=True)
    return done


def _data_folder():
    if env("PEAKCUT_DATA"):
        return Path(env("PEAKCUT_DATA")), "env"
    try:
        chosen = json.loads(STORAGE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        chosen = {}
    if not chosen.get("path"):
        return ROOT / "data", "default"
    new = Path(chosen["path"])
    try:
        new.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise SystemExit(f"\n  PeakCut's folder is set to {new}, and that can't be reached right now.\n"
                         f"  Connect that drive and start PeakCut again, or delete {STORAGE_FILE} to go back to the\n"
                         f"  folder inside PeakCut (your videos and clips stay where they are).\n")
    if chosen.get("move_from"):
        if _move_folder(Path(chosen["move_from"]), new):
            STORAGE_FILE.write_text(json.dumps({"path": str(new)}, indent=1), encoding="utf-8")
    return new, "chosen"


DATA_DIR, DATA_FROM = _data_folder()
USERS_DIR = DATA_DIR / "users"          # users/<user id>/{creators,jobs,accounts}
MODELS_DIR = Path(env("PEAKCUT_MODELS") or DATA_DIR / "models")
TMP_DIR = DATA_DIR / "tmp"
FONTS_DIR = DATA_DIR / "fonts"          # caption fonts, copied from studio/fonts so every server renders the same
# YouTube already has a word-by-word transcript of most videos. With this on, that is what the AI reads to find the
# clips (seconds instead of transcribing hours), and our own model is run only on the clips themselves.
YT_TRANSCRIPT = env("PEAKCUT_YT_TRANSCRIPT", "1") != "0"
# the compact model for processors; a machine with a graphics card sets PEAKCUT_ASR_MODEL to the full-precision one
ASR_MODEL_NAME = env("PEAKCUT_ASR_MODEL", "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8")
ASR_MODEL_DIR = MODELS_DIR / ASR_MODEL_NAME
DATABASE_URL = env("DATABASE_URL") or f"sqlite:///{(DATA_DIR / 'peakcut.db').as_posix()}"
# Commercials and "be right back" screens are stitched into streams. A clip taken from one is worthless, so those
# seconds can be found and left out. It is off by default: it reads the whole video once, which is not free, and
# a video that is meant to be still must not lose its clips. PEAKCUT_SKIP_STATIC=1 turns it on.
# The threshold is the mean luma difference between frames: under it, nothing moved.
SKIP_STATIC = env("PEAKCUT_SKIP_STATIC", "0") == "1"
STATIC_THRESHOLD = float(env("PEAKCUT_STATIC_THRESHOLD", "0.4"))
STATIC_MIN_SECONDS = float(env("PEAKCUT_STATIC_MIN_SECONDS", "6"))
# How long one AI answer may take on a live stream. It is short on purpose: while the AI thinks, the
# recording carries on, so a slow answer costs a check, not the stream.
LIVE_AI_TIMEOUT = float(env("PEAKCUT_LIVE_AI_TIMEOUT", "45"))

for d in (USERS_DIR, MODELS_DIR, TMP_DIR, FONTS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def user_dir(uid: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_]{6,40}", uid or ""):
        raise ValueError("bad user id")
    return USERS_DIR / uid


# ---------------------------------------------------------------- the site
HOST = env("PEAKCUT_HOST", "127.0.0.1")
PORT = int(env("PEAKCUT_PORT") or "8765")
PUBLIC_URL = (env("PEAKCUT_PUBLIC_URL") or f"http://127.0.0.1:{PORT}").rstrip("/")   # e.g. https://peakcut.com
HTTPS = PUBLIC_URL.startswith("https://")
SESSION_DAYS = int(env("PEAKCUT_SESSION_DAYS", "30"))
BUFFER_TIKTOK_CHANNEL_ID = env("BUFFER_TIKTOK_CHANNEL_ID", "").strip()
DISCORD_CLIPS_WEBHOOK_URL = env("DISCORD_CLIPS_WEBHOOK_URL", "").strip()
DISCORD_LIVE_WEBHOOK_URL = env("DISCORD_LIVE_WEBHOOK_URL", "").strip()
DISCORD_STATUS_WEBHOOK_URL = env("DISCORD_STATUS_WEBHOOK_URL", "").strip()
# Accounts are off by default: PeakCut opens straight into the dashboard, with no sign-in, which is what you want
# on your own computer. On a server that other people can reach, set PEAKCUT_ACCOUNTS=1: everyone then signs up
# and signs in, and each person only sees their own videos.
ACCOUNTS = env("PEAKCUT_ACCOUNTS", "0") == "1"
ALLOW_SIGNUP = env("PEAKCUT_ALLOW_SIGNUP", "1") == "1"
DRAFT_ONLY = env("PEAKCUT_DRAFT_ONLY", "0") == "1"


def buffer_api_key() -> str:
    return env("BUFFER_API_KEY", "").strip()


def buffer_link_seconds() -> float:
    """How long Buffer may fetch a clip through its public link.

    One day unless PEAKCUT_BUFFER_LINK_HOURS says otherwise. Less than an hour becomes an hour,
    more than a week becomes a week, and a value that is not a number stays at one day.
    Zero does not mean "forever": the link always expires."""
    raw = (env("PEAKCUT_BUFFER_LINK_HOURS", "24") or "24").strip()
    try:
        hours = float(raw)
    except ValueError:
        hours = 24.0
    if hours != hours or hours == float("inf"):
        hours = 24.0
    return min(168.0, max(1.0, hours)) * 3600.0


# The two buttons along the top of the dashboard: the project's code, and where to follow its maker (feedback goes
# there too). The code button and the "is there a newer PeakCut?" check are the same repository, so a fork sets
# that once. Where to follow the maker is separate: leave it empty to hide that button.
def _repo_slug(raw: str) -> str:
    """owner/name from "owner/name" or from a GitHub page address. Anything else is returned trimmed."""
    text = (raw or "").strip()
    text = re.sub(r"^https?://github\.com/", "", text, flags=re.I).strip("/")
    if text.lower().endswith(".git"):
        text = text[:-4].strip("/")
    parts = [p for p in text.split("/") if p]
    if len(parts) >= 2:
        return parts[0] + "/" + parts[1]
    return text


def github_repo(environ=None) -> str:
    """The repository the update check asks. No setting means this fork.

    PEAKCUT_REPO is the one to set (owner/name, or the GitHub page address). The older
    PEAKCUT_UPDATE_REPO is used when that is unset. An older PEAKCUT_REPO_URL is used
    only when it is a GitHub address: a button that points somewhere else does not
    change where the update check looks."""
    e = os.environ if environ is None else environ
    if (e.get("PEAKCUT_REPO") or "").strip():
        return _repo_slug(e.get("PEAKCUT_REPO") or "")
    if (e.get("PEAKCUT_UPDATE_REPO") or "").strip():
        return _repo_slug(e.get("PEAKCUT_UPDATE_REPO") or "")
    url = (e.get("PEAKCUT_REPO_URL") or "").strip()
    if url and re.match(r"https?://github\.com/", url, flags=re.I):
        return _repo_slug(url)
    return "drerie222/peakcut"


def repo_url(environ=None) -> str:
    """The address of the Star button. Empty hides the button.

    When PEAKCUT_REPO is set, the button follows it. Otherwise an older PEAKCUT_REPO_URL
    is kept as written, so a fork that already pointed the button somewhere stays there."""
    e = os.environ if environ is None else environ
    if not (e.get("PEAKCUT_REPO") or "").strip():
        explicit = (e.get("PEAKCUT_REPO_URL") or "").strip()
        if explicit:
            return explicit
    slug = github_repo(e)
    if re.fullmatch(r"[\w.\-]+/[\w.\-]+", slug):
        return f"https://github.com/{slug}"
    return ""


REPO = github_repo()
REPO_URL = repo_url()
FOLLOW_URL = env("PEAKCUT_FOLLOW_URL", "https://www.instagram.com/haziq.builds/").strip()

# ---------------------------------------------------------------- limits (per user, and for the whole server)
# Your own PeakCut has no limits unless you set them: 0 (the default) means "none" for every limit below. The
# machine still protects itself: new work waits while the processor, memory or disk are nearly full (load.py).
_NONE = 10 ** 7                      # what "no limit" becomes: far beyond anything real, and still a plain number


def _limit(name: str, default: str = "0"):
    v = float(env(name) or default)
    return _NONE if v <= 0 else v


MAX_UPLOAD_MB = int(_limit("PEAKCUT_MAX_UPLOAD_MB"))              # the largest video file someone may upload
# A big file is sent in pieces of this size and joined here, because web servers and CDNs in front of the app
# refuse very large single requests (Cloudflare stops at 100 MB).
UPLOAD_PART_MB = max(5, int(env("PEAKCUT_UPLOAD_PART_MB", "40")))
# The most videos that may ever run at once. How many actually run is decided by how busy the machine is (load.py).
LOW_RESOURCE = env("PEAKCUT_LOW_RESOURCE", "1") == "1"
JOB_WORKERS = int(env("PEAKCUT_JOB_WORKERS") or (1 if LOW_RESOURCE else max(2, os.cpu_count() or 4)))
MAX_ACTIVE_JOBS_PER_USER = int(_limit("PEAKCUT_MAX_JOBS_PER_USER", "5"))    # videos sent and worked on at once
MAX_QUEUED_VIDEOS = max(1, int(env("PEAKCUT_MAX_QUEUED_VIDEOS", "8")))
MAX_QUEUED_RENDERS = max(1, int(env("PEAKCUT_MAX_QUEUED_RENDERS", "4")))
# Two recordings fit the small server: stream copy is cheap, and rendering stays on one worker.
# A larger machine keeps the previous ceiling of three unless PEAKCUT_MAX_LIVE is set.
MAX_LIVE_TOTAL = int(env("PEAKCUT_MAX_LIVE") or ("2" if LOW_RESOURCE else "3"))
LIVE_AUDIO_BACKLOG = max(30, int(env("PEAKCUT_LIVE_AUDIO_BACKLOG_SEC", "120")))


def _profile_number(name, low, high="0"):
    """A limit that is on for the small-server profile unless the environment sets it.

    An empty value uses `low` when PEAKCUT_LOW_RESOURCE is on, and `high` otherwise.
    Zero always means "do not apply this limit"."""
    raw = env(name)
    if not raw:
        raw = low if LOW_RESOURCE else high
    return max(0.0, float(raw))


# Raw live files, finished clips, and clips a person still has to deal with.
# On the small profile: 7 days of raw video, 14 days for an ordinary finished clip,
# 30 days when it is still in review, approved or sitting as a draft.
RAW_RETENTION_HOURS = _profile_number("PEAKCUT_RAW_RETENTION_HOURS", "168")
CLIP_RETENTION_HOURS = _profile_number("PEAKCUT_CLIP_RETENTION_HOURS", "336")
CLIP_HOLD_HOURS = _profile_number("PEAKCUT_CLIP_HOLD_HOURS", "720")
if CLIP_HOLD_HOURS and CLIP_RETENTION_HOURS and CLIP_HOLD_HOURS < CLIP_RETENTION_HOURS:
    CLIP_HOLD_HOURS = CLIP_RETENTION_HOURS
# PeakCut's own folder. 40 GB leaves room for the system, the database and the free-space reserve on an 80 GB disk.
STORAGE_BUDGET_GB = _profile_number("PEAKCUT_STORAGE_BUDGET_GB", "40")
WATCH_PROBE_GAP = max(0., float(env("PEAKCUT_WATCH_PROBE_GAP_SEC", "2")))
WATCH_MIN_SEC = max(0, int(env("PEAKCUT_WATCH_MIN_MINUTES", "20"))) * 60
WATCH_MAX_SEC = max(WATCH_MIN_SEC, max(1, int(env("PEAKCUT_WATCH_MAX_MINUTES", "60"))) * 60)
WATCH_COOLDOWN_SEC = max(0, int(env("PEAKCUT_WATCH_SWITCH_COOLDOWN_MINUTES", "10"))) * 60
WATCH_SWITCH_MARGIN = max(1, int(env("PEAKCUT_WATCH_SWITCH_MARGIN", "25")))
WATCH_FAIR_WAIT_SEC = max(1, int(env("PEAKCUT_WATCH_FAIR_WAIT_MINUTES", "180"))) * 60
WATCH_GTA_CATEGORY_POINTS = max(0, int(env("PEAKCUT_WATCH_GTA_CATEGORY_POINTS", "30")))
WATCH_GTA_TITLE_POINTS = max(0, int(env("PEAKCUT_WATCH_GTA_TITLE_POINTS", "10")))
MAX_LIVE_PER_USER = int(_limit("PEAKCUT_MAX_LIVE_PER_USER"))     # streams one person records at once
MAX_VIDEO_HOURS = _limit("PEAKCUT_MAX_VIDEO_HOURS")              # longest video (or chosen part of one) that is processed
MAX_LIVE_HOURS = _limit("PEAKCUT_MAX_LIVE_HOURS")                # a recording stops by itself after this long
MAX_USER_GB = _limit("PEAKCUT_MAX_USER_GB")                      # disk space one account may fill
MAX_CREATORS = int(_limit("PEAKCUT_MAX_CREATORS"))               # creators one account may add
ALLOWED_SITES = tuple(s.strip().lower() for s in env(
    "PEAKCUT_ALLOWED_SITES", "youtube.com,youtu.be,twitch.tv,kick.com").split(",") if s.strip())

# ---------------------------------------------------------------- AI (bring your own key: see studio/ai.py)
# These are the starting values. Whatever is saved from the dashboard (Settings, AI) is used instead.
AI_RPM = max(0, int(env("PEAKCUT_AI_RPM", "5")))
AI_TPM = max(0, int(env("PEAKCUT_AI_TPM", "0")))
AI_RPD = max(0, int(env("PEAKCUT_AI_RPD", "0")))
AI_MAX_WAITERS = max(1, int(env("PEAKCUT_AI_MAX_WAITERS", "8")))
AI_LIMIT_ALL = env("PEAKCUT_AI_LIMIT_ALL", "0") == "1"
LIVE_HEIGHT = min(1080, max(144, int(env("PEAKCUT_LIVE_HEIGHT", "1080"))))
LIVE_FPS = min(60, max(15, int(env("PEAKCUT_LIVE_FPS", "60"))))
LIVE_STALL_SECONDS = max(20, int(env("PEAKCUT_LIVE_STALL_SECONDS", "45")))
LIVE_CANDIDATES = max(1, int(env("PEAKCUT_LIVE_CANDIDATES", "16")))
LIVE_CANDIDATE_HOURS = max(1, float(env("PEAKCUT_LIVE_CANDIDATE_HOURS", "30")))
# Extra vision calls for gaming stretches with no loudness or chat jump. 0 turns them off.
# The interval is the shortest gap between those calls. Local still-picture checks do not count.
QUIET_REVIEW_INTERVAL = max(60, int(env("PEAKCUT_QUIET_REVIEW_INTERVAL", "600")))
QUIET_REVIEWS_PER_HOUR = max(0, int(env("PEAKCUT_QUIET_REVIEWS_PER_HOUR", "6")))
ENTERTAINMENT_UNCERTAIN = min(98, max(1, int(env("PEAKCUT_ENTERTAINMENT_UNCERTAIN", "40"))))
ENTERTAINMENT_GOOD = min(99, max(ENTERTAINMENT_UNCERTAIN + 1, int(env("PEAKCUT_ENTERTAINMENT_GOOD", "70"))))
ENTERTAINMENT_STRONG = min(100, max(ENTERTAINMENT_GOOD + 1, int(env("PEAKCUT_ENTERTAINMENT_STRONG", "85"))))
ENTERTAINMENT_STRUCTURE = min(100, max(1, int(env("PEAKCUT_ENTERTAINMENT_STRUCTURE", "55"))))
ENTERTAINMENT_SPEECH_SECONDS = min(60, max(0, int(env("PEAKCUT_ENTERTAINMENT_SPEECH_SECONDS", "48"))))
# On a gaming or watchlist stream, listen for "clip that" and the creator's trigger phrases with the
# speech model already on this machine. The words are thrown away afterwards, so game audio never becomes
# subtitles or a quote. 0 turns that listening off and drops the audio the way it did before.
GAMING_TRIGGERS = env("PEAKCUT_GAMING_TRIGGERS", "1") != "0"
# Public live chat on YouTube and Kick, counted like Twitch chat. No key and no login: the feed is the one
# the watch page already uses. 0 turns that platform off, and a failure leaves loudness and the quiet
# picture windows working. On by default because a failure only costs a short wait, not the recording.
YOUTUBE_CHAT = env("PEAKCUT_YOUTUBE_CHAT", "1") != "0"
KICK_CHAT = env("PEAKCUT_KICK_CHAT", "1") != "0"
# Laughs, hype, shock and "clip it" in the chat already being read. Counted locally, against this
# channel's own recent level. The words are not kept. 0 leaves the old people-per-second count only.
CHAT_REACTIONS = env("PEAKCUT_CHAT_REACTIONS", "1") != "0"
# Newly published videos and past broadcasts of watchlist channels, not only live streams.
# 0 turns that pass off. A live recording still comes first, and nothing is posted on its own.
VOD_WATCH = env("PEAKCUT_VOD_WATCH", "1") != "0"
# Public chat replay on a Twitch VOD or a YouTube livestream recording. Same rate and reaction
# labels as a live chat, measured against this video's own baseline. No key and no login.
# The message text is not stored. 0 leaves moment picking on the signals it already had.
VOD_CHAT = env("PEAKCUT_VOD_CHAT", "1") != "0"
# YouTube's public RSS feed needs no key. A handle becomes a channel id through the official
# Data API when PEAKCUT_YOUTUBE_API_KEY is set, and otherwise by reading the public channel page
# (the same kind of read as the live check, not a documented contract). 0 turns YouTube off.
YOUTUBE_VOD = env("PEAKCUT_YOUTUBE_VOD", "1") != "0"
# Helix is used when both a client id and a secret are set. Otherwise the same public web query
# as the live check is used. That query is unofficial. 0 turns Twitch uploads and past broadcasts off.
TWITCH_VOD = env("PEAKCUT_TWITCH_VOD", "1") != "0"
# Kick's public channel video list, on the same host as the live check. Not a documented contract.
# 0 turns Kick uploads and past broadcasts off.
KICK_VOD = env("PEAKCUT_KICK_VOD", "1") != "0"


def _vod_lookback():
    try:
        return max(1, min(20, int(env("PEAKCUT_VOD_LOOKBACK", "15") or "15")))
    except ValueError:
        return 15


VOD_LOOKBACK = _vod_lookback()


def _vod_int(name, default, low, high):
    """A whole-number setting, kept inside low and high. A value that is not a number uses the default."""
    try:
        value = int(env(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


# Videos noticed but not started yet. The platform list is only the last few entries, so this
# is what keeps one from disappearing while a live recording still has the machine.
VOD_QUEUE_MAX = _vod_int("PEAKCUT_VOD_QUEUE_MAX", 30, 1, 60)


def _vod_max_age():
    """Hours before a noticed video is dropped. 0 keeps it until the queue itself is full."""
    raw = env("PEAKCUT_VOD_MAX_AGE_HOURS", "72")
    try:
        value = float(raw if str(raw).strip() else "72")
    except (TypeError, ValueError):
        return 72.0
    if value <= 0:
        return 0.0
    return min(336.0, value)


VOD_MAX_AGE_HOURS = _vod_max_age()


def youtube_api_key() -> str:
    """Optional YouTube Data API key. Empty means the public page is read instead."""
    return (env("PEAKCUT_YOUTUBE_API_KEY") or "").strip()


def twitch_app() -> tuple:
    """Optional Twitch application credentials for the official Helix API. Both or neither."""
    return (env("PEAKCUT_TWITCH_CLIENT_ID") or "").strip(), (env("PEAKCUT_TWITCH_CLIENT_SECRET") or "").strip()
# On a finished gaming clip, try to caption the streamer's voice in the mixed track.
# 0 leaves that track without captions. The clip still plays the mix either way.
VOICE = env("PEAKCUT_VOICE", "1") != "0"
# 1 also burns words that could not be tied to anyone, as plain audio captions.
# They are not a quote and are not used as the hook. 0 (the default) drops them.
AUDIBLE_CAPTIONS = env("PEAKCUT_AUDIBLE_CAPTIONS", "0") == "1"
AI_PROVIDER = env("PEAKCUT_AI_PROVIDER", "gemini").strip().lower()            # gemini, openai, xai, groq, openrouter, anthropic, ollama, custom
AI_MODELS = [m.strip() for m in env("PEAKCUT_AI_MODELS", "").split(",") if m.strip()]   # tried in this order
AI_BASE_URL = env("PEAKCUT_AI_BASE_URL", "").rstrip("/")                      # only for "custom", or to override a provider's address


def ai_key() -> str:
    return _secret("PEAKCUT_AI_KEY", "PEAKCUT_AI_KEY_FILE", r"\S{8,}")


def ai_ready() -> bool:
    from . import ai
    return ai.ready()


# ---------------------------------------------------------------- account emails (see mailer.py)
SMTP_HOST = env("PEAKCUT_SMTP_HOST", "")
SMTP_PORT = int(env("PEAKCUT_SMTP_PORT", "587"))
SMTP_USER = env("PEAKCUT_SMTP_USER", "")
MAIL_FROM = env("PEAKCUT_MAIL_FROM", "")
CONTACT_EMAIL = env("PEAKCUT_CONTACT_EMAIL", "")
LEGAL_NAME = env("PEAKCUT_LEGAL_NAME", "")            # the business that runs PeakCut, for the legal pages
LEGAL_COUNTRY = env("PEAKCUT_LEGAL_COUNTRY", "")      # whose law applies, for the terms
# Set to 1 on a public site with email set up: password sign-ups must then confirm their address before clipping.
VERIFY_EMAIL = env("PEAKCUT_VERIFY_EMAIL", "0") == "1"


def smtp_password() -> str:
    return _secret("PEAKCUT_SMTP_PASSWORD", "PEAKCUT_SMTP_PASSWORD_FILE", r"\S{4,}")


# ---------------------------------------------------------------- Google (sign in with Google, and connecting YouTube)
def google_client() -> tuple:
    """(client id, client secret). Either GOOGLE_CLIENT_ID/SECRET, or GOOGLE_CLIENT_FILE = the JSON Google lets you download."""
    return _keep("google", _read_google_client)


def _read_google_client() -> tuple:
    if env("GOOGLE_CLIENT_ID") and env("GOOGLE_CLIENT_SECRET"):
        return env("GOOGLE_CLIENT_ID").strip(), env("GOOGLE_CLIENT_SECRET").strip()
    path = env("GOOGLE_CLIENT_FILE")
    if path and Path(path).exists():
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            web = data.get("web") or data.get("installed") or {}
            return web.get("client_id", ""), web.get("client_secret", "")
        except ValueError:
            pass
    return "", ""


# ---------------------------------------------------------------- video
MAX_SOURCE_HEIGHT = 1080
OUT_W, OUT_H, OUT_FPS = 1080, 1920, max(1, min(60, int(env("PEAKCUT_OUT_FPS", "30"))))
FFMPEG_THREADS = max(1, int(env("PEAKCUT_FFMPEG_THREADS", "1")))
