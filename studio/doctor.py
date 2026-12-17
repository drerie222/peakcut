"""Is this PeakCut ready to run? Read-only.

    python -m studio.doctor
    python -m studio.doctor --hetzner

Prints one line per check: OK, WARNUNG or FEHLER, and how to fix a problem.
Exits 0 when nothing is a FEHLER, and 1 when something is.

Nothing is saved and no service is called. A key is only checked for shape.
On the command line, one empty file is created in the data folder and deleted
again, to see whether that folder can be written. The dashboard skips that
file and uses the permission bits instead.

--hetzner, on the computer you deploy from, also reads deploy/docker-compose.hetzner.yml
and checks the values that file will force. It does not see the server's disk.
Inside the container the same command reads the environment the process really has.
"""
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
MIN_FFMPEG = (4, 4, 0)
PROFILE_DISK_GB = 80
_CACHE = {"at": 0.0, "digest": "", "rows": []}

# Keep these in step with deploy/docker-compose.hetzner.yml. force means the compose
# environment block wins over .env. The others are ${VAR:-default}: a value already set stays.
PROFILE = (
    ("PEAKCUT_ACCOUNTS", "1", 'PEAKCUT_ACCOUNTS: "1"', True),
    ("PEAKCUT_ALLOW_SIGNUP", "0", 'PEAKCUT_ALLOW_SIGNUP: "0"', True),
    ("PEAKCUT_DRAFT_ONLY", "1", 'PEAKCUT_DRAFT_ONLY: "1"', True),
    ("PEAKCUT_LOW_RESOURCE", "1", 'PEAKCUT_LOW_RESOURCE: "1"', True),
    ("PEAKCUT_MIN_FREE_DISK_GB", "12", 'PEAKCUT_MIN_FREE_DISK_GB: "${PEAKCUT_MIN_FREE_DISK_GB:-12}"', False),
    ("PEAKCUT_DISK_TIGHT_GB", "16", 'PEAKCUT_DISK_TIGHT_GB: "${PEAKCUT_DISK_TIGHT_GB:-16}"', False),
    ("PEAKCUT_RAW_RETENTION_HOURS", "168", 'PEAKCUT_RAW_RETENTION_HOURS: "${PEAKCUT_RAW_RETENTION_HOURS:-168}"', False),
    ("PEAKCUT_CLIP_RETENTION_HOURS", "336", 'PEAKCUT_CLIP_RETENTION_HOURS: "${PEAKCUT_CLIP_RETENTION_HOURS:-336}"', False),
    ("PEAKCUT_CLIP_HOLD_HOURS", "720", 'PEAKCUT_CLIP_HOLD_HOURS: "${PEAKCUT_CLIP_HOLD_HOURS:-720}"', False),
    ("PEAKCUT_STORAGE_BUDGET_GB", "40", 'PEAKCUT_STORAGE_BUDGET_GB: "${PEAKCUT_STORAGE_BUDGET_GB:-40}"', False),
    ("PEAKCUT_MAX_LIVE_HOURS", "6", 'PEAKCUT_MAX_LIVE_HOURS: "${PEAKCUT_MAX_LIVE_HOURS:-6}"', False),
    ("PEAKCUT_MAX_VIDEO_HOURS", "2", 'PEAKCUT_MAX_VIDEO_HOURS: "${PEAKCUT_MAX_VIDEO_HOURS:-2}"', False),
)
_IMAGE = {
    "PEAKCUT_HOST": "0.0.0.0",
    "PEAKCUT_PORT": "8765",
    "PEAKCUT_TRUST_PROXY": "1",
    "PEAKCUT_TRUSTED_PROXIES": "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7",
}
_PROVIDERS = {"gemini", "openai", "xai", "groq", "openrouter", "anthropic", "ollama", "custom"}
_ALIASES = {"google": "gemini", "grok": "xai", "claude": "anthropic", "local": "ollama"}
_NO_KEY = {"ollama", "custom"}
_PLACEHOLDERS = {
    "change-me", "changeme", "change-me-to-a-long-random-string", "your-key", "your_key",
    "paste-your-key", "placeholder", "example", "password", "secret", "xxx", "todo", "sk-xxx", "replace-me",
}
_DISCORD = (
    "DISCORD_CLIPS_WEBHOOK_URL",
    "DISCORD_LIVE_WEBHOOK_URL",
    "DISCORD_STATUS_WEBHOOK_URL",
)
_DISCORD_RE = re.compile(r"https://discord\.com/api/(?:v[0-9]+/)?webhooks/[0-9]+/[A-Za-z0-9_-]+\Z")
_CHANNEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,79}\Z")
_DOMAIN = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+\Z")
_VERSION = re.compile(r"ffmpeg version\s+n?(\d+)\.(\d+)(?:\.(\d+))?")
_ENCODER = re.compile(r"^ \S{6} (\S+)")
_FILTER = re.compile(r"^ \S{3} (\S+)")
_LABEL = {"ok": "OK", "warn": "WARNUNG", "error": "FEHLER"}
HELP = """\
PeakCut-Prüfung. Ändert nichts und ruft keinen Dienst auf.

  python -m studio.doctor
  python -m studio.doctor --hetzner

Jede Zeile ist OK, WARNUNG oder FEHLER. Exit-Code 1, sobald ein FEHLER dabei ist.
--hetzner liest auf diesem Computer die .env und die festen Werte aus
deploy/docker-compose.hetzner.yml. Die Serverplatte prüft der Befehl im Container.
"""


class Finding:
    def __init__(self, level, code, title, detail):
        self.level = level
        self.code = code
        self.title = title
        self.detail = detail

    def public(self):
        return {"level": self.level, "code": self.code, "title": self.title[:80], "hint": self.detail[:500]}

    def __repr__(self):
        return f"Finding({self.level}, {self.code}, {self.title})"


class Report:
    def __init__(self):
        self.items = []

    def add(self, level, code, title, detail):
        text = " ".join(str(detail).split())
        self.items.append(Finding(level, code, title, text))

    def ok(self, code, title, detail):
        self.add("ok", code, title, detail)

    def warn(self, code, title, detail):
        self.add("warn", code, title, detail)

    def error(self, code, title, detail):
        self.add("error", code, title, detail)


def failed(findings) -> bool:
    return any(item.level == "error" for item in findings)


def parse_version(text):
    match = _VERSION.search(text or "")
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())


def _column(text, pattern):
    found = set()
    for line in (text or "").splitlines():
        match = pattern.match(line)
        if match:
            found.add(match.group(1))
    return found


def parse_encoders(text):
    return _column(text, _ENCODER)


def parse_filters(text):
    return _column(text, _FILTER)


def ffmpeg_argv(binary):
    """Local questions only. None of these opens a stream or sends a key."""
    return (
        [binary, "-hide_banner", "-version"],
        [binary, "-hide_banner", "-encoders"],
        [binary, "-hide_banner", "-filters"],
    )


def _which(name, env):
    folder = (env.get("PEAKCUT_FFMPEG_DIR") or "").strip()
    if folder:
        candidate = Path(folder) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which(name, path=env.get("PATH")) or ""


def _run(argv):
    proc = subprocess.run(argv, capture_output=True, timeout=4, check=False)
    return ((proc.stdout or b"") + b"\n" + (proc.stderr or b"")).decode("utf-8", "replace")


