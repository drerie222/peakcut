"""Live sessions: record a stream into a rolling buffer, transcribe as it goes, let the AI pick clips."""
import collections
import ipaddress
import json
import logging
import math
import re
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np

from . import alerts, auth, brain, chatfeed, config, creators, ctx, entertainment, facecam, games, jobs, load, media, reactions, render, speaker, transcribe, usage

log = logging.getLogger("peakcut.chat")

# ":username!user@host PRIVMSG #channel :the message"
_NICK = re.compile(r"(?m)^:([A-Za-z0-9_]{2,25})!")


def _irc_body(text):
    """The words of one Twitch line, only long enough to classify. The caller drops them."""
    if not isinstance(text, str):
        return ""
    at = text.find(" PRIVMSG #")
    if at < 0:
        return ""
    colon = text.find(" :", at)
    if colon < 0:
        return ""
    return text[colon + 2:colon + 122]

SESSIONS: dict = {}
_start_lock = threading.Lock()
SEG_SEC = 6           # length of each buffer piece
PAD = 8               # seconds kept either side of a clip so it can be re-trimmed later
CHECK_EVERY = 180     # look at the stream every 3 minutes...
QUIET_MAX = 600       # ...but only ask the AI when something happened, or at most every 10 minutes when calm
WINDOW = 240          # seconds of transcript shown to the AI per check
CHAT_KEEP = 600       # seconds of chat names kept: only the last few minutes are ever read
SR = 16000


class NotLive(Exception):
    pass


def _trim_names(users: dict, second: int, kept: int) -> int:
    """Drop the chat names older than CHAT_KEEP, and say when this was last done.

    Only the last few minutes are ever read, and a stream that runs for eight hours would otherwise hold
    a name for every second of it. Called under the session's lock, from the chat reader thread."""
    if second - kept < 60:
        return kept              # walking the whole dict on every message would cost more than it saves
    for t in [t for t in users if t < second - CHAT_KEEP]:
        del users[t]
    return second



class CaptureUnavailable(NotLive):
    def __init__(self, code="resolve_error"):
        self.code = code
        super().__init__("The platform could not provide a playable live stream.")


_HTTP_FAILURE = re.compile(r"\b(?:HTTP(?: error|/\d(?:\.\d)?)?|server returned)\s+([45]\d\d)\b", re.I)
_OFFLINE = re.compile(r"\b(?:is (?:not (?:currently )?live|currently offline|offline)|no live stream)\b", re.I)
_RECONNECT_LIMIT = 5
_STABLE_SECONDS = 20


def _failure_code(message, default):
    match = _HTTP_FAILURE.search(message)
    if match:
        return f"http_{match[1]}"
    if re.search(r"timed?\s*out|timeout|deadline exceeded", message, re.I):
        return "timeout"
    if re.search(r"connection (?:reset|refused|aborted)|network is unreachable|name resolution|"
                 r"nodename nor servname|remote end closed|broken pipe", message, re.I):
        return "network_error"
    return default


def _resolve_failure(exc):
    # Inspect the underlying extractor errors, then discard the message and any signed URLs it contained.
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        code = getattr(exc, "status", None) or getattr(exc, "status_code", None)
        if isinstance(code, int) and 400 <= code <= 599:
            return f"http_{code}"
        message = str(exc)
        failure = _failure_code(message, "resolve_error")
        if failure != "resolve_error":
            return failure
        if _OFFLINE.search(message):
            return "offline"
        exc = getattr(exc, "cause", None) or exc.__cause__ or exc.__context__
    return "resolve_error"


def media_safe(e) -> str:
    from . import safe
    return safe.friendly(e, 300)


def normalize(url: str) -> str:
    url = url.strip()
    if not re.match(r"^https?://", url):
        url = "https://" + url
    m = re.match(r"^(https?://(?:www\.)?youtube\.com/(?:@[^/?#]+|channel/[^/?#]+|c/[^/?#]+))/?(?:[?#].*)?$", url)
    return m.group(1) + "/live" if m else url


class _Quiet:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def playable_url(url) -> bool:
    """True when ffmpeg may open this stream address.

    The address comes from the platform, so it is not trusted. A file, a private network, or a
    line break must not become an ffmpeg input."""
    if not isinstance(url, str) or not url or any(ord(ch) < 33 or ord(ch) > 126 for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or host in ("localhost",) or host.endswith((".localhost", ".local", ".internal")):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        return False
    return True


def resolve(url: str, height=None) -> dict:
    """Ask yt-dlp for the stream's playable address. Raises NotLive if the channel is offline."""
    import yt_dlp
    height = height or config.LIVE_HEIGHT
    constraint = f"[height<={height}][fps<=?{config.LIVE_FPS}]"
    fallback = f"[height<=?{height}][fps<=?{config.LIVE_FPS}]"
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "logger": _Quiet(), "socket_timeout": 15,
            "retries": 0, "extractor_retries": 0,
            "format": f"bv*{constraint}+ba/b{constraint}/bv*{fallback}+ba/b{fallback}",
            "format_sort": ["height", "fps", "tbr", "abr"], "format_sort_force": True}
    if media.is_youtube(url) and media.youtube_paused():
        raise CaptureUnavailable("youtube_access_refused")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        if media.note_refusal(url, e):
            raise CaptureUnavailable("youtube_access_refused") from None
        code = _resolve_failure(e)
        if code == "offline":
            raise NotLive("This channel is not live right now.") from None
        raise CaptureUnavailable(code) from None
    if not info or not info.get("is_live"):
        raise NotLive("This channel is not live right now.")
    fmts = info.get("requested_formats") or [info]
    urls = [fmt.get("url") for fmt in fmts]
    if not urls or not all(playable_url(item) for item in urls):
        raise CaptureUnavailable("missing_stream_address")
    title = info.get("title") or ""
    if "(live)" in title and info.get("description"):  # Twitch puts the real stream title here
        title = str(info["description"]).splitlines()[0][:120]
    return {"urls": urls, "title": title,
            "uploader": info.get("uploader") or info.get("channel") or ""}


def active():
    return [s for s in list(SESSIONS.values()) if not s.finished and not s.user_stopped]


def recording_count():
    """A capture still occupies its slot while FFmpeg or its connection is winding down."""
    return sum(getattr(s, "ingesting", False) or (not s.finished and not s.user_stopped)
               for s in list(SESSIONS.values()))


def active_mine():
    u = ctx.uid()
    return [s for s in active() if s.job["user"] == u]


def active_for(cid):
    return next((s for s in active_mine() if s.job["creator"] == cid), None)


def mine(jid):
    """The signed-in user's recording with this id, or None."""
    s = SESSIONS.get(jid)
    return s if s and s.job["user"] == ctx.uid() else None


class Session:
    def __init__(self, job, settings):
        self.job, self.settings = job, settings
        self.dir = Path(job["dir"])
        self.buf = self.dir / "buffer"
        self.buf.mkdir(exist_ok=True)
        (self.dir / "clips").mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.stop_flag = threading.Event()
        self.ended = False            # recording has stopped (stream over, stopped, or failed)
        self.finished = False         # everything is wrapped up
        self.ingesting = False
        self.end_note = "Stream ended"
        self.user_stopped = False     # Stop pressed: wrap up at once, no last AI check
        self.proc = None
        self.pending = bytearray()    # audio received but not yet transcribed
        self.clock_fix = 0.0          # how far the video-piece clock is behind the audio clock, last measured
        self.pending_base = 0         # sample index where `pending` starts
        self.samples = 0              # total audio samples received
        self.db = []                  # loudness per second
        self.words = []
        self.t_done = 0.0             # transcript is complete up to this second
        self.segments = []            # (path, start, end) on the session clock
        self.seg_clock = 0.0
        self.csv_seen = {}
        self.part = 0
        self.chat = collections.Counter()   # second -> messages
        self.chat_users = {}                 # second -> the people who talked, when it can be told
        self.react = {}                      # second -> reaction label -> the people who sent one
        self.waves = {}                      # second -> hash of a short repeated line -> the people who sent it
        self.chat_kept = 0                   # the second this was last pruned at
        self.chat_total = 0
        self.last_jump = ""                  # the latest jump reason, labels only, shown on the live card
        self.chat_on = False
        self.chat_fault = ""      # short code when YouTube or Kick chat could not be read; empty when it is fine
        self._chat_fails = 0
        self.last_check = 0.0
        self.words_at_check = 0
        self.checks = 0
        self.rejected = 0
        self.verdicts = []
        self.last_trigger = -999.0
        self.started_at = time.time()
        self.skipped = 0
        self.last_ai = 0.0
        self.tokens = 0
        self.manual = []
        self.n = 0
        self.spike = None             # a jump in loudness or chat waiting for its transcript
        self.said = None              # someone said "clip": that moment, waiting for its transcript
        self.last_said = -999.0
        self.last_spike = -999.0      # when the last jump was sent to the AI (stream seconds)
        self.base = {}                # running averages the jumps are measured against, shown on the card
        self.spikes = 0
        self.last_quiet_scan = 0.0    # stream time of the last local look at a quiet stretch
        self.last_quiet_sent = 0.0    # stream time of the last quiet stretch sent for a vision review
        self.quiet_hold = None        # (start, end) of the latest moving quiet stretch not yet sent
        self.quiet_busy = False
        self.quiet_resume_wall = 0.0  # do not look again until this wall-clock time when the hourly cap is used up
        self.quiet_budget_noted = False
        self.game = ""                # which game this stream is, when it can be told
        self.facecam_box = None       # where the webcam is, found once the first clip is made
        self.facecam_part = None     # a reconnect can change the overlay or the source resolution
        self.ai_busy = 0.0            # when the AI check now running was started, 0 when none is

    def _ask_ai(self, window=None, why=None):
        """Ask the AI on its own thread, so a slow answer never stops the recording.

        While the AI thinks, the speech keeps being written and a "clip that" still works. One check
        runs at a time; if the running one is stuck far past its own timeout, a new one is let through.
        """
        now = time.time()
        if self.job.get("watch_broadcast") and not config.ai_ready():
            self.last_check = self.t_done
            return
        if self.ai_busy and now - self.ai_busy < config.LIVE_AI_TIMEOUT + 60:
            return

        def work():
            try:
                self._ai_check(window, why)
            except Exception as e:  # noqa: BLE001
                self.job["ai"]["last_error"] = media_safe(e)
            finally:
                self.ai_busy = 0.0
        self.ai_busy = now
        threading.Thread(target=ctx.bind(work), daemon=True, name="ai_check").start()

    def _find_facecam(self, src):
        """Where the webcam is in the stream, once. Only a sure answer is used.

        One frame goes to the AI as well, and whatever it says is measured again on the
        picture. A stream where the webcam is a square picture along the right edge, or
        one where there is no webcam at all and the game has panels of its own, is told
        apart from a real camera by what moves: a person sits still, the game does not."""
        try:
            box = facecam.detect(src, ask=brain.look_for_facecam)
        except Exception:  # noqa: BLE001 - a missing facecam is not a failure
            return None
        if not box or box.get("conf") != "high":
            return None
        self.job["facecam"] = [box["x"], box["y"], box["w"], box["h"]]
        return self.job["facecam"]

    # ---------------------------------------------------------------- the game this stream is
    def _game(self):
        """The game, from what the creator set or from what the stream's title says.

        The stream title is the best place to look: on launch night it says the game."""
        if self.game:
            return self.game
        found = games.detect(self.settings.get("game"), self.job.get("title"), self.job.get("uploader"),
                             self.job.get("source", {}).get("name"))
        self.game = found[0] or ""
        if self.game:
            try:
                self.job["game"] = self.game
            except Exception:  # noqa: BLE001
                pass
        return self.game

    def _gaming_session(self):
        """Quiet-scene reviews are for gameplay. A talk stream keeps the word-and-reaction judges."""
        return bool(self._game() or self.settings.get("watchlist") or self.job.get("watch_broadcast"))

    def _recorded_end(self):
        with self.lock:
            if not self.segments:
                return 0.0
            return min(self.samples / SR, self.segments[-1][2])

    def _quiet_length(self):
        return min(120.0, max(75.0, float(self.settings.get("max_len") or 60) + 15))

    def _quiet_pending(self):
        return any(c.get("quiet") and c.get("state") in ("waiting", "accepted") for c in self.job.get("candidates") or [])

    def _spike_covers(self, start, end):
        """A jump in this stretch is already handled by the loudness and chat path."""
        if self.spike and start <= self.spike["t"] <= end:
            return True
        return start <= self.last_spike <= end

    def _schedule_quiet(self, *, draining=False):
        """Look at a quiet gaming stretch without stopping the recording."""
        if self.quiet_busy or self.user_stopped:
            return
        if config.QUIET_REVIEWS_PER_HOUR <= 0 or not self._gaming_session() or not config.ai_ready():
            return
        if time.time() < self.quiet_resume_wall:
            return
        end = self._recorded_end()
        if end < self._quiet_length() - 1:
            return
        gap = 20 if draining else min(90, config.QUIET_REVIEW_INTERVAL)
        interval_due = self.quiet_hold and (not self.last_quiet_sent or end - self.last_quiet_sent >= config.QUIET_REVIEW_INTERVAL)
        scan_due = not self.last_quiet_scan or end - self.last_quiet_scan >= gap
        if not scan_due and not interval_due:
            return

        def work():
            try:
                self._consider_quiet(draining=draining)
            except Exception as e:  # noqa: BLE001
                self.job["ai"]["last_error"] = media_safe(e)
            finally:
                self.quiet_busy = False

        self.quiet_busy = True
        threading.Thread(target=ctx.bind(work), daemon=True, name="quiet_review").start()

    def _consider_quiet(self, *, draining=False):
        """Keep the latest moving quiet stretch and send it on the configured interval.

        A still picture is skipped here, on this machine, and never calls the AI. When the hourly
        cap is used up the stretch is dropped immediately. Nothing waits around for the next hour."""
        from . import candidates
        if config.QUIET_REVIEWS_PER_HOUR <= 0 or self.user_stopped or not self._gaming_session():
            return
        if not config.ai_ready():
            return
        if time.time() < self.quiet_resume_wall:
            return
        if not candidates.quiet_room(self.job):
            self._note_quiet_budget()
            return
        self.quiet_budget_noted = False
        if self._quiet_pending():
            return
        end = self._recorded_end()
        length = self._quiet_length()
        start = end - length
        with self.lock:
            segments = list(self.segments)
        if not segments or start < segments[0][1] - 0.5 or end - start < 45:
            return
        gap = 20 if draining else min(90, config.QUIET_REVIEW_INTERVAL)
        scan_due = not self.last_quiet_scan or end - self.last_quiet_scan >= gap
        if scan_due and not self._spike_covers(start, end):
            self.last_quiet_scan = end
            if load.busy():
                return
            jpeg, _, activity = facecam.frame_sheet(segments, candidates.sample_times(start, end))
            stats = self.job.setdefault("pipeline", {})
            speech_possible = (config.ENTERTAINMENT_SPEECH_SECONDS and transcribe.model_ready()
                               and sum(level > -50 for level in self.db[int(start):int(end)]) >= 5)
            if jpeg and (activity >= candidates.QUIET_MOTION or speech_possible):
                self.quiet_hold = (start, end)
            elif not jpeg:
                stats["quiet_unreadable"] = stats.get("quiet_unreadable", 0) + 1
            else:
                stats["quiet_skipped_static"] = stats.get("quiet_skipped_static", 0) + 1
        elif scan_due:
            self.last_quiet_scan = end
        if not self.quiet_hold or self.user_stopped:
            return
        if self.last_quiet_sent and end - self.last_quiet_sent < config.QUIET_REVIEW_INTERVAL and not draining:
            return
        hold_start, hold_end = self.quiet_hold
        if self._spike_covers(hold_start, hold_end):
            self.quiet_hold = None
            return
        settings = dict(self.settings, layout=self._clip_layout())
        peak = round((hold_start + hold_end) / 2, 2)
        ok = candidates.enqueue(self.job, settings, segments, round(hold_start, 2), round(hold_end, 2),
                                peak, "Quiet review", quiet=True, context=self._review_signals(hold_start, hold_end))
        self.quiet_hold = None
        if ok:
            self.last_quiet_sent = end
            self._verdict({"t": round(end), "transcript": None, "reaction": None, "trigger": "Quiet review"},
                          "Quiet stretch queued for a visual review")

    def _quiet_status(self):
        if not config.QUIET_REVIEWS_PER_HOUR or not self._gaming_session():
            return None
        from . import candidates
        return {"used": len(candidates.quiet_recent(self.job)), "per_hour": config.QUIET_REVIEWS_PER_HOUR,
                "interval": config.QUIET_REVIEW_INTERVAL}

    def _note_quiet_budget(self):
        from . import candidates
        self.quiet_hold = None
        self.quiet_resume_wall = candidates.quiet_resume_at(self.job) or time.time() + 60
        if self.quiet_budget_noted:
            return
        self.quiet_budget_noted = True
        stats = self.job.setdefault("pipeline", {})
        stats["quiet_skipped_budget"] = stats.get("quiet_skipped_budget", 0) + 1
        self._verdict({"t": round(self._recorded_end()), "transcript": None, "reaction": None, "trigger": "Quiet review"},
                      "Skipped: the hourly quiet-review budget is used up")

    # ---------------------------------------------------------------- recording
    def start(self):
        self.ingesting = True
        SESSIONS[self.job["id"]] = self
        threading.Thread(target=ctx.bind(self._ingest), daemon=True).start()
        threading.Thread(target=ctx.bind(self._analyze), daemon=True).start()
        self._start_chat()

    def stop(self, note="Stopped by you"):
        """Instant for the user: the card and the creator show as stopped straight away. Clips already being made
        still finish in the background, but nothing new is transcribed or sent to the AI."""
        with self.lock:
            if self.user_stopped:
                return
            self.end_note = note
            self.user_stopped = True
            self.stop_flag.set()
            self.manual.clear()
            if self.job.get("watch_broadcast") and note == "Stopped by you":
                self.job["watch_stopped"] = True
            self.job.update(status="done", stage=note)
            proc = self.proc
            if proc and proc.poll() is None:
                proc.terminate()
                threading.Thread(target=self._force_stop, args=(proc,), daemon=True).start()
        jobs.save(self.job)

    def _disk_should_stop(self):
        """Stop cleanly when the disk stays full after one cleanup. Recording does not crash."""
        if not load.render_disk_full():
            self._disk_swept = False
            return False
        if not getattr(self, "_disk_swept", False):
            self._disk_swept = True
            from . import storage
            storage.sweep(reason="disk")
            load.refresh_disk()
        if load.render_disk_full():
            self.stop("Recording stopped because disk space is low")
            return True
        self._disk_swept = False
        return False

    @staticmethod
    def _force_stop(proc):
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def _ingest(self):
        """Record the stream. However this ends, even when ffmpeg cannot start at all, the session is marked as
        ended, so it stops showing as recording and gives its place to the next one."""
        try:
            self._ingest_loop()
        except Exception:  # noqa: BLE001
            self.job["error"] = "Recording stopped unexpectedly (capture_internal)."
            self._recording_fault("capture", "capture_internal")
        finally:
            self.ingesting = False
            self.ended = True

    def _recording_fault(self, phase, code):
        diagnostic = {"phase": phase, "code": code, "at": round(time.time())}
        history = self.job.setdefault("recording_faults", [])
        history.append(diagnostic)
        del history[:-8]
        try:
            jobs.save(self.job)
        except OSError:
            pass  # the session can still wind down when the disk has stopped accepting writes

    def _ingest_loop(self):
        consecutive = offline = 0
        attempt = 0
        url = self.job["source"]["url"]
        while not self.stop_flag.is_set():
            if attempt:
                count = self.job.get("recording_reconnect_attempts", 0) + 1
                self.job.update(recording_reconnect_attempts=count, stage="Reconnecting to the stream")
                jobs.save(self.job)
            attempt += 1
            cap = (config.LIVE_HEIGHT, min(720, config.LIVE_HEIGHT), min(480, config.LIVE_HEIGHT))[min(consecutive, 2)]
            try:
                info = resolve(url, cap)
            except CaptureUnavailable as exc:
                phase, code = "resolve", exc.code
                offline = 0
            except NotLive:
                phase, code = "resolve", "offline"
                offline += 1
            else:
                offline = 0
                got, code = self._capture(info)
                phase = "capture"
                if got >= SR * _STABLE_SECONDS:
                    consecutive = 0
            if self.stop_flag.is_set():
                break
            self._recording_fault(phase, code)
            if offline >= 2:
                if not self.samples:
                    self.job["error"] = "This channel is not live right now."
                break
            consecutive += 1
            if consecutive > _RECONNECT_LIMIT and not (offline == 1 and consecutive == _RECONNECT_LIMIT + 1):
                action = "reconnect" if self.samples else "start recording"
                self.job["error"] = f"The platform could not {action} ({phase}: {code})."
                self.end_note = "Stream connection could not be restored"
                break
            self.stop_flag.wait(min(30, 2 ** consecutive))
        self.ended = True

    def _capture(self, info):
        if not self.job.get("uploader"):
            self.job.update(title=info["title"], uploader=info["uploader"])
        with self.lock:
            if self.stop_flag.is_set():
                return 0, "stopped"
            self.part += 1
            self.seg_clock = max(self.seg_clock, self.samples / SR)
            self.job.setdefault("recording_offsets", {})[str(self.part)] = self.seg_clock
        jobs.save(self.job)
        p = f"p{self.part:02d}"
        cmd = ["ffmpeg", "-v", "error", "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "4"]
        for url in info["urls"]:
            cmd += [*load.ffmpeg_threads(), "-rw_timeout", "15000000", "-i", url]
        a_in = "1:a:0" if len(info["urls"]) > 1 else "0:a:0"
        track = speaker.declared_track(self.job.get("game_mic_track"))
        mic = ["-map", f"{a_in[:-1]}{track - 1}?"] if track else []
        cmd += ["-map", "0:v:0", "-map", a_in, *mic, "-c", "copy", "-f", "segment", "-segment_time", str(SEG_SEC),
                "-reset_timestamps", "1", "-segment_format", "mpegts", "-segment_list", f"{p}.csv",
                "-segment_list_type", "csv", f"{p}_%05d.ts",
                "-map", a_in, "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "pipe:1"]
        with self.lock:
            if self.stop_flag.is_set():
                return 0, "stopped"
            try:
                proc = self.proc = subprocess.Popen(cmd, cwd=self.buf, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                     stdin=subprocess.DEVNULL, creationflags=media.NO_WINDOW)
            except OSError:
                return 0, "ffmpeg_start_failed"
        guard_stop, stalled = threading.Event(), threading.Event()
        self.last_capture = time.monotonic()
        guard = threading.Thread(target=self._capture_guard, args=(proc, guard_stop, stalled), daemon=True)
        guard.start()
        diagnostic = []

        def read_errors():
            for line in iter(lambda: proc.stderr.readline(4096), b""):
                code = _failure_code(line.decode(errors="replace"), "")
                if code:
                    diagnostic[:] = [code]

        errors = threading.Thread(target=read_errors, daemon=True)
        errors.start()
        got = 0
        try:
            while data := proc.stdout.read(SR * 2):
                data = data[:len(data) // 2 * 2]
                if not data:
                    continue
                if not got:
                    if self.samples:
                        self.job["recording_reconnects"] = self.job.get("recording_reconnects", 0) + 1
                    self.job["stage"] = "Recording"
                    jobs.save(self.job)
                got += len(data) // 2
                self.last_capture = time.monotonic()
                x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
                level = float(20 * np.log10(np.sqrt((x ** 2).mean() + 1e-10)))
                with self.lock:
                    self.pending += data
                    self.samples += len(data) // 2
                    self.db.append(level)
                    overloaded = len(self.pending) > SR * 2 * config.LIVE_AUDIO_BACKLOG
                if self._disk_should_stop():
                    break
                if overloaded:
                    self.job["error"] = "Recording paused because transcription fell behind."
                    self.stop(self.job["error"])
                    break
        finally:
            self._force_stop(proc)
            guard_stop.set()
            errors.join(timeout=2)
            proc.stdout.close()
            proc.stderr.close()
            # FFmpeg has closed its CSV before the next connection receives a timestamp.
            self._scan_segments()
        code = ("capture_stalled" if stalled.is_set() else diagnostic[0] if diagnostic else
                "ffmpeg_exit" if proc.returncode else "capture_eof")
        return got, code

    def _capture_guard(self, proc, stop, stalled):
        while not stop.wait(5):
            if proc.poll() is not None:
                return
            if time.monotonic() - self.last_capture >= config.LIVE_STALL_SECONDS:
                stalled.set()
                proc.terminate()
                self._force_stop(proc)
                return

    def _scan_segments(self, *, recover=False):
        """Pick up closed segments, then measure one actual file per connection."""
        probe_at = None
        with self.lock:
            for i in range(1, self.part + 1):
                f = self.buf / f"p{i:02d}.csv"
                if not f.exists():
                    continue
                rows = [r.split(",") for r in f.read_text(encoding="utf-8", errors="ignore").splitlines() if r.count(",") >= 2]
                seen = self.csv_seen.get(i, 0)
                if rows and not seen:
                    self.seg_clock = max(self.seg_clock, self.job.get("recording_offsets", {}).get(str(i), 0))
                for name, a, b in (r[:3] for r in rows[seen:]):
                    try:
                        dur = float(b) - float(a)
                    except ValueError:
                        continue
                    if not math.isfinite(dur) or dur <= 0 or not re.fullmatch(rf"p{i:02d}_\d+\.ts", name):
                        continue
                    source = self.buf / name
                    if source.is_file():
                        self.segments.append((source, self.seg_clock, self.seg_clock + dur))
                    self.seg_clock += dur
                    if not recover and i == self.part and self.job.get("recording_probe_part") != i and source.is_file():
                        self.job["recording_probe_part"] = i
                        probe_at = source
                self.csv_seen[i] = len(rows)
            if recover:
                return
            keep_from = self.seg_clock - self.settings["buffer_min"] * 60
            spans = [(c["start"] - PAD, c["end"] + PAD) for c in self.job["clips"]
                     if c.get("status") in ("queued", "rendering") and not c.get("src")]
            keep = []
            for part in self.segments:
                path, a, b = part
                if b >= keep_from or any(b > start and a < end for start, end in spans):
                    keep.append(part)
                else:
                    path.unlink(missing_ok=True)
            self.segments = keep
        if probe_at:
            try:
                self.job["recording_quality"] = media.recording_quality(probe_at)
            except (ValueError, RuntimeError, OSError):
                self.job["recording_quality"] = {"unavailable": True}

    # ---------------------------------------------------------------- chat
    def _note_chat(self, person, reaction=""):
        """Count one message, and the person when they can be told apart.

        A reaction mark is a short label or the hash of a short repeated line. The words and the
        display name are not kept. One person counts once per label, however many times they type it."""
        who = chatfeed.person_key(person)
        kind, wave = reactions.keep_mark(reaction) if config.CHAT_REACTIONS else ("", "")
        with self.lock:
            second = int(self.samples / SR)
            self.chat[second] += 1
            self.chat_total += 1
            if who:
                # how many different people, not how many messages: one account repeating itself is not a crowd
                self.chat_users.setdefault(second, set()).add(who)
            bucket = who or reactions.ANON
            if kind:
                people = self.react.setdefault(second, {}).setdefault(kind, set())
                if len(people) < reactions.MAX_PEOPLE:
                    people.add(bucket)
            if wave:
                slot = self.waves.setdefault(second, {})
                if wave in slot or len(slot) < reactions.MAX_KEYS:
                    people = slot.setdefault(wave, set())
                    if len(people) < reactions.MAX_PEOPLE:
                        people.add(bucket)
            if second - self.chat_kept >= 60:
                self.chat_kept = _trim_names(self.chat_users, second, self.chat_kept)
                _trim_names(self.react, second, 0)
                _trim_names(self.waves, second, 0)
                old = second - CHAT_KEEP
                for t in [t for t in self.chat if t < old]:
                    del self.chat[t]

    def _start_chat(self):
        """One reader for this recording. Twitch uses IRC. YouTube and Kick use the public page feed."""
        url = self.job["source"]["url"]
        twitch = re.match(r"^https?://(?:www\.)?twitch\.tv/([A-Za-z0-9_]+)", url)
        if twitch:
            threading.Thread(target=ctx.bind(self._chat), args=(twitch.group(1).lower(),), daemon=True).start()
            return
        if re.match(r"^https?://(?:[\w.-]+\.)?(?:youtube\.com|youtu\.be)(?:/|$)", url):
            if config.YOUTUBE_CHAT:
                threading.Thread(target=ctx.bind(self._platform_chat), args=("youtube",), daemon=True).start()
            return
        if chatfeed.kick_slug(url):
            if config.KICK_CHAT:
                threading.Thread(target=ctx.bind(self._platform_chat), args=("kick",), daemon=True).start()

    def _platform_chat(self, kind):
        try:
            if kind == "youtube":
                chatfeed.run_youtube(self.job["source"]["url"], self)
            else:
                chatfeed.run_kick(self.job["source"]["url"], self)
        except Exception:  # noqa: BLE001 - chat must never stop the recording
            self.chat_fail(kind + "_format")

    def chat_stopped(self):
        return self.stop_flag.is_set() or self.ended

    def chat_note(self, person, reaction=""):
        self._note_chat(person, reaction)

    def chat_wait(self, seconds):
        self.stop_flag.wait(seconds)

    def chat_ready(self):
        """The feed answered. A burst from here on is counted like a Twitch burst."""
        had = self.chat_fault
        was_on = self.chat_on
        self._chat_fails = 0
        self.chat_on = True
        self.chat_fault = ""
        if had:
            log.warning("Live chat is being read again")
            self._chat_log("Chat is being read again.")
        elif not was_on:
            self._chat_log("Chat is being read.")

    def chat_fail(self, code):
        """Remember a short fault code, then wait. The same code is not written to the log on every retry."""
        if not re.fullmatch(r"[a-z0-9_]{3,40}", code or ""):
            code = "format"
        self.chat_on = False
        self._chat_fails = min(self._chat_fails + 1, 8)
        if self.chat_fault != code:
            self.chat_fault = code
            log.warning("Live chat paused (%s)", code)
            self._chat_log(f"Chat paused ({code}). Loudness is still being watched.")
        if self.stop_flag.is_set() or self.ended:
            return
        self.stop_flag.wait(chatfeed.wait_seconds(self._chat_fails, code))

    def _chat_log(self, message):
        try:
            creators.log(self.job.get("creator"), message)
        except Exception:  # noqa: BLE001
            pass

    def _chat(self, channel):
        while not self.stop_flag.is_set() and not self.ended:
            try:
                raw = socket.create_connection(("irc.chat.twitch.tv", 6697), timeout=20)
                s = ssl.create_default_context().wrap_socket(raw, server_hostname="irc.chat.twitch.tv")
                s.sendall(f"NICK justinfan{int(time.time()) % 90000 + 10000}\r\nJOIN #{channel}\r\n".encode())
                s.settimeout(30)
                rest = b""
                self.chat_on = True
                while not self.stop_flag.is_set() and not self.ended:
                    try:
                        data = s.recv(8192)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    *lines, rest = (rest + data).split(b"\r\n")
                    for line in lines:
                        if line.startswith(b"PING"):
                            s.sendall(b"PONG :tmi.twitch.tv\r\n")
                        elif b" PRIVMSG #" in line:
                            self._irc_note(line)
                s.close()
            except Exception:  # noqa: BLE001
                pass
            self.chat_on = False
            self.stop_flag.wait(5)

    def _irc_note(self, line):
        """Count one Twitch chat line. The words are classified and then dropped."""
        try:
            text = line.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - a bad line is still one message, with no name
            self._note_chat("")
            return
        who = _NICK.findall(text)
        mark = reactions.classify(_irc_body(text)) if config.CHAT_REACTIONS else ("", "")
        self._note_chat(who[0].lower() if who else "", mark if mark[0] or mark[1] else "")

    def chat_people(self):
        """Second -> how many different people were talking, where that is known.

        A copy is taken under the lock: the chat reader thread adds to it as it goes."""
        with self.lock:
            return {t: set(names) for t, names in self.chat_users.items()}

    def _game_audio(self):
        """Mixed game audio. It is not the streamer's speech, so its words are never kept."""
        return bool(self._game() or self.settings.get("watchlist") or speaker.protected(self.job, self.settings))

    def _drop_pending_audio(self):
        """Throw away audio that must not become a transcript, and move the clock with it."""
        with self.lock:
            if not self.pending:
                return False
            self.pending_base += len(self.pending) // 2
            self.pending.clear()
            self.t_done = self.pending_base / SR
        return True

    def _consume_audio(self, samples):
        with self.lock:
            del self.pending[: samples * 2]
            self.pending_base += samples
            self.t_done = self.pending_base / SR

    # ---------------------------------------------------------------- analysis
    def _transcribe_step(self):
        if self._game_audio():
            if config.GAMING_TRIGGERS:
                return self._trigger_listen()
            return self._drop_pending_audio()
        with self.lock:
            n = len(self.pending) // 2
            hurry = self.ended or bool(self.manual)
            if n < (SR if hurry else SR * 7):   # about every 7 s, so "what was just said" really is live
                return False
            audio = np.frombuffer(bytes(self.pending[: min(n, SR * 24) * 2]), dtype=np.int16)
            base = self.pending_base
        cut = len(audio)
        if not hurry or n > SR * 24:
            # cut at the quietest moment between 4 and 6.5 s, so no word is split; the rest waits for the next pass
            _, cut = next(transcribe._chunks(audio, 4.0, 6.5))
        started = time.monotonic()
        try:
            words = transcribe.transcribe(audio[:cut])
        finally:
            jobs.add_timing(self.job, "transcribe", time.monotonic() - started)
        off = base / SR
        for w in words:
            w["s"], w["e"] = round(w["s"] + off, 2), round(w["e"] + off, 2)
        with self.lock:
            del self.pending[: cut * 2]
            self.pending_base += cut
            self.words += words
            self.t_done = self.pending_base / SR
        self._triggers(words)
        (self.dir / "words.json").write_text(json.dumps(self.words), encoding="utf-8")
        return True

    def _trigger_listen(self):
        """Hear a trigger phrase on a gaming stream, then forget every word.

        The speech model already loaded on this machine does the work. If that one copy is busy, this
        piece stays for the next pass and is not given to a second copy. Audio older than a short window
        is skipped, so a slow model cannot fill the backlog and stop the recording. Nothing is written
        down: not the transcript, not a subtitle, not a quote.
        """
        with self.lock:
            n = len(self.pending) // 2
            hurry = self.ended or bool(self.manual)
            if n > SR * 24:
                skip = n - SR * 12
                del self.pending[: skip * 2]
                self.pending_base += skip
                self.t_done = self.pending_base / SR
                n = len(self.pending) // 2
            if n < (SR if hurry else SR * 6):
                return False
            take = min(n, SR * 24)
            audio = np.frombuffer(bytes(self.pending[: take * 2]), dtype=np.int16)
            base = self.pending_base
        cut = len(audio)
        if cut <= 0:
            return False
        if not hurry or take > SR * 24:
            _, cut = next(transcribe._chunks(audio, 4.0, 6.5))
        started = time.monotonic()
        try:
            words = transcribe.transcribe_here(audio[:cut])
        except Exception as e:  # noqa: BLE001 - one bad piece must not stop the recording
            self.job.setdefault("ai", {})["last_error"] = str(e)[-200:]
            self._consume_audio(cut)
            jobs.add_timing(self.job, "transcribe", time.monotonic() - started)
            return True
        if words is None:
            if self.ended:
                self._consume_audio(cut)
            return False
        jobs.add_timing(self.job, "transcribe", time.monotonic() - started)
        off = base / SR
        for w in words:
            w["s"], w["e"] = round(w["s"] + off, 2), round(w["e"] + off, 2)
        self._consume_audio(cut)
        self._triggers(words, gaming=True)
        return True

    AUTO_BEFORE, AUTO_AFTER, AUTO_GAP = 30, 20, 60   # seconds of stream sent around a jump; least time between jumps
    WATCH_BEFORE, WATCH_AFTER = 50, 35
    JUMP = 0.6                                        # 60% louder or busier than the last three minutes, when no creator percentage is set

    def _jump_fraction(self) -> float:
        """How much louder or busier than the recent average counts as a jump. 0.6 means 60 percent.

        The creator setting auto_jump_pct is that number in percent (60, the usual one, is the same as
        JUMP). A missing or unusable value keeps the built-in 60 percent. Saved values are already kept
        between 20 and 300; the same bounds are applied here so a hand-edited file cannot go outside them."""
        raw = self.settings.get("auto_jump_pct")
        if raw is None or raw == "":
            return self.JUMP
        try:
            pct = float(raw) / 100.0
        except (TypeError, ValueError):
            return self.JUMP
        if pct != pct:                                # NaN
            return self.JUMP
        return min(3.0, max(0.20, pct))

    def _watch_spikes(self):
        """Always on. Keep a running average of loudness, chat and chat reactions over the last three minutes
        (leaving out the last few seconds), and mark a moment when the recent stretch jumps by the creator's
        percentage above it. A laugh, hype, shock, "clip it" or a repeated short line can do that without the
        room getting louder. Nothing is sent yet: the moment is kept, with the half minute before it."""
        with self.lock:
            n = len(self.db)
            if n < 60:
                self.base = {"warming": True}
                return
            db = np.array(self.db[max(0, n - 190):], dtype=np.float32)
            people = self.chat_people()
            if people:
                chat = [len(people.get(t, ())) for t in range(max(0, n - 190), n)]
            else:
                chat = [self.chat.get(t, 0) for t in range(max(0, n - 190), n)] if (self.chat_on or self.chat_total) else None
            react = {t: {k: set(v) for k, v in bucket.items()} for t, bucket in self.react.items()}
            waves = {t: {k: set(v) for k, v in bucket.items()} for t, bucket in self.waves.items()}
        amp = 10 ** (db / 20)                       # loudness as plain level, so a percentage means something
        base, cur = float(amp[:-10].mean()), float(amp[-5:].mean())
        loud_jump = cur / max(base, 1e-6) - 1
        pct = self._jump_fraction()
        why = []
        if loud_jump >= pct and cur >= 0.035:
            why.append(f"loudness +{round(loud_jump * 100)}%")
        chat_base = chat_now = None
        if chat is not None:
            chat_base = sum(chat[:-10]) / max(1, len(chat) - 10)
            chat_now = sum(chat[-8:]) / 8          # chat is bursty, so look at a slightly longer stretch
            if chat_now >= max(1.5, chat_base * (1 + pct)):
                why.append(f"chat +{round((chat_now / max(chat_base, 0.01) - 1) * 100)}%")
        why.extend(self._reaction_lines(n, pct, react, waves))
        self.base = {"loud_db": round(20 * np.log10(max(base, 1e-6)), 1), "loud_now": round(loud_jump * 100),
                     "chat": round(chat_base, 2) if chat_base is not None else None,
                     "chat_now": round(chat_now, 2) if chat_now is not None else None, "pct": round(pct * 100)}
        if why and not self.spike and n - self.last_spike >= self.AUTO_GAP:
            self.spike = {"t": float(n - 3), "why": ", ".join(why)}
            self.last_jump = self.spike["why"]
            self.last_spike = n
            self.spikes += 1

    def _reaction_lines(self, n, pct, react, waves):
        """Labels for a reaction burst that stands out from this channel's own last few minutes.

        The same pause that follows a loudness jump applies later, because this only adds to that
        jump's reason. Nothing here is the text of a message."""
        if not config.CHAT_REACTIONS:
            return []
        start = max(0, n - 190)
        now = n - reactions.WINDOW
        lines = []
        for kind in reactions.KINDS:
            current = reactions.window_count(react, now, n, kind)
            baseline = reactions.mean_windows(
                react, start, now, lambda buckets, a, b, kind=kind: reactions.window_count(buckets, a, b, kind))
            if reactions.above_baseline(current, baseline, pct, reactions.FLOOR[kind]):
                lines.append(reactions.reason(kind, current, baseline))
        current = reactions.wave_count(waves, now, n)
        baseline = reactions.mean_windows(waves, start, now, reactions.wave_count)
        if reactions.above_baseline(current, baseline, pct, reactions.FLOOR["wave"]):
            lines.append(reactions.reason("wave", current, baseline))
        return lines

    def _ai_check(self, window=None, why=None):
        """Judge 1 reads only the words. If it finds a moment, judge 2 reads only the loudness and chat activity
        for the same stretch, without seeing the words. A clip is made when both say yes (or as set in Setup)."""
        st = self.settings
        every = int(st.get("ai_every_min", 3)) or 3
        if window:                    # just the stretch around a jump, or around someone saying "clip"
            ws, now = max(0.0, window[0]), window[1]
        else:
            now = self.t_done
            ws = max(0.0, now - max(every, 3) * 60 - 90)  # each check overlaps the last by 90 s, so nothing falls between
        self.last_check = self.t_done
        gameplay = bool(self._game() or speaker.protected(self.job, st))
        win = [] if gameplay else [w for w in self.words if ws <= w["s"] <= now]
        recent = [c for c in self.job["clips"] if c.get("score", 0) > 0 and time.time() - c.get("made_at", 0) < 3600]
        last_clip = max((c.get("made_at", 0) for c in self.job["clips"]), default=self.started_at)
        must = not why and st["must_clip_min"] > 0 and time.time() - last_clip >= st["must_clip_min"] * 60
        verdict = {"t": round(now), "transcript": None, "reaction": None, "trigger": why}
        if len(recent) >= st["live_per_hour"] and not must:
            self.skipped += 1
            return self._verdict(verdict, f"Skipped: {st['live_per_hour']} clips this hour already")
        usage.set_context(self.job["creator"], self.job["title"] or "Live stream")
        title, up = self.job["title"], self.job["uploader"]
        watch = bool(self.job.get("watch_broadcast"))
        if len(win) < 8:
            before = self.WATCH_BEFORE if watch else self.AUTO_BEFORE
            if gameplay and self._visual_highlight(ws, now, why, verdict, peak=window[0] + before if window else None):
                return
            self.skipped += 1
            return self._verdict(verdict, "No verified gameplay highlight" if gameplay else "Skipped: nobody talking")
        try:
            cands, tok = brain.judge_transcript(win, ws, now, title, up, st["min_len"], st["max_len"], self.job["clips"],
                                                n=1 if every <= 2 else 2, must=must, game=self._game(),
                                                timeout=config.LIVE_AI_TIMEOUT, **({"english_only": True} if watch else {}))
        except Exception as e:  # noqa: BLE001
            self.job["ai"]["last_error"] = str(e)[-200:]
            return self._verdict(verdict, "AI error: " + str(e)[-80:])
        self.checks += 1
        self.tokens += tok
        keep = [c for c in cands if c["score"] >= (40 if must else st["min_score"])]
        verdict["transcript"] = max((c["score"] for c in cands), default=0)
        if not keep:
            if watch and self._visual_highlight(ws, now, why, verdict):
                return
            return self._verdict(verdict, "Words judge: nothing clip-worthy")
        z = brain.loud_zscore(np.array(self.db, dtype=np.float32))
        lo, hi = int(ws), int(now) + 1
        people = self.chat_people()
        if people:
            chat = [len(people.get(t, ())) for t in range(lo, hi)]
            unit = "people"
        else:
            chat = [self.chat.get(t, 0) for t in range(lo, hi)] if (self.chat_on or self.chat_total) else None
            unit = "messages"
        try:
            sig, tok2 = brain.judge_signals(z[lo:hi], chat, lo, now, unit=unit, timeout=config.LIVE_AI_TIMEOUT)
            self.checks += 1
            self.tokens += tok2
        except Exception as e:  # noqa: BLE001
            sig = []
            self.job["ai"]["last_error"] = str(e)[-200:]
        added = 0
        for c in keep:
            match = [m for m in sig if m["end"] >= c["start"] - 10 and m["start"] <= c["end"] + 10 and m["score"] >= 50]
            rs = max((m["score"] for m in match), default=0)
            verdict["reaction"] = rs
            both = bool(match)
            ok = both or (st["decide_mode"] == "either" and c["score"] >= 90) or (must and added == 0)
            if not ok:
                self.rejected += 1
                self._verdict(verdict, "Reaction judge said no, not clipped")
                continue
            existing = self.job["clips"]
            if (any(abs(c["start"] - k["start"]) < st["min_gap_min"] * 60 for k in existing)
                    or (watch and brain._overlaps(c["start"], c["end"], existing))):
                self._verdict(verdict, "Too close to the last clip")
                continue
            why = "Both judges agreed" if both else ("Words judge was very sure" if c["score"] >= 90 and
                                                     st["decide_mode"] == "either" else "Forced: no clip for a while")
            c["judges"] = {"words": c["score"], "reaction": rs or None, "why": why}
            c["reason"] = f"{c['reason']} ({why.lower()}.)"
            self._add_clip(c)
            self._verdict(verdict, "Clipped: " + why.lower())
            added += 1
            must = False
            if added >= (1 if every <= 2 else 2):
                break

    def _visual_highlight(self, start, end, why, verdict, peak=None):
        """One image check around a strong reaction when the words didn't identify a moment."""
        if not why or not why.startswith("Jump:"):
            return False
        if peak is None:
            peak = start + (self.WATCH_BEFORE if self.job.get("watch_broadcast") else self.AUTO_BEFORE)
        length = min(61, self.settings["max_len"])
        a = max(start, peak - min(36, length * 0.6))
        b = min(end, a + length)
        if not a <= peak < b or b - a < self.settings["min_len"] or brain._overlaps(a, b, self.job["clips"]):
            return False
        if any(abs(a - c["start"]) < self.settings["min_gap_min"] * 60 for c in self.job["clips"]):
            return False
        return self._retain_highlight(a, b, peak, why)

    def _review_signals(self, start, end):
        with self.lock:
            chat = self.chat if self.chat_on or self.chat_total else None
            return entertainment.signal_summary(start, end, self.db, chat)

    def _retain_highlight(self, start, end, peak, signal):
        from . import candidates
        settings = dict(self.settings, layout=self._clip_layout())
        self._scan_segments()
        with self.lock:
            if self.segments and self.segments[-1][2] < end and not self.ended:
                return None  # the last segment hasn't been closed by FFmpeg yet
            return candidates.enqueue(self.job, settings, self.segments, start, end, peak, signal,
                                      context=self._review_signals(start, end))

    def _verdict(self, v, result):
        self.verdicts.append(dict(v, result=result))
        del self.verdicts[:-6]

    CLIP_WORDS = re.compile(r"\bclip(\s+(it|that|this))?\b", re.I)
    SAID_BEFORE, SAID_AFTER, SAID_GAP = 60, 15, 45

    def _triggers(self, new_words, *, gaming=False):
        """Built in: when someone says "clip" ("clip it", "clip that"), the AI looks at that moment as soon as its
        transcript is ready; people say it right after something worth clipping. Then the creator's own trigger
        phrases from Setup, which clip straight away with no AI check.

        On a gaming stream the same phrases open one clip and the words are forgotten. They are not sent to the AI.
        """
        if gaming:
            self._gaming_triggers(new_words)
            return
        for w in new_words or []:
            if self.CLIP_WORDS.search(re.sub(r"[^a-z' ]", "", w["w"].lower())) and w["s"] - self.last_said > self.SAID_GAP \
                    and not self.said:
                self.said = {"t": w["s"], "why": 'Someone said "clip"'}
                self.last_said = w["s"]
        phrases = [p.strip().lower() for p in self.settings.get("trigger_words", "").split(",") if p.strip()]
        if not phrases or not new_words:
            return
        key = [re.sub(r"[^a-z0-9']", "", w["w"].lower()) for w in new_words]
        for p in phrases:
            parts = [re.sub(r"[^a-z0-9']", "", x) for x in p.split()]
            for i in range(len(key) - len(parts) + 1):
                if key[i:i + len(parts)] == parts:
                    t = new_words[i]["s"]
                    with self.lock:
                        if not self.user_stopped and len(self.manual) < 3 and t - self.last_trigger > 45:
                            self.last_trigger = t
                            self.manual.append({"start": max(0.0, t - 30), "end": t + 2, "why": f'Someone said "{p}"'})

    def _trigger_hit(self, new_words):
        """The earliest 'clip that' or creator phrase in these words, or nothing."""
        found = []
        for w in new_words or []:
            cleaned = re.sub(r"[^a-z' ]", "", w["w"].lower())
            if self.CLIP_WORDS.search(cleaned):
                found.append((w["s"], 'Someone said "clip"'))
                break
        phrases = [p.strip().lower() for p in self.settings.get("trigger_words", "").split(",") if p.strip()]
        key = [re.sub(r"[^a-z0-9']", "", w["w"].lower()) for w in new_words or []]
        for p in phrases:
            if self.CLIP_WORDS.fullmatch(p):
                continue  # built-in variants only submit a review
            parts = [re.sub(r"[^a-z0-9']", "", x) for x in p.split()]
            if not parts or any(not part for part in parts):
                continue
            for i in range(len(key) - len(parts) + 1):
                if key[i:i + len(parts)] == parts:
                    found.append((new_words[i]["s"], f'Someone said "{p}"'))
                    break
        if not found:
            return None
        # The creator's own phrase names the same moment more clearly than a bare "clip".
        found.sort(key=lambda item: (item[0], item[1] == 'Someone said "clip"'))
        return found[0]

    def _gaming_triggers(self, new_words):
        """Custom triggers remain manual. A generic request to clip only schedules a review."""
        hit = self._trigger_hit(new_words)
        if not hit:
            return
        t, why = hit
        start, end = max(0.0, t - 30), t + 2
        with self.lock:
            if self.user_stopped or len(self.manual) >= 3 or t - self.last_trigger <= 45:
                return
            if brain._overlaps(start, end, self.job.get("clips") or []):
                self.last_trigger = t
                return
            self.last_trigger = t
            if why == 'Someone said "clip"':
                self.said = self.said or {"t": t, "why": why}
            else:
                self.manual.append({"start": start, "end": end, "why": why})

    def _manual_step(self):
        with self.lock:
            ready = [m for m in self.manual if m["end"] <= self.t_done or self.ended]
        gameplay = self._game_audio()
        for req in ready:
            c = brain._tidy({"title": self.job["title"]}, req["start"], req["end"], self._game())
            if not gameplay:
                text = " ".join(w["w"] for w in self.words if req["start"] <= w["s"] <= req["end"])
                usage.set_context(self.job["creator"], self.job["title"] or "Live stream")
                try:
                    c = brain.describe(text, self.job["title"], self.job["uploader"], timeout=config.LIVE_AI_TIMEOUT)
                except Exception as e:  # noqa: BLE001 - the local clip still renders if the optional AI fails
                    self.job["ai"]["last_error"] = str(e)[-200:]
            with self.lock:
                if self.user_stopped:
                    return
                self.manual.remove(req)
            c.update(start=round(req["start"], 2), end=round(min(req["end"], self.samples / SR), 2), score=0)
            if req.get("why"):
                c["reason"] = req["why"]
            self._add_clip(c)

    def _clip_layout(self):
        gaming = bool(self._game() or self.settings.get("watchlist") or speaker.protected(self.job, self.settings))
        return render.choose_layout(creators.layout_preference(self.settings), gaming)

    def _add_clip(self, c):
        self.n += 1
        c.update(id=f"clip{self.n:03d}", style=self.settings["style"], layout=self._clip_layout(),
                 captions=self.job["options"].get("captions", True), status="queued", version=0, made_at=time.time())
        with self.lock:
            self.job["clips"].append(c)
        jobs.save(self.job)
        if not jobs.enqueue_recording_render(lambda: self._render(c)):
            c.update(status="error", error="The render queue is full, so this moment was skipped. Recording continues.")
            jobs.save(self.job)

    def _render(self, clip):
        """Runs on the render worker: copy the needed buffer pieces, then make the clip."""
        deadline = time.time() + 45
        while time.time() < deadline:
            self._scan_segments()
            if self.ended or (self.segments and self.segments[-1][2] >= clip["end"] + 1):
                break
            time.sleep(1)
        load.wait_for_disk()
        with self.lock:
            segs = [s for s in self.segments if s[2] > clip["start"] - PAD and s[1] < clip["end"] + PAD and s[0].exists()]
        if not segs or segs[0][1] > clip["start"] + 2:
            clip.update(status="error", error="That part of the stream is no longer in the buffer.")
            jobs.save(self.job)
            return
        if "width" not in self.job:
            meta = media.probe(segs[0][0])
            self.job.update(width=meta["width"], height=meta["height"])
        lst = self.dir / "clips" / f"{clip['id']}.txt"
        indexed = clip.get("entertainment")
        # A local index lets FFmpeg seek to the selected beat without re-encoding the source.
        lst.write_text("".join(f"file '{path.as_posix()}'\n" + (f"duration {b - a:.6f}\n" if indexed else "")
                               for path, a, b in segs), encoding="utf-8")
        suffix = "mkv" if indexed else "ts"
        src = self.dir / "clips" / f"{clip['id']}.src.{suffix}"
        parts = {s[0].stem.split("_")[0] for s in segs}
        mic = len(parts) == 1 and bool(speaker.declared_track(self.job.get("game_mic_track")))
        mapping = ["-map", "0:v:0", "-map", "0:a:0"] + (["-map", "0:a:1?"] if mic else [])
        try:
            with load.heavy_work(writes_video=True):
                media.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                           *mapping, "-c", "copy", str(src)])
        except Exception as e:  # noqa: BLE001
            clip.update(status="error", error=media_safe(e))
            jobs.save(self.job)
            return
        finally:
            lst.unlink(missing_ok=True)
        if mic:
            # The recorder maps the optional mic immediately after the programme audio. Across reconnects
            # the source streams may change, so a clip spanning different inputs has no trusted mic.
            clip["mic_track"] = 2
        else:
            clip.pop("mic_track", None)
        if clip.get("layout") in render.GAMEPLAY_LAYOUTS:
            if self.facecam_part != parts or not self.facecam_box:
                self.facecam_box = self._find_facecam(src)
                self.facecam_part = parts
            if self.facecam_box:
                clip["facecam"] = self.facecam_box
            clip["facecam_checked"] = True
        dur = segs[-1][2] - segs[0][1]
        offset = segs[0][1] + self.clock_fix
        if self.words and not speaker.protected(self.job, clip):
            offset = self._align(src, offset, dur)
        self.clock_fix = offset - segs[0][1]  # the two clocks drift ~4 s an hour; start the next clip from here
        clip.update(src=str(src), src_offset=round(offset, 2), src_end=round(offset + dur, 2))
        clip["start"] = max(clip["start"], clip["src_offset"])
        clip["end"] = min(clip["end"], clip["src_end"])
        jobs.render_one(self.job, clip, list(self.words))

    def _align(self, src, guess, dur):
        """Where `src` really starts on the transcript clock. The video pieces and the audio feed keep separate
        clocks that drift apart, so transcribe the clip's own audio and line its words up with the live words.
        Local speech model only: no AI calls."""
        key = lambda w: re.sub(r"[^a-z0-9]", "", w.lower())
        wav = src.with_suffix(".wav")
        try:
            media.extract_audio(src, wav)
            heard = transcribe.transcribe(media.load_audio(wav))
            with self.lock:
                near = [w for w in self.words if guess - 15 <= w["s"] <= guess + dur + 15]
            diffs = []
            for h in heard:
                k = key(h["w"])
                if len(k) < 3:
                    continue
                m = [w["s"] for w in near if key(w["w"]) == k and abs(w["s"] - (guess + h["s"])) < 8]
                if m:
                    diffs.append(min(m, key=lambda s: abs(s - (guess + h["s"]))) - h["s"])
            if len(diffs) >= 4:
                return float(np.median(diffs))
        except Exception:  # noqa: BLE001 - fall back to the piece clock
            pass
        finally:
            wav.unlink(missing_ok=True)
        return guess

    def clip_last(self, seconds):
        end = self.samples / SR
        if end < 5:
            raise ValueError("Nothing has been recorded yet.")
        with self.lock:
            if self.user_stopped or self.ended:
                raise ValueError("This recording has stopped.")
            if len(self.manual) >= 3:
                raise ValueError("Wait for a pending clip before requesting another one.")
            self.manual.append({"start": max(0.0, end - seconds), "end": end})

    def _publish(self):
        elapsed = self.samples / SR
        lines = [] if speaker.protected(self.job, self.settings) else brain.make_lines(
            [w for w in self.words if w["s"] >= self.t_done - 45])[-5:]
        with self.lock:
            sec = int(elapsed)
            self.job.update(
                duration=elapsed,
                live={"elapsed": round(elapsed), "buffer_sec": round(self.segments[-1][2] - self.segments[0][1]) if self.segments else 0,
                      "lines": [l["text"] for l in lines], "level": [round(x) for x in self.db[-60:]],
                      "chat": [self.chat.get(t, 0) for t in range(max(0, sec - 60), sec)] if self.chat_on or self.chat_total else None,
                      "chat_fault": self.chat_fault or None,
                      "jump": self.last_jump or None,
                      "checks": self.checks, "skipped": self.skipped, "tokens": self.tokens, "words": len(self.words),
                      "rejected": self.rejected, "verdicts": list(reversed(self.verdicts)),
                      "every_min": int(self.settings.get("ai_every_min", 3)) or 3,
                      "quiet": self._quiet_status(),
                      "auto": None,
                      "pending_clips": len(self.manual)})
        jobs.save(self.job)

    def _analyze(self):
        cid = self.job["creator"]
        started = False
        while True:
            busy = False
            try:
                if not self.user_stopped and not self.ended:      # a recording cannot run for ever
                    if self._disk_should_stop():
                        pass
                    elif time.time() - self.started_at > config.MAX_LIVE_HOURS * 3600:
                        self.stop(f"Stopped after {config.MAX_LIVE_HOURS:g} hours, the longest one recording can run")
                self._scan_segments()
                busy = not self.user_stopped and self._transcribe_step()
                if not started and self.samples:
                    started = True
                    if not self.user_stopped:
                        self.job.update(status="live", stage="Recording")
                    creators.log(cid, f"Recording started: {self.job['title']}")
                if not self.user_stopped:
                    self._manual_step()
                # Three ways the AI is asked: on the creator's schedule (every N minutes), and always, when the
                # stream suddenly gets louder, the chat gets busier or reacts, or when someone says "clip".
                every = int(self.settings.get("ai_every_min", 3)) or 3
                watch = self.job.get("watch_broadcast")
                before, after = (self.WATCH_BEFORE, self.WATCH_AFTER) if watch else (self.AUTO_BEFORE, self.AUTO_AFTER)
                interval = max(QUIET_MAX, every * 60) if watch and self.settings["ai_only_on_spike"] else every * 60
                self._watch_spikes()
                sp, said = self.spike, self.said
                if self.user_stopped:
                    pass
                elif said and (self.t_done >= said["t"] + self.SAID_AFTER or (self.ended and not busy)):
                    if self._game_audio():
                        end = min(self.t_done, said["t"] + self.SAID_AFTER)
                        start = max(0, end - max(55, self.settings["min_len"] + 5))
                        if end - start >= self.settings["min_len"] and start <= said["t"] < end:
                            if self._retain_highlight(start, end, said["t"], "Spoken trigger review") is None:
                                time.sleep(.25)
                                continue
                    else:
                        self._ask_ai((said["t"] - self.SAID_BEFORE, said["t"] + self.SAID_AFTER), said["why"])
                    self.said = None
                elif sp and (self.t_done >= sp["t"] + after or (self.ended and not busy)):
                    signal = "Jump: " + sp["why"]
                    if speaker.protected(self.job, self.settings):
                        peak = sp["t"]
                        length = min(61, self.settings["max_len"])
                        a = max(0, peak - min(36, length * 0.6))
                        b = min(self.t_done, a + length)
                        if b - a >= self.settings["min_len"] and a <= peak < b:
                            if self._retain_highlight(a, b, peak, signal) is None:
                                time.sleep(.25)
                                continue
                    else:
                        self._ask_ai((sp["t"] - before, sp["t"] + after), signal)
                    self.spike = None
                elif self.t_done - self.last_check >= interval or (self.ended and not busy and self.t_done > self.last_check):
                    self._ask_ai()
                if not self.user_stopped:
                    self._schedule_quiet(draining=self.ended and not busy)
                self._publish()
            except Exception as e:  # noqa: BLE001
                self.job["ai"]["last_error"] = str(e)[-200:]
            # Leaving here must not happen while an AI check is still running: it may still be adding a
            # clip, and cleanup() deletes the buffer that clip is cut from. A jump or a "clip that" that
            # has been noticed but not turned into a candidate yet has to finish too. The stream can end
            # in the gap between that check and this one, and leaving immediately would drop the moment.
            # A stop does not keep a jump that had not been sent. Stopping is still instant on the page:
            # stop() has already written the status.
            if ((self.user_stopped and not self.manual and not self.ai_busy and not self.quiet_busy)
                    or (self.ended and not busy and not self.ai_busy and not self.quiet_busy
                        and len(self.pending) < SR * 2 and not self.manual
                        and not self.spike and not self.said)):
                break
            if not busy:
                time.sleep(2)
        failed = bool(self.job.get("error")) and not started
        self.job.update(status="error" if failed else "done", stage="Could not record" if failed else self.end_note)
        jobs.save(self.job)
        creators.log(cid, f"Recording finished ({self.end_note.lower()}): {len(self.job['clips'])} clips, "
                          f"{round(self.samples / SR / 60)} min" if not failed else f"Recording failed: {self.job['error']}")

        if failed:
            alerts.notify(f"recording failed for {self.job['source']['name']}: {self.job['error']}")
        else:
            alerts.notify(f"recording finished for {self.job['source']['name']}: {len(self.job['clips'])} clips, "
                          f"{round(self.samples / SR / 60)} min.")

        def cleanup():  # runs after any queued renders, then frees the buffer
            while self.ingesting:
                time.sleep(0.2)
            if not self.job.get("error"):
                for f in self.buf.glob("*"):
                    f.unlink(missing_ok=True)
            self.finished = True
            SESSIONS.pop(self.job["id"], None)

        jobs.submit_live(cleanup)


def recover(job):
    """After a restart: finish the clips of an interrupted recording from the stream pieces still on disk."""
    c = creators.get(job["creator"]) or dict(creators.DEFAULTS)
    s = Session(job, c)
    s.ended, s.end_note = True, "Recording stopped when the studio closed"
    s.part = max((int(path.stem[1:]) for path in s.buf.glob("p*.csv")
                  if re.fullmatch(r"p\d+", path.stem)), default=0)
    s._scan_segments(recover=True)
    try:
        s.words = json.loads((s.dir / "words.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        s.words = []
    s.n = len(job["clips"])
    todo = [k for k in job["clips"] if k.get("status") == "queued" and not k.get("candidate")]
    for k in todo:
        jobs.submit_live(lambda k=k: s._render(k))

    def cleanup():
        for f in s.buf.glob("*"):
            f.unlink(missing_ok=True)
        job.pop("recover", None)
        jobs.save(job)
        creators.log(job["creator"], f"Finished {len(todo)} clip(s) from a recording interrupted by a restart")

    jobs.submit_live(cleanup)


def recording_blocked_reason():
    """Why a new recording should wait, or "" when it may start.

    A full disk gets one cleanup first. If it is still full, nothing new starts.
    When space is only tight, the recording already running keeps going and a second one waits."""
    if load.render_disk_full():
        from . import storage
        storage.sweep(reason="disk")
        load.refresh_disk()
        if load.render_disk_full():
            return "There is not enough disk space to start recording."
    if load.disk_tight() and recording_count() >= 1:
        return "Disk space is low, so PeakCut is recording only one stream until there is more room."
    return ""


def start_session(creator: dict, url=None, *, watch=None, watch_limit=None) -> dict:
    with _start_lock:
        return _start_session(creator, url, watch, watch_limit)


def _start_session(creator, url, watch, watch_limit):
    if watch:
        current = creators.get(creator["id"])
        if not current or not current["auto_watch"] or current["channel"] != creator["channel"]:
            raise ValueError("That channel is no longer enabled for recording.")
        creator = current
    url = normalize(url or creator.get("channel") or "")
    if not re.match(r"^https?://[^/]+\.[^/]+/", url + "/"):
        raise ValueError("Add this creator's channel link first.")
    if active_for(creator["id"]):
        raise ValueError("This creator is already being recorded.")
    if not media.site_allowed(url):
        raise ValueError("Channel links must be from YouTube, Twitch or Kick.")
    if media.is_youtube(url) and media.youtube_paused():
        raise ValueError(media.YT_BLOCKED.replace("download videos", "record YouTube streams")
                         .replace("Upload the video file instead, or use a Twitch or Kick link. YouTube links",
                                  "Twitch and Kick streams still work. YouTube"))
    if len(active_mine()) >= config.MAX_LIVE_PER_USER:
        raise ValueError(f"You're already recording {len(active_mine())} streams, the most this server allows at once. Stop one first.")
    ceiling = config.MAX_LIVE_TOTAL if watch_limit is None else min(watch_limit, config.MAX_LIVE_TOTAL)
    if recording_count() >= ceiling or (recording_count() and load.busy()):
        raise ValueError("PeakCut is recording as many streams as it can right now. Try again in a little while.")
    blocked = recording_blocked_reason()
    if blocked:
        raise ValueError(blocked)
    if config.LOW_RESOURCE and load.memory_low():
        raise ValueError("There is not enough free memory to start recording yet.")
    from . import tools
    if tools.missing():
        raise ValueError(tools.HELP)
    job = jobs.create({"type": "live", "url": url, "name": f"{creator['name']} live"}, {}, enqueue=False,
                      creator=creator["id"], kind="live")
    job.update(status="live", stage="Connecting to the stream")
    if watch:
        job.update(watch_broadcast=watch["broadcast"], watch_channel=creator["channel"], title=watch["title"])
        embed = str(watch.get("embed") or "")
        # YouTube's past broadcast keeps this video id. Remembering it stops the same
        # stream being downloaded again once the live recording already has it.
        if embed and "youtube" in (creator.get("channel") or "").lower() and re.fullmatch(r"[\w-]{11}", embed):
            job["watch_video"] = embed
    jobs.save(job)
    Session(job, creator).start()
    return job


def _watch_user(uid):
    """Start recording any of this user's auto-record creators who have gone live."""
    from . import watchlist
    with ctx.as_user(uid):
        try:
            todo = [c for c in creators.all_creators() if c["auto_watch"] and c["channel"]]
            if not todo:
                return
        except Exception:  # noqa: BLE001
            return
        managed = sorted((c for c in todo if c.get("watchlist")), key=lambda c: c["watchlist"]["order"])
        if managed and auth.is_verified(uid):
            try:
                watchlist.poll(managed)
            except Exception:  # noqa: BLE001
                from . import discord_clips
                discord_clips.event("status", "watcher:" + time.strftime("%Y-%m-%d"),
                                    "The watchlist check was interrupted. PeakCut will try again.")
            try:
                from . import vod
                vod.scan(managed)
            except Exception:  # noqa: BLE001
                from . import discord_clips
                discord_clips.event("status", "vod:" + time.strftime("%Y-%m-%d"),
                                    "Checking for new videos was interrupted. PeakCut will try again.")
        for c in (c for c in todo if not c.get("watchlist")):
            _watch_one(c)


def check_now(cid):
    """Auto-record was just turned on: look now, on a thread, instead of waiting for the next round."""
    uid = ctx.uid()

    def run():
        from . import profiles
        with ctx.as_user(uid):
            c = creators.get(cid)
            if not c or not c["auto_watch"] or not c["channel"]:
                return
            for url in c.get("channels", {}).values():
                profiles._live.pop(url.rstrip("/").lower(), None)     # a fresh answer, not one from two minutes ago
            _watch_one(c)
            profiles.refresh(cid, force=True)
    threading.Thread(target=run, daemon=True).start()


def _watch_one(c):
    """Start recording this auto-record creator if they are live on any of their channels."""
    from . import profiles
    try:
        if active_for(c["id"]) or len(active_mine()) >= config.MAX_LIVE_PER_USER or len(active()) >= config.MAX_LIVE_TOTAL or (active() and load.busy()):
            return
        # the chosen channel first, then their other platforms
        urls = [c["channel"]] + [u for u in c.get("channels", {}).values() if u != c["channel"]]
        for url in urls:
            # one shared "are they live?" answer per channel, however many people follow it
            status = profiles.live_shared(profiles.platform_of(url), url)
            if not status.get("live") or status.get("error"):
                continue
            if media.is_youtube(url):
                # check YouTube will hand over the stream before making a recording that could only fail
                if media.youtube_paused():
                    continue
                try:
                    resolve(normalize(url))
                except NotLive:
                    continue
            start_session(c, url)
            where = creators.platform_key(url).title()
            creators.log(c["id"], f"Went live on {where}: recording started automatically")
            alerts.notify(f"{c['name']} went live on {where}, recording started.")
            break
    except NotLive:
        pass
    except Exception as e:  # noqa: BLE001
        creators.log(c["id"], f"Auto-record check failed: {str(e)[-150:]}")


def watch_loop():
    """Every two minutes, start recording any creator set to auto-record who has gone live. Covers every user,
    several at a time, so the round stays short however many accounts there are."""
    from concurrent.futures import ThreadPoolExecutor
    time.sleep(20)
    pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="watch")
    while True:
        t0 = time.time()
        try:
            list(pool.map(_watch_user, auth.user_ids()))
        except Exception:  # noqa: BLE001
            pass
        time.sleep(max(15, 120 - (time.time() - t0)))


def _resume_recordings(paused):
    """Recordings that were running when the server stopped: start recording the same channel again, if the
    stream is still on. Tried for a few minutes, since the server may come back a little before the network."""
    time.sleep(10)
    for _ in range(6):
        left = []
        for uid, cid, url in paused:
            with ctx.as_user(uid):
                try:
                    c = creators.get(cid)
                    if not c or active_for(cid):
                        continue
                    resolve(normalize(url))      # raises NotLive if the stream has ended: no empty recording is made
                    start_session(c, url)
                    creators.log(cid, "Recording picked up again after a server update")
                except NotLive:
                    continue                  # the stream ended while the server was away
                except Exception:  # noqa: BLE001 - try again shortly
                    left.append((uid, cid, url))
        if not left:
            return
        paused = left
        time.sleep(30)


def start():
    paused = []
    recovering = []
    for j in jobs.all_jobs():
        if j.get("recover"):
            recovering.append(j)
        if j.get("was_live") and j.get("creator"):
            if not j.get("watch_broadcast"):
                paused.append((j["user"], j["creator"], j["source"]["url"]))
            j.pop("was_live", None)
            jobs.save(j)
    if paused:
        threading.Thread(target=_resume_recordings, args=(paused,), daemon=True).start()
    def recover_all():
        for job in recovering:
            with ctx.as_user(job["user"]):
                try:
                    recover(job)
                except Exception:  # noqa: BLE001 - an unusable buffer must not hold up another recording
                    job.pop("recover", None)
                    job.update(status="error", stage="Could not recover the recording")
                    for clip in job["clips"]:
                        if clip.get("status") == "queued":
                            clip.update(status="error", error="Could not recover this clip from the recording.")
                    jobs.save(job)
    if recovering:
        threading.Thread(target=recover_all, daemon=True, name="live-recovery").start()
    threading.Thread(target=watch_loop, daemon=True).start()