def probe_ffmpeg(env):
    binary = _which("ffmpeg", env)
    probe = _which("ffprobe", env)
    info = {"ffmpeg": binary, "ffprobe": probe, "version": None, "encoders": set(), "filters": set(), "error": ""}
    if not binary:
        info["error"] = "missing"
        return info
    try:
        version, encoders, filters = [_run(cmd) for cmd in ffmpeg_argv(binary)]
    except (OSError, subprocess.TimeoutExpired):
        info["error"] = "failed"
        return info
    info["version"] = parse_version(version)
    info["encoders"] = parse_encoders(encoders)
    info["filters"] = parse_filters(filters)
    if info["version"] is None and not version.strip():
        info["error"] = "failed"
    return info


def real_disk(path):
    target = path if Path(path).exists() else Path(path).parent
    if not target.exists():
        return None
    try:
        usage = shutil.disk_usage(target)
    except OSError:
        return None
    return usage.total, usage.free


def real_writable(path, *, probe):
    """Whether path can take PeakCut's files. probe writes one empty file and deletes it."""
    path = Path(path)
    try:
        if path.exists():
            if not path.is_dir():
                return "file"
            if not os.access(path, os.W_OK):
                return "denied"
            if not probe:
                return "ok"
            marker = path / ".peakcut-doctor-probe"
            if marker.exists():
                return "ok"
            try:
                fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                return "ok"
            except OSError:
                return "denied"
            os.close(fd)
            try:
                os.unlink(marker)
            except OSError:
                pass
            return "ok"
        parent = path.parent
        if parent.is_dir() and os.access(parent, os.W_OK):
            return "parent_ok"
    except OSError:
        return "denied"
    return "parent_denied"


def read_env(root, base=None):
    """A copy of the environment plus .env, the same way the server reads it. The process is left as it was."""
    env = dict(os.environ if base is None else base)
    try:
        text = (Path(root) / ".env").read_text(encoding="utf-8")
    except OSError:
        return env
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return env


def in_container() -> bool:
    return Path("/.dockerenv").is_file() or Path("/run/.containerenv").is_file()


def _loopback(host) -> bool:
    name = (host or "").strip().lower()
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _server(env, *, hetzner, container) -> bool:
    if hetzner or container:
        return True
    return not _loopback(env.get("PEAKCUT_HOST") or "127.0.0.1")


def _prepare(env, root, *, hetzner, container):
    """The environment the checks should see. The caller's dict is not changed."""
    env = {str(key): "" if value is None else str(value) for key, value in env.items()}
    found = []
    if not hetzner or container:
        return env, found
    report = Report()
    path = Path(root) / "deploy" / "docker-compose.hetzner.yml"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = ""
        report.error("compose", "Profil",
                     "deploy/docker-compose.hetzner.yml fehlt. Ohne diese Datei setzt der Start die Grenzen des kleinen Servers nicht.")
    missing = [name for name, _value, needle, _force in PROFILE if needle not in text]
    if text and missing:
        report.error("compose", "Profil",
                     "In deploy/docker-compose.hetzner.yml fehlt: " + ", ".join(missing) + ". "
                     "Das kleine Profil braucht Anmeldung, nur Entwürfe, und die Plattengrenzen.")
    for key, value in _IMAGE.items():
        if not (env.get(key) or "").strip():
            env[key] = value
    if text:
        for key, value, needle, force in PROFILE:
            if needle not in text:
                continue
            if force or not (env.get(key) or "").strip():
                env[key] = value
    found.extend(report.items)
    return env, found


def _num(text):
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _low(env) -> bool:
    return (env.get("PEAKCUT_LOW_RESOURCE") or "1").strip() == "1"


def _profile_value(env, name, low, high="0"):
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return _num(low if _low(env) else high), False
    return _num(raw), True


def _gb(value) -> str:
    text = f"{float(value):.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    return text.replace(".", ",")


def _hours(value) -> str:
    if value == int(value):
        return str(int(value))
    return _gb(value)


def _ver(version) -> str:
    return ".".join(str(part) for part in version)


def _quiet(report, mark):
    return len(report.items) == mark


def data_dir(env, root):
    """The folder PeakCut would use, and a move it was asked to do. Nothing is created or moved."""
    raw = (env.get("PEAKCUT_DATA") or "").strip()
    if raw:
        path = Path(raw)
        if not path.is_absolute():
            path = Path(root) / path
        return path, ""
    storage = (env.get("PEAKCUT_STORAGE_FILE") or "").strip()
    storage_path = Path(storage) if storage else Path(root) / "storage.json"
    if not storage_path.is_absolute():
        storage_path = Path(root) / storage_path
    try:
        chosen = json.loads(storage_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        chosen = {}
    if isinstance(chosen, dict) and chosen.get("path"):
        return Path(str(chosen["path"])), str(chosen.get("move_from") or "")
    return Path(root) / "data", ""


def _saved_ai(path, reader):
    if reader is not None:
        return reader(path)
    file = Path(path) / "ai.json"
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except OSError:
        return None
    except ValueError:
        return {"_bad": True}
    if not isinstance(raw, dict) or not raw.get("provider"):
        return None
    return raw


def check_python(report, version=None):
    version = sys.version_info if version is None else version
    if version < (3, 10):
        report.error("python", "Python",
                     f"Python {version[0]}.{version[1]} ist zu alt. PeakCut braucht 3.10 oder neuer.")
    else:
        report.ok("python", "Python", f"Python {version[0]}.{version[1]} ist neu genug.")


def check_ffmpeg(report, env, info):
    info = info or {}
    binary = info.get("ffmpeg") or ""
    probe = info.get("ffprobe") or ""
    if not binary or not probe:
        missing = [name for name, present in (("ffmpeg", binary), ("ffprobe", probe)) if not present]
        report.error("ffmpeg", "ffmpeg",
                     f"{' und '.join(missing)} fehlt. PeakCut schneidet damit kein Video. "
                     "Installiere ffmpeg (auf Ubuntu: sudo apt install ffmpeg) und starte die Prüfung erneut. "
                     "Liegt es in einem eigenen Ordner, setze PEAKCUT_FFMPEG_DIR auf diesen Ordner.")
        return
    if info.get("error") == "failed" or not info.get("version"):
        report.error("ffmpeg", "ffmpeg",
                     "ffmpeg ist da, aber die Version ließ sich nicht lesen. Installiere es neu und prüfe ffmpeg -version.")
        return
    version = tuple(list(info["version"]) + [0, 0, 0])[:3]
    shown = _ver(version)
    if tuple(version) < MIN_FFMPEG:
        report.error("ffmpeg", "ffmpeg",
                     f"ffmpeg {shown} ist älter als 4.4. PeakCut braucht libx264, aac, den Filter ass und loudnorm. "
                     "Installiere ein aktuelles ffmpeg (auf Ubuntu: sudo apt install ffmpeg).")
        return
    missing = []
    if "libx264" not in (info.get("encoders") or ()):
        missing.append("libx264")
    if "aac" not in (info.get("encoders") or ()):
        missing.append("aac")
    if "ass" not in (info.get("filters") or ()):
        missing.append("den Filter ass")
    if missing:
        report.error("ffmpeg", "ffmpeg",
                     f"ffmpeg {shown} kann {', '.join(missing)} nicht. Das Paket braucht libx264, aac und libass. "
                     "Installiere das volle ffmpeg, nicht eine abgespeckte Fassung.")
        return
    folder = (env.get("PEAKCUT_FFMPEG_DIR") or "").strip()
    extra = ""
    if folder:
        try:
            if Path(binary).resolve().parent != Path(folder).resolve():
                extra = " PEAKCUT_FFMPEG_DIR zeigt woanders hin; benutzt wird die Fassung im PATH."
        except OSError:
            extra = ""
    report.ok("ffmpeg", "ffmpeg", f"ffmpeg {shown} und ffprobe sind da, mit libx264, aac und dem Filter ass.{extra}")


def check_data(report, path, state, move):
    path = Path(path)
    if move:
        report.warn("data", "Datenordner",
                    f"storage.json will beim nächsten Start von {move} nach {path} verschieben. "
                    "Diese Prüfung verschiebt nichts. Wenn der Umzug nicht gewollt ist, nimm move_from aus der Datei.")
    messages = {
        "ok": f"{path} ist beschreibbar.",
        "parent_ok": f"{path} gibt es noch nicht. Der Ordner darüber ist beschreibbar, der Start legt ihn an.",
        "denied": f"{path} ist nicht beschreibbar. Der Benutzer, unter dem PeakCut läuft, braucht Schreibrecht auf diesem Ordner.",
        "file": f"{path} ist eine Datei, kein Ordner. Trag in PEAKCUT_DATA einen Ordner ein.",
        "parent_denied": f"{path} gibt es nicht, und der Ordner darüber ist nicht beschreibbar. Leg den Ordner an oder wähl einen anderen PEAKCUT_DATA.",
    }
    if state == "ok":
        blocked = []
        for name in ("users", "models", "tmp", "fonts"):
            sub = path / name
            try:
                if sub.exists() and (not sub.is_dir() or not os.access(sub, os.W_OK)):
                    blocked.append(name)
            except OSError:
                blocked.append(name)
        if blocked:
            report.error("data", "Datenordner",
                         f"In {path} ist nicht beschreibbar: {', '.join(blocked)}. "
                         "PeakCut legt dort Konten, das Sprachmodell und Zwischendateien ab.")
            return
    if state in {"denied", "file", "parent_denied"}:
        report.error("data", "Datenordner", messages[state])
    elif state in messages:
        report.ok("data", "Datenordner", messages[state])
    else:
        report.error("data", "Datenordner", f"{path} ließ sich nicht prüfen.")
    try:
        length = len(str(path.resolve()))
    except OSError:
        length = len(str(path))
    if length > 100:
        report.warn("data", "Datenordner",
                    f"Der Pfad ist {length} Zeichen lang. Unter Windows scheitert ffmpeg an Pfaden über 260 Zeichen. "
                    "Ein kurzer Ordner wie C:\\peakcut oder ~/peakcut ist sicherer.")


def check_disk(report, env, path, usage, *, server, assume_gb):
    mark = len(report.items)
    raw_min = env.get("PEAKCUT_MIN_FREE_DISK_GB")
    if raw_min is None or str(raw_min).strip() == "":
        min_free = 3.0
    else:
        min_free = _num(raw_min)
    if min_free is None:
        report.error("disk", "Platte",
                     "PEAKCUT_MIN_FREE_DISK_GB ist keine Zahl. Der Start bricht damit ab. Das Profil setzt 12.")
        min_free = None
    elif min_free < 0:
        report.error("disk", "Platte",
                     "PEAKCUT_MIN_FREE_DISK_GB ist negativ. Setze die Reserve in GB, im Profil 12.")
        min_free = None
    elif server and min_free < 1:
        report.error("disk", "Platte",
                     "Die Reserve ist unter 1 GB. Neue Aufnahmen laufen dann, bis die Platte voll ist. "
                     "Setze PEAKCUT_MIN_FREE_DISK_GB mindestens auf 12, wie im Hetzner-Profil.")
    elif server and min_free < 12:
        report.warn("disk", "Platte",
                    f"Die Reserve ist {_gb(min_free)} GB. Das Hetzner-Profil rechnet mit 12 GB, damit nach dem Aufräumen noch Platz bleibt.")
    raw_tight = env.get("PEAKCUT_DISK_TIGHT_GB")
    if raw_tight is None or str(raw_tight).strip() == "":
        tight = min_free
    else:
        tight = _num(raw_tight)
        if tight is None:
            report.error("disk", "Platte",
                         "PEAKCUT_DISK_TIGHT_GB ist keine Zahl. Der Start bricht damit ab. Das Profil setzt 16.")
            tight = min_free
        elif tight < 0:
            report.error("disk", "Platte", "PEAKCUT_DISK_TIGHT_GB ist negativ. Das Profil setzt 16.")
            tight = min_free
        elif min_free is not None and tight < min_free:
            report.warn("disk", "Platte",
                        f"PEAKCUT_DISK_TIGHT_GB liegt unter der harten Reserve. Beim Start gilt die Reserve: "
                        f"nur eine Aufnahme läuft unter {_gb(min_free)} GB.")
            tight = min_free
    budget, _explicit_budget = _profile_value(env, "PEAKCUT_STORAGE_BUDGET_GB", "40", "0")
    if budget is None:
        report.error("disk", "Platte",
                     "PEAKCUT_STORAGE_BUDGET_GB ist keine Zahl. Der Start bricht damit ab. Das Profil setzt 40, 0 schaltet das Budget aus.")
    elif budget < 0:
        report.error("disk", "Platte",
                     "PEAKCUT_STORAGE_BUDGET_GB ist negativ. Der Start liest das als 0 und schaltet das Budget aus. Setze 40 oder 0.")
        budget = None
    elif server and budget == 0:
        report.warn("disk", "Platte",
                    "PEAKCUT_STORAGE_BUDGET_GB ist 0, das Ordnerbudget ist aus. Das Profil setzt 40, damit der Ordner die Platte nicht füllt.")
    if budget is not None and budget > 0 and min_free is not None:
        need = budget + min_free
        total = float(assume_gb) if assume_gb else (usage[0] / 1e9 if usage else None)
        if total is not None and need > total + 0.05:
            where = "die 80-GB-Platte des Profils" if assume_gb else f"die Platte ({_gb(total)} GB)"
            report.error("disk", "Platte",
                         f"Ordnerbudget {_gb(budget)} GB plus Reserve {_gb(min_free)} GB sind mehr als {where}. "
                         "Senke PEAKCUT_STORAGE_BUDGET_GB oder die Reserve. Das Profil rechnet mit 40 GB und 12 GB auf 80 GB.")
    if assume_gb is None:
        if usage is None:
            report.warn("disk", "Platte", "Die freie Platte ließ sich nicht lesen. Prüfe den Datenordner und df.")
        elif min_free is not None and usage[1] / 1e9 < min_free:
            report.error("disk", "Platte",
                         f"Frei sind {_gb(usage[1] / 1e9)} GB, die Reserve ist {_gb(min_free)} GB. "
                         "Neue Aufnahmen und Renders starten nicht. Lösche Dateien oder vergrößere die Platte.")
        elif tight is not None and usage[1] / 1e9 < tight:
            report.warn("disk", "Platte",
                        f"Frei sind {_gb(usage[1] / 1e9)} GB. Unter {_gb(tight)} GB läuft nur eine Aufnahme, bis wieder etwas mehr frei ist.")
    if assume_gb is not None:
        report.ok("disk_host", "Platte",
                  "Die freie Platte dieses Computers ist nicht die des Servers. Budget und Reserve werden gegen 80 GB geprüft. "
                  "Den Füllstand prüft python -m studio.doctor im Container.")
    if _quiet(report, mark) and min_free is not None:
        budget_text = "kein Ordnerbudget" if not budget else f"Ordnerbudget {_gb(budget)} GB"
        free = ""
        if usage is not None:
            free = f" Frei sind {_gb(usage[1] / 1e9)} GB."
        tight_text = _gb(tight) if tight is not None else _gb(min_free)
        report.ok("disk", "Platte",
                  f"Reserve {_gb(min_free)} GB, nur eine Aufnahme unter {tight_text} GB, {budget_text}.{free}")


def check_retention(report, env, *, server):
    mark = len(report.items)
    rows = (
        ("PEAKCUT_RAW_RETENTION_HOURS", "168", "Rohdateien"),
        ("PEAKCUT_CLIP_RETENTION_HOURS", "336", "gewöhnliche Clips"),
        ("PEAKCUT_CLIP_HOLD_HOURS", "720", "Prüfung und Entwürfe"),
    )
    values = {}
    for name, low, label in rows:
        value, _explicit = _profile_value(env, name, low, "0")
        if value is None:
            report.error("retention", "Aufbewahrung",
                         f"{name} ist keine Zahl. Der Start bricht damit ab. Setze Stunden, zum Beispiel {low}, oder 0 zum Abschalten.")
            continue
        if value < 0:
            report.error("retention", "Aufbewahrung",
                         f"{name} ist negativ. Der Start liest das als 0 und schaltet die Frist aus. Setze eine Zahl ab 0.")
            continue
        values[name] = value
        if server and value == 0:
            report.warn("retention", "Aufbewahrung",
                        f"{name} ist 0, die Frist für {label} ist aus. Das Hetzner-Profil setzt {low} Stunden. "
                        "0 behält die Dateien, bis die Platte voll ist.")
    hold = values.get("PEAKCUT_CLIP_HOLD_HOURS")
    clip = values.get("PEAKCUT_CLIP_RETENTION_HOURS")
    if hold is not None and clip is not None and hold > 0 and clip > 0 and hold < clip:
        report.warn("retention", "Aufbewahrung",
                    f"PEAKCUT_CLIP_HOLD_HOURS ({_hours(hold)}) liegt unter der Clip-Frist ({_hours(clip)}). "
                    "Beim Start gilt für Entwürfe dann dieselbe Frist. Setze die Haltefrist mindestens so hoch.")
    budget, _explicit = _profile_value(env, "PEAKCUT_STORAGE_BUDGET_GB", "40", "0")
    raw_link = env.get("PEAKCUT_BUFFER_LINK_HOURS")
    if raw_link is not None and str(raw_link).strip() != "":
        hours = _num(raw_link)
        if hours is None:
            report.warn("retention", "Aufbewahrung",
                        "PEAKCUT_BUFFER_LINK_HOURS ist keine Zahl. Der Link gilt dann 24 Stunden. Setze eine Zahl von 1 bis 168.")
        elif hours < 1 or hours > 168:
            report.warn("retention", "Aufbewahrung",
                        "PEAKCUT_BUFFER_LINK_HOURS liegt außerhalb von 1 bis 168. Der Link wird auf diese Grenze gesetzt.")
    if _quiet(report, mark) and len(values) == 3 and budget is not None and budget >= 0:
        budget_text = "kein Ordnerbudget" if budget == 0 else f"Ordnerbudget {_gb(budget)} GB"
        report.ok("retention", "Aufbewahrung",
                  f"Rohdateien {_hours(values['PEAKCUT_RAW_RETENTION_HOURS'])} Stunden, "
                  f"gewöhnliche Clips {_hours(values['PEAKCUT_CLIP_RETENTION_HOURS'])}, "
                  f"Prüfung und Entwürfe {_hours(values['PEAKCUT_CLIP_HOLD_HOURS'])}, {budget_text}.")


def check_accounts(report, env, *, server):
    host = (env.get("PEAKCUT_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    accounts = (env.get("PEAKCUT_ACCOUNTS") or "0").strip()
    allow = (env.get("PEAKCUT_ALLOW_OPEN_BIND") or "").strip()
    on = accounts == "1"
    loop = _loopback(host)
    if not on and not loop:
        if allow == "1":
            report.error("accounts", "Anmeldung",
                         f"Die Anmeldung ist aus und PEAKCUT_ALLOW_OPEN_BIND=1 lässt PeakCut auf {host} hören. "
                         "Wer die Adresse kennt, kann das Studio und den KI-Schlüssel benutzen. "
                         "Für den Server setze PEAKCUT_ACCOUNTS=1 und entferne die Ausnahme. "
                         "Nur dieser Computer: PEAKCUT_HOST=127.0.0.1.")
        else:
            report.error("accounts", "Anmeldung",
                         f"Die Anmeldung ist aus und PeakCut würde auf {host} hören. Der Start bricht deshalb ab. "
                         "Setze PEAKCUT_ACCOUNTS=1. Nur genau 1 zählt. Oder höre nur hier mit PEAKCUT_HOST=127.0.0.1.")
        return
    if accounts not in {"", "0", "1"} and loop:
        report.warn("accounts", "Anmeldung",
                    "PEAKCUT_ACCOUNTS gilt nur bei genau 1. Jetzt ist die Anmeldung aus. Setze 1, wenn sich Leute anmelden sollen.")
        return
    if server and loop:
        report.warn("accounts", "Anmeldung",
                    f"PEAKCUT_HOST ist {host}. Das Image hört auf 0.0.0.0, damit Caddy im Docker-Netz rankommt. "
                    "Eine Zeile in der Umgebung überschreibt das. Entferne PEAKCUT_HOST oder setze 0.0.0.0.")
        return
    if on:
        report.ok("accounts", "Anmeldung", f"Die Anmeldung ist an. PeakCut hört auf {host}.")
    else:
        report.ok("accounts", "Anmeldung",
                  "Die Anmeldung ist aus. Das ist in Ordnung, solange nur dieser Computer zuhört (127.0.0.1).")


def check_drafts(report, env, *, server):
    draft = (env.get("PEAKCUT_DRAFT_ONLY") or "").strip()
    if server and draft != "1":
        report.error("drafts", "Entwürfe",
                     "PEAKCUT_DRAFT_ONLY ist nicht 1, also kann PeakCut direkt veröffentlichen. "
                     "Setze PEAKCUT_DRAFT_ONLY=1. Nur genau 1 zählt. "
                     "Das Hetzner-Profil setzt das in deploy/docker-compose.hetzner.yml.")
    elif draft == "1":
        report.ok("drafts", "Entwürfe", "Es entstehen nur Buffer-Entwürfe. Ein direkter Post ist aus.")
    else:
        report.ok("drafts", "Entwürfe",
                  "Direktes Posten ist an. Auf dem kleinen Server setzt das Profil PEAKCUT_DRAFT_ONLY=1.")


def _network(token) -> bool:
    try:
        if "/" in token:
            ipaddress.ip_network(token, strict=False)
        else:
            ipaddress.ip_address(token)
    except ValueError:
        return False
    return True


def _everyone(token) -> bool:
    try:
        if "/" not in token:
            return False
        return ipaddress.ip_network(token, strict=False).prefixlen == 0
    except ValueError:
        return False


def _loopback_token(token) -> bool:
    try:
        if "/" in token:
            net = ipaddress.ip_network(token, strict=False)
            return bool(net.prefixlen) and net.network_address.is_loopback and net.broadcast_address.is_loopback
        return ipaddress.ip_address(token).is_loopback
    except ValueError:
        return False


def check_proxy(report, env, *, server):
    mark = len(report.items)
    flag = (env.get("PEAKCUT_TRUST_PROXY") or "").strip()
    if flag not in {"", "0", "1"}:
        report.error("proxy", "Proxy",
                     "PEAKCUT_TRUST_PROXY gilt nur bei genau 1. Jeder andere Wert lässt weitergeleitete Adressen aus, "
                     "auch wenn er nach an aussieht. Setze 1 oder nimm die Zeile raus.")
        return
    on = flag == "1"
    raw = env.get("PEAKCUT_TRUSTED_PROXIES")
    explicit = raw is not None and str(raw).strip() != ""
    bad, tokens = [], []
    if explicit:
        for part in str(raw).replace(",", " ").split():
            if _network(part):
                tokens.append(part)
            else:
                bad.append(part[:40])
    else:
        tokens = ["127.0.0.1", "::1"]
    if bad:
        shown = ", ".join(bad[:5])
        if on:
            report.error("proxy", "Proxy",
                         f"In PEAKCUT_TRUSTED_PROXIES ist etwas keine Adresse und kein Netz: {shown}. "
                         "Das wird verworfen. Trag IP-Adressen oder Netze wie 172.16.0.0/12 ein.")
        else:
            report.warn("proxy", "Proxy",
                        f"PEAKCUT_TRUSTED_PROXIES enthält {shown}, zählt aber nicht, weil PEAKCUT_TRUST_PROXY nicht 1 ist.")
    if on and any(_everyone(token) for token in tokens):
        report.error("proxy", "Proxy",
                     "PEAKCUT_TRUSTED_PROXIES lässt jede Adresse als Proxy gelten. "
                     "Dann darf jede Verbindung eine Besucheradresse erfinden. Trag nur den Proxy ein, "
                     "zum Beispiel die privaten Netze aus dem Image.")
    header = (env.get("PEAKCUT_CLIENT_IP_HEADER") or "").strip()
    if header and not on:
        report.warn("proxy", "Proxy",
                    "PEAKCUT_CLIENT_IP_HEADER ist gesetzt, wird aber ignoriert, solange PEAKCUT_TRUST_PROXY nicht 1 ist.")
    if explicit and not on and not bad:
        report.warn("proxy", "Proxy",
                    "PEAKCUT_TRUSTED_PROXIES ist gesetzt, gilt aber nicht, weil PEAKCUT_TRUST_PROXY nicht 1 ist. "
                    "Setze die 1, oder nimm die Liste raus.")
    if server and not on:
        report.warn("proxy", "Proxy",
                    "PeakCut hört nicht nur auf diesem Computer, und weitergeleitete Adressen sind aus. "
                    "Hinter Caddy sieht dann jeder Besucher wie der Proxy aus und teilt sich ein Limit. "
                    "Setze PEAKCUT_TRUST_PROXY=1. Das Image tut das. Eine 0 in der Umgebung überschreibt es.")
    if (server and on and tokens and not any(_everyone(token) for token in tokens)
            and all(_loopback_token(token) for token in tokens)):
        report.warn("proxy", "Proxy",
                    "Weitergeleitete Adressen gelten nur für diesen Computer. Caddy im Docker-Netz ist dort nicht dabei. "
                    "Nimm PEAKCUT_TRUSTED_PROXIES raus, damit die privaten Netze aus dem Image gelten, "
                    "oder trag sie selbst ein: 127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7.")
    if _quiet(report, mark):
        if on:
            report.ok("proxy", "Proxy",
                      "Weitergeleitete Adressen gelten nur bei genau 1 und nur von den eingetragenen Stellen. "
                      "Das eigene Gateway einer privaten Liste zählt nicht.")
        else:
            report.ok("proxy", "Proxy", "Weitergeleitete Adressen sind aus. Das passt, solange kein Proxy vor PeakCut steht.")


def check_signup(report, env, *, server):
    if not server:
        return
    if (env.get("PEAKCUT_ALLOW_SIGNUP") or "1").strip() != "0":
        report.warn("signup", "Registrierung",
                    "Auf dem kleinen Server legt niemand selbst ein Konto an. Setze PEAKCUT_ALLOW_SIGNUP=0. "
                    "Das Konto entsteht mit python -m studio.admin create.")
    else:
        report.ok("signup", "Registrierung", "Neue Konten entstehen nur über die Serverkonsole, nicht über die Webseite.")


def check_load(report, env, *, server):
    if not server:
        return
    if (env.get("PEAKCUT_LOW_RESOURCE") or "1").strip() != "1":
        report.warn("load", "Last",
                    "PEAKCUT_LOW_RESOURCE ist nicht 1. Auf dem kleinen Server ohne GPU bleibt eine Modellkopie und ein Encoder. Setze es auf 1.")
    else:
        report.ok("load", "Last", "Eine Modellkopie und ein Encoder-Thread, passend zum kleinen Server ohne GPU.")


def _bad_secret(value, minimum) -> bool:
    text = (value or "").strip()
    return len(text) < minimum or text.casefold() in _PLACEHOLDERS or any(char.isspace() for char in text)


def _provider(value) -> str:
    name = str(value or "").strip().lower()
    return _ALIASES.get(name, name)


def _key_from_env(env):
    direct = (env.get("PEAKCUT_AI_KEY") or "").strip()
    if direct:
        return direct, "env"
    file = (env.get("PEAKCUT_AI_KEY_FILE") or "").strip()
    if not file:
        return "", ""
    try:
        text = Path(file).read_text(encoding="utf-8", errors="ignore")[:8000]
    except OSError:
        return None, "file"
    match = re.search(r"\S{8,}", text)
    return (match.group(0) if match else ""), "file"


def check_ai(report, env, saved, *, server):
    if saved and saved.get("_bad"):
        report.warn("ai", "KI", "Die gespeicherte KI-Einstellung ist kein JSON. Es gilt die Umgebung. Prüf ai.json im Datenordner.")
        saved = None
    if saved and saved.get("provider"):
        provider = _provider(saved.get("provider"))
        models = [str(item).strip() for item in (saved.get("models") or []) if str(item).strip()]
        key = str(saved.get("key") or "").strip()
        base = str(saved.get("base_url") or env.get("PEAKCUT_AI_BASE_URL") or "").strip()
        origin = "im Dashboard gespeichert"
    else:
        provider = _provider(env.get("PEAKCUT_AI_PROVIDER") or "gemini")
        models = [item.strip() for item in (env.get("PEAKCUT_AI_MODELS") or "").split(",") if item.strip()]
        key, origin = _key_from_env(env)
        base = (env.get("PEAKCUT_AI_BASE_URL") or "").strip()
        if key is None:
            report.error("ai", "KI",
                         "PEAKCUT_AI_KEY_FILE lässt sich nicht lesen. Prüf den Pfad, oder setze PEAKCUT_AI_KEY direkt.")
            return
    if provider not in _PROVIDERS:
        report.error("ai", "KI",
                     "PEAKCUT_AI_PROVIDER ist keiner der Dienste, die PeakCut kennt "
                     "(gemini, openai, xai, groq, openrouter, anthropic, ollama, custom).")
        return
    if base and not re.match(r"https?://\S+\Z", base):
        report.error("ai", "KI", "PEAKCUT_AI_BASE_URL muss mit http:// oder https:// beginnen. Eine Datei oder ein Name reicht nicht.")
        return
    if provider == "custom" and not base:
        report.error("ai", "KI",
                     "Der eigene Dienst braucht PEAKCUT_AI_BASE_URL, zum Beispiel http://127.0.0.1:1234/v1.")
        return
    if provider in _NO_KEY:
        if not models:
            report.warn("ai", "KI", "Es ist kein Modellname gesetzt. Ohne PEAKCUT_AI_MODELS fragt PeakCut den Dienst nicht.")
        else:
            report.ok("ai", "KI", f"Die KI ist {provider} auf diesem Rechner, ohne Schlüssel. Ein Modellname ist gesetzt.")
        return
    if not key:
        if server:
            report.warn("ai", "KI",
                        "Kein KI-Schlüssel. Auf dem Server bleiben Bildfreigabe und Titel aus, die Lautstärke läuft weiter. "
                        "Trag den Schlüssel in PEAKCUT_AI_KEY ein oder unter Settings, AI. Die Prüfung schickt ihn nirgends hin.")
        else:
            report.ok("ai", "KI",
                      "Kein KI-Schlüssel. Auf diesem Computer ist das in Ordnung. Titel und die Bildfreigabe bleiben aus, "
                      "bis einer unter Settings, AI oder in PEAKCUT_AI_KEY steht.")
        return
    if _bad_secret(key, 8):
        report.error("ai", "KI",
                     "Der KI-Schlüssel ist zu kurz, enthält ein Leerzeichen oder ist noch ein Platzhalter. "
                     "Setze den echten Schlüssel. Ein Wert in PEAKCUT_AI_KEY gilt vor der Datei, die Einstellung im Dashboard gilt vor beiden.")
        return
    if not models:
        report.warn("ai", "KI",
                    "Der KI-Schlüssel hat die erwartete Form, aber es ist kein Modellname gesetzt. "
                    "Trag PEAKCUT_AI_MODELS ein oder wähl das Modell unter Settings, AI.")
        return
    where = {"im Dashboard gespeichert": "im Dashboard", "file": "in der Schlüsseldatei"}.get(origin, "in der Umgebung")
    report.ok("ai", "KI", f"Der KI-Schlüssel {where} hat die erwartete Form ({provider}). Er wird nicht angezeigt und nirgends hingeschickt.")


def check_buffer(report, env, *, server):
    key = (env.get("BUFFER_API_KEY") or "").strip()
    channel = (env.get("BUFFER_TIKTOK_CHANNEL_ID") or "").strip()
    if not key and not channel:
        if server:
            report.warn("buffer", "Buffer",
                        "Buffer ist nicht eingerichtet. Es entsteht kein TikTok-Entwurf. "
                        "Trag BUFFER_API_KEY und BUFFER_TIKTOK_CHANNEL_ID ein, oder lass beides leer, wenn das Absicht ist.")
        else:
            report.ok("buffer", "Buffer", "Buffer ist nicht eingerichtet. Entwürfe bleiben aus, bis Schlüssel und Kanal-ID gesetzt sind.")
        return
    if not key or not channel:
        missing = "BUFFER_API_KEY" if not key else "BUFFER_TIKTOK_CHANNEL_ID"
        report.error("buffer", "Buffer",
                     f"{missing} fehlt. Schlüssel und Kanal-ID gehören zusammen. Trag den fehlenden Wert ein, oder nimm beide raus.")
        return
    if _bad_secret(key, 16):
        report.error("buffer", "Buffer",
                     "BUFFER_API_KEY ist zu kurz, enthält ein Leerzeichen oder ist noch ein Platzhalter. Trag den echten Schlüssel ein.")
        return
    if not _CHANNEL.fullmatch(channel):
        report.error("buffer", "Buffer",
                     "BUFFER_TIKTOK_CHANNEL_ID sieht nicht nach einer Kanal-ID aus. Erwartet werden Buchstaben, Ziffern, - und _, keine Adresse.")
        return
    report.ok("buffer", "Buffer", "Buffer-Schlüssel und Kanal-ID haben die erwartete Form. Es wird niemand gefragt, ob der Kanal antwortet.")


def check_discord(report, env):
    bad = []
    used = 0
    for name in _DISCORD:
        value = (env.get(name) or "").strip()
        if not value:
            continue
        used += 1
        if not _DISCORD_RE.fullmatch(value):
            bad.append(name)
    if bad:
        report.error("discord", "Discord",
                     "Kein HTTPS-Webhook auf discord.com: " + ", ".join(bad) + ". "
                     "Leer lassen schaltet die Meldung aus. Die Adresse wird nicht angezeigt und nicht aufgerufen.")
    elif used == 1:
        report.ok("discord", "Discord", "Ein Discord-Webhook ist ein HTTPS-Link auf discord.com. Nichts wird gesendet.")
    elif used:
        report.ok("discord", "Discord", f"{used} Discord-Webhooks sind HTTPS-Links auf discord.com. Nichts wird gesendet.")
    else:
        report.ok("discord", "Discord", "Discord ist aus. Trag einen Webhook ein, wenn #clips, #live-streams oder #status bescheid bekommen sollen.")


def _example_host(host) -> bool:
    host = (host or "").lower().rstrip(".")
    if host in {"localhost", "example.com", "example.org", "peakcut.example.com", "clips.example.org"}:
        return True
    return host.endswith((".example", ".example.com", ".example.org", ".localhost", ".local", ".internal"))


def check_database(report, env, *, server, hetzner, container):
    url = (env.get("DATABASE_URL") or "").strip()
    if "${" in url:
        report.error("database", "Datenbank",
                     "DATABASE_URL enthält eine unersetzte Variable. PeakCut liest die Zeile nicht als Vorlage. "
                     "Setze die fertige Adresse, oder lass sie leer und lass Compose sie bauen.")
        return
    host_setup = hetzner and not container
    if host_setup and not url:
        password = env.get("POSTGRES_PASSWORD") or ""
        if not password.strip():
            report.error("database", "Datenbank",
                         "POSTGRES_PASSWORD fehlt. Compose startet die Datenbank damit nicht. "
                         "Setze ein langes Zufallspasswort in .env, zum Beispiel die Ausgabe von openssl rand -hex 32.")
        elif _bad_secret(password, 16):
            report.error("database", "Datenbank",
                         "POSTGRES_PASSWORD ist kürzer als 16 Zeichen, enthält ein Leerzeichen oder ist noch der Platzhalter aus .env.example. "
                         "Setze ein langes Zufallspasswort.")
        else:
            report.ok("database", "Datenbank",
                      "POSTGRES_PASSWORD ist gesetzt. Compose baut daraus die PostgreSQL-Adresse. Das Passwort wird nicht angezeigt.")
        return
    if not url:
        if server:
            report.error("database", "Datenbank",
                         "DATABASE_URL fehlt. Im Container setzt Compose postgresql+psycopg://… . "
                         "Ohne sie schreibt PeakCut in eine SQLite-Datei und nicht in PostgreSQL.")
        else:
            report.ok("database", "Datenbank", "Die Datenbank ist die Datei im Datenordner. Auf dem Server setzt Compose PostgreSQL.")
        return
    if not (url.startswith("postgresql://") or url.startswith("postgresql+psycopg://")):
        if server:
            report.error("database", "Datenbank",
                         "DATABASE_URL ist nicht PostgreSQL. Das Hetzner-Profil benutzt postgresql+psycopg:// Benutzer, Passwort und Host.")
        else:
            report.ok("database", "Datenbank", "DATABASE_URL ist gesetzt und wird so verwendet, wie sie da steht.")
        return
    try:
        parts = urlsplit(url)
        password = unquote(parts.password or "")
        host = parts.hostname or ""
    except ValueError:
        password, host = "", ""
    if not host or not password:
        report.error("database", "Datenbank",
                     "DATABASE_URL braucht Benutzer, Passwort und Host. Die Adresse wird nicht angezeigt.")
    elif _bad_secret(password, 16):
        report.error("database", "Datenbank",
                     "Das Passwort in DATABASE_URL ist kürzer als 16 Zeichen oder noch der Platzhalter. Setze ein langes Zufallspasswort.")
    else:
        report.ok("database", "Datenbank", "PostgreSQL ist eingetragen. Das Passwort ist lang genug und wird nicht angezeigt.")


def check_address(report, env, *, server, hetzner, container):
    domain = (env.get("PEAKCUT_DOMAIN") or "").strip()
    public = (env.get("PEAKCUT_PUBLIC_URL") or "").strip()
    if hetzner and not container:
        if not domain:
            report.error("address", "Adresse",
                         "PEAKCUT_DOMAIN fehlt. Setze deine Domain in .env. Compose baut daraus https://diese-domain.")
            return
        if not _DOMAIN.fullmatch(domain):
            report.error("address", "Adresse",
                         "PEAKCUT_DOMAIN sieht nicht nach einer Domain aus. Setze den Namen, auf den der DNS-Eintrag zeigt, ohne https://.")
            return
        if _example_host(domain):
            report.warn("address", "Adresse",
                        "PEAKCUT_DOMAIN ist noch der Platzhalter aus dem Handbuch. Setze die Domain, deren DNS auf den Server zeigt.")
            return
        report.ok("address", "Adresse", f"Die Domain ist {domain}. Compose setzt die öffentliche Adresse auf https://{domain}.")
        return
    if not server:
        return
    if not public.startswith("https://"):
        report.error("address", "Adresse",
                     "PEAKCUT_PUBLIC_URL ist kein https-Adresse. Buffer kann den Clip sonst nicht holen. "
                     "Compose setzt https:// und die Domain aus PEAKCUT_DOMAIN.")
        return
    try:
        host = urlsplit(public).hostname or ""
    except ValueError:
        host = ""
    if not host:
        report.error("address", "Adresse", "PEAKCUT_PUBLIC_URL hat keinen Host. Setze https://deine-domain.")
    elif _example_host(host):
        report.warn("address", "Adresse",
                    "Die öffentliche Adresse ist noch ein Beispiel aus dem Handbuch. Setze die echte Domain.")
    else:
        report.ok("address", "Adresse", f"Die öffentliche Adresse ist https://{host}.")


def _switch(env, name):
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return None
    return str(raw).strip()


def _cap(report, env, name, *, server, high, profile):
    """A length cap. 0 means no cap. A value that is not a number stops the server at import."""
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        if server:
            report.warn("vod", "Videos",
                        f"{name} ist nicht gesetzt. Der Start liest das als keine Grenze. Das Profil setzt {profile}.")
        return 0.0
    value = _num(raw)
    if value is None:
        report.error("vod", "Videos",
                     f"{name} ist keine Zahl. Der Start bricht damit ab. Das Profil setzt {profile}, 0 heißt keine Grenze.")
        return None
    if value < 0:
        report.error("vod", "Videos",
                     f"{name} ist negativ. Der Start liest das als keine Grenze. Setze 0 oder eine Stundenzahl. Das Profil setzt {profile}.")
        return None
    if server and value == 0:
        report.warn("vod", "Videos",
                    f"{name} ist 0, es gibt keine Grenze. Das Profil setzt {profile}. Ein langes Video kann die Platte füllen.")
    elif server and value > high:
        report.warn("vod", "Videos",
                    f"{name} ist {_hours(value)} Stunden. Das Profil setzt {profile}. Auf der kleinen Platte ist das lang.")
    return value


def check_vod(report, env, *, server):
    """Bounds for new uploads and past broadcasts. Nothing is downloaded and no key is sent."""
    mark = len(report.items)
    video = _cap(report, env, "PEAKCUT_MAX_VIDEO_HOURS", server=server, high=6, profile="2")
    live = _cap(report, env, "PEAKCUT_MAX_LIVE_HOURS", server=server, high=12, profile="6")
    raw_look = _switch(env, "PEAKCUT_VOD_LOOKBACK")
    look = 15
    if raw_look is not None:
        try:
            look = int(raw_look)
        except ValueError:
            look = None
            report.warn("vod", "Videos",
                        "PEAKCUT_VOD_LOOKBACK ist keine ganze Zahl. Es gilt dann 15. Setze eine Zahl von 1 bis 20.")
        else:
            if look < 1 or look > 20:
                report.warn("vod", "Videos",
                            "PEAKCUT_VOD_LOOKBACK liegt außerhalb von 1 bis 20. Der Start setzt es auf diese Grenze. "
                            "15 ist der übliche Rückblick.")
                look = min(20, max(1, look))
    queue_max = 30
    raw_queue = _switch(env, "PEAKCUT_VOD_QUEUE_MAX")
    if raw_queue is not None:
        try:
            queue_max = int(raw_queue)
        except ValueError:
            queue_max = None
            report.warn("vod", "Videos",
                        "PEAKCUT_VOD_QUEUE_MAX ist keine ganze Zahl. Es gilt dann 30. Setze eine Zahl von 1 bis 60.")
        else:
            if queue_max < 1 or queue_max > 60:
                report.warn("vod", "Videos",
                            "PEAKCUT_VOD_QUEUE_MAX liegt außerhalb von 1 bis 60. Der Start setzt es auf diese Grenze. "
                            "30 merkt sich die wartenden Videos.")
                queue_max = min(60, max(1, queue_max))
    age = 72.0
    raw_age = _switch(env, "PEAKCUT_VOD_MAX_AGE_HOURS")
    if raw_age is not None:
        age_value = _num(raw_age)
        if age_value is None:
            report.warn("vod", "Videos",
                        "PEAKCUT_VOD_MAX_AGE_HOURS ist keine Zahl. Es gilt dann 72. Setze 0 für keine Altersgrenze, "
                        "oder eine Stundenzahl bis 336.")
        elif age_value < 0:
            report.warn("vod", "Videos",
                        "PEAKCUT_VOD_MAX_AGE_HOURS ist negativ. Der Start liest das als keine Altersgrenze. "
                        "Setze 0 oder eine Stundenzahl bis 336.")
            age = 0.0
        elif age_value > 336:
            report.warn("vod", "Videos",
                        "PEAKCUT_VOD_MAX_AGE_HOURS liegt über 336 Stunden. Der Start setzt es auf 14 Tage. "
                        "72 ist die übliche Grenze.")
            age = 336.0
        else:
            age = age_value
    for name, label in (("PEAKCUT_VOD_WATCH", "neue Videos und VODs"),
                        ("PEAKCUT_YOUTUBE_VOD", "YouTube"),
                        ("PEAKCUT_TWITCH_VOD", "Twitch"),
                        ("PEAKCUT_KICK_VOD", "Kick"),
                        ("PEAKCUT_VOD_CHAT", "den Chat vergangener Sendungen")):
        flag = _switch(env, name)
        if flag is not None and flag not in {"0", "1"}:
            report.warn("vod", "Videos",
                        f"{name} ist weder 0 noch 1. Nur genau 0 schaltet {label} aus. Jeder andere Wert lässt den Gang an.")
    client = (env.get("PEAKCUT_TWITCH_CLIENT_ID") or "").strip()
    secret = (env.get("PEAKCUT_TWITCH_CLIENT_SECRET") or "").strip()
    if bool(client) != bool(secret):
        report.warn("vod", "Videos",
                    "Helix braucht PEAKCUT_TWITCH_CLIENT_ID und PEAKCUT_TWITCH_CLIENT_SECRET zusammen. "
                    "Eines davon fehlt, also bleibt die öffentliche Abfrage. Die Werte werden nicht angezeigt und nirgends hingeschickt.")
    elif client and (_bad_secret(client, 8) or _bad_secret(secret, 8)):
        report.warn("vod", "Videos",
                    "Das Twitch-Anwendungspaar ist zu kurz, enthält ein Leerzeichen oder ist noch ein Platzhalter. "
                    "Trag das echte Paar ein oder nimm beide Zeilen raus. Nichts wird gefragt.")
    youtube = (env.get("PEAKCUT_YOUTUBE_API_KEY") or "").strip()
    if youtube and _bad_secret(youtube, 16):
        report.warn("vod", "Videos",
                    "PEAKCUT_YOUTUBE_API_KEY ist zu kurz oder noch ein Platzhalter. Ohne brauchbaren Schlüssel liest PeakCut die öffentliche Kanalseite. "
                    "Der Schlüssel wird nicht angezeigt und nicht geprüft.")
    if not _quiet(report, mark):
        return
    watch = _switch(env, "PEAKCUT_VOD_WATCH")
    if watch == "0":
        state = "Neue Videos und VODs sind aus."
    else:
        state = "Neue Videos und VODs sind an."
    if video and live:
        caps = f" Videos höchstens {_hours(video)} Stunden, Live höchstens {_hours(live)}."
    elif not server:
        caps = " Keine Stundengrenze. Das Profil setzt 2 für Videos und 6 für Live."
    else:
        caps = ""
    if age:
        age_text = f", höchstens {age:g} Stunden alt"
    else:
        age_text = ", ohne Altersgrenze"
    report.ok("vod", "Videos",
              f"{state} Rückblick {look}, Warteschlange {queue_max}{age_text}.{caps} Es wird nichts heruntergeladen.")


def check_reactions(report, env):
    """The local chat-reaction switch. Only 0 turns it off. The message text is never sent anywhere."""
    flag = _switch(env, "PEAKCUT_CHAT_REACTIONS")
    if flag is not None and flag not in {"0", "1"}:
        report.warn("reactions", "Chat",
                    "PEAKCUT_CHAT_REACTIONS ist weder 0 noch 1. Nur genau 0 schaltet die Reaktionserkennung aus. "
                    "Jeder andere Wert lässt sie an. Der Nachrichtentext wird dabei nicht gespeichert.")
        return
    if flag == "0":
        report.ok("reactions", "Chat",
                  "Chat-Reaktionen sind aus. Gezählt wird weiter, wie viele Personen schreiben, nicht was sie schreiben.")
        return
    report.ok("reactions", "Chat",
              "Chat-Reaktionen sind an. Ein Ausschlag gegen die eigene Grundlinie kann einen Moment öffnen. "
              "Der Text und die Namen werden nicht gespeichert. 0 schaltet es aus.")


def check_env_file(report, root, *, hetzner, container):
    path = Path(root) / ".env"
    if not path.exists():
        if hetzner and not container:
            report.error("env_file", "Umgebung",
                         "Es gibt keine .env. Kopiere .env.example nach .env, setze chmod 600, und trag Domain und Datenbankpasswort ein.")
        return
    if not path.is_file():
        report.error("env_file", "Umgebung", ".env ist kein Datei. Kopiere .env.example nach .env.")
        return
    if path.stat().st_mode & 0o077:
        report.warn("env_file", "Umgebung",
                    "Die .env ist für andere Benutzer lesbar. Setze chmod 600 .env, damit Schlüssel nicht mitgelesen werden.")
    else:
        report.ok("env_file", "Umgebung", "Die .env ist nur für diesen Benutzer lesbar.")


def collect(env, *, root, hetzner=False, container=False, probe=False, disk=None, ffmpeg_info=None,
            writable=None, read_ai=None):
    """Every finding for this environment. env is not modified. disk, ffmpeg and writable can stand in for the machine."""
    root = Path(root)
    env, prep = _prepare(dict(env), root, hetzner=hetzner, container=container)
    report = Report()
    report.items.extend(prep)
    server = _server(env, hetzner=hetzner, container=container)
    check_python(report)
    check_ffmpeg(report, env, probe_ffmpeg(env) if ffmpeg_info is None else ffmpeg_info)
    path, move = data_dir(env, root)
    state = (writable or (lambda item: real_writable(item, probe=probe)))(path)
    check_data(report, path, state, move)
    usage = (disk or real_disk)(path)
    assume = PROFILE_DISK_GB if hetzner and not container else None
    check_disk(report, env, path, usage, server=server, assume_gb=assume)
    check_retention(report, env, server=server)
    check_vod(report, env, server=server)
    check_reactions(report, env)
    check_accounts(report, env, server=server)
    check_drafts(report, env, server=server)
    check_proxy(report, env, server=server)
    check_signup(report, env, server=server)
    check_load(report, env, server=server)
    check_ai(report, env, _saved_ai(path, read_ai), server=server)
    check_buffer(report, env, server=server)
    check_discord(report, env)
    check_database(report, env, server=server, hetzner=hetzner, container=container)
    check_address(report, env, server=server, hetzner=hetzner, container=container)
    check_env_file(report, root, hetzner=hetzner, container=container)
    return report.items


def summary(findings) -> str:
    ok = sum(item.level == "ok" for item in findings)
    warn = sum(item.level == "warn" for item in findings)
    error = sum(item.level == "error" for item in findings)

    def phrase(count, one, many):
        return f"{count} {one if count == 1 else many}"

    return f"{phrase(ok, 'Punkt in Ordnung', 'Punkte in Ordnung')}, {phrase(warn, 'Warnung', 'Warnungen')}, {phrase(error, 'Fehler', 'Fehler')}."


def header(*, hetzner, container) -> str:
    if container:
        return "PeakCut-Prüfung im Container"
    if hetzner:
        return "PeakCut-Prüfung für das Hetzner-Profil, auf diesem Computer"
    return "PeakCut-Prüfung"


def render(findings, *, hetzner=False, container=False) -> str:
    lines = [header(hetzner=hetzner, container=container), ""]
    for item in findings:
        lines.append(f"{_LABEL[item.level]:<8} {item.title}")
        if item.detail:
            lines.append(f"{'':9}{item.detail}")
    lines.append("")
    lines.append(summary(findings))
    return "\n".join(lines) + "\n"


def _digest(env) -> str:
    names = sorted(key for key in env if key.startswith(("PEAKCUT_", "BUFFER_", "DISCORD_", "POSTGRES_")) or key == "DATABASE_URL")
    text = "\n".join(f"{key}={env.get(key, '')}" for key in names)
    try:
        stamp = str((data_dir(env, ROOT)[0] / "ai.json").stat().st_mtime_ns)
    except OSError:
        stamp = ""
    return hashlib.sha256((text + "\n" + stamp).encode("utf-8", "replace")).hexdigest()


def for_status():
    """Errors and warnings for the open dashboard. Cached for a minute. Never raises, never includes a key."""
    try:
        now = time.time()
        digest = _digest(os.environ)
        if _CACHE["digest"] == digest and now - _CACHE["at"] < 60:
            return _CACHE["rows"]
        rows = [item.public() for item in collect(os.environ, root=ROOT, container=in_container(), probe=False)
                if item.level != "ok"]
        _CACHE.update(at=now, digest=digest, rows=rows)
        return rows
    except Exception:
        return []


def main(argv=None, *, env=None, root=None, disk=None, ffmpeg_info=None, writable=None, container=None, stdout=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    out = sys.stdout if stdout is None else stdout
    if "-h" in args or "--help" in args:
        out.write(HELP)
        return 0
    unknown = [arg for arg in args if arg != "--hetzner"]
    if unknown:
        out.write("Unbekannt: " + " ".join(unknown) + "\n\n" + HELP)
        return 2
    hetzner = "--hetzner" in args
    root = ROOT if root is None else Path(root)
    container = in_container() if container is None else bool(container)
    seen = read_env(root, None if env is None else dict(env))
    findings = collect(seen, root=root, hetzner=hetzner, container=container, probe=True,
                       disk=disk, ffmpeg_info=ffmpeg_info, writable=writable)
    out.write(render(findings, hetzner=hetzner, container=container))
    return 1 if failed(findings) else 0


if __name__ == "__main__":
    sys.exit(main())
