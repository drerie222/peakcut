"""How busy the server really is, measured every second: processor, memory and disk.

Nothing here counts people. New heavy work (another video, another recording) starts only while the machine has
room, waits in line for a moment when it is nearly full, and is let through the second it frees up again. That is
what keeps a rush from slowing everyone down or crashing the server."""
import os
import shutil
import threading
import time
import tempfile
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

from . import config

BUSY_CPU = float(config.env("PEAKCUT_BUSY_CPU", "82"))          # percent: above this, no extra videos are started
MIN_FREE_RAM_GB = float(config.env("PEAKCUT_MIN_FREE_RAM_GB", "1.5"))
MIN_FREE_DISK_GB = float(config.env("PEAKCUT_MIN_FREE_DISK_GB", "3"))
# Below this, a second recording waits. It defaults to the hard stop. The Hetzner profile raises it
# so the second stream pauses while there is still room to finish the one that is already running.
_tight = config.env("PEAKCUT_DISK_TIGHT_GB", "")
DISK_TIGHT_GB = max(MIN_FREE_DISK_GB, float(_tight)) if _tight else MIN_FREE_DISK_GB
_DISK_RELIEF_GB = 2.0          # once recordings have been cut back, wait for this much extra room before restoring them
_CGROUP_ROOT = Path("/sys/fs/cgroup")
_CGROUP_MEMBERSHIP = Path("/proc/self/cgroup")

_state = {"cpu": 0.0, "ram_free": 99.0, "disk_free": 99.0, "at": 0.0}
_force = None            # tests only: pretend the server is busy (True) or free (False)
_started = False
_lock = threading.Lock()
_cpu_slot = threading.RLock()
_ai_slot = threading.Lock()
_working = threading.local()


def _cpu_times():
    """(busy, total) processor time so far, in any unit."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        n = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime          # noqa: E731
        total = n(kernel) + n(user)                                        # kernel time includes idle time
        return total - n(idle), total
    with open("/proc/stat", encoding="ascii") as f:
        v = [int(x) for x in f.readline().split()[1:9]]
    return sum(v) - v[3] - v[4], sum(v)                                    # everything except idle and waiting on disk


def _cgroup_dirs():
    path = next((line[3:] for line in _CGROUP_MEMBERSHIP.read_text().splitlines()
                 if line.startswith("0::/")), None)
    if path is None or ".." in Path(path).parts:
        return

    group = _CGROUP_ROOT / path.lstrip("/")
    for directory in (group, *group.parents):
        yield directory
        if directory == _CGROUP_ROOT:
            break


def _cgroup_cpu_reader():
    """Read CPU time for the group whose quota limits this process, if there is one."""
    limit = os.cpu_count() or float("inf")
    stats = None
    for directory in _cgroup_dirs():
        try:
            quota, period = (directory / "cpu.max").read_text().split()
            if quota != "max":
                cores = int(quota) / int(period)
                if 0 < cores <= limit:
                    limit, stats = cores, directory / "cpu.stat"
        except (OSError, ValueError, ZeroDivisionError):
            pass

    if stats is None:
        return None

    def read():
        for line in stats.read_text().splitlines():
            key, _, value = line.partition(" ")
            if key == "usage_usec":
                return int(value), time.monotonic_ns() * limit / 1000
        raise ValueError("No CPU usage in cpu.stat")

    return read


def _cgroup_ram_gb(directories):
    headroom = float("inf")
    for directory in directories:
        try:
            ceiling = (directory / "memory.max").read_text().strip()
            if ceiling == "max":
                continue
            current = int((directory / "memory.current").read_text())
            stat = dict(line.split() for line in (directory / "memory.stat").read_text().splitlines())
            limit = int(ceiling)
            available = min(limit, max(0, limit - current + int(stat.get("inactive_file", 0))))
            headroom = min(headroom, available / 1e9)
        except (OSError, ValueError):
            continue
    return headroom


def _ram_free_gb() -> float:
    if os.name == "nt":
        import ctypes

        class M(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "aev")]
        m = M()
        m.dwLength = ctypes.sizeof(M)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.avail / 1e9
    with open("/proc/meminfo", encoding="ascii") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                host = int(line.split()[1]) / 1e6
                try:
                    return min(host, _cgroup_ram_gb(_cgroup_dirs()))
                except OSError:
                    return host
    return 99.0


def _watch():
    read_cpu = _cpu_times
    last = None
    try:
        limited_cpu = _cgroup_cpu_reader()
        if limited_cpu is not None:
            last = limited_cpu()
            read_cpu = limited_cpu
    except (OSError, ValueError):
        pass
    if last is None:
        try:
            last = read_cpu()
        except Exception:  # noqa: BLE001 - keep measuring memory and disk when CPU time is unavailable
            pass
    while True:
        time.sleep(1)
        if last is not None:
            try:
                now = read_cpu()
                used, total = now[0] - last[0], now[1] - last[1]
                last = now
                if total > 0 and used >= 0:
                    # smoothed over a few seconds, so one short spike neither holds people up nor lets too much in
                    _state["cpu"] = 0.55 * _state["cpu"] + 0.45 * min(100.0, 100.0 * used / total)
            except Exception:  # noqa: BLE001
                pass
        try:
            _state["ram_free"] = _ram_free_gb()
        except Exception:  # noqa: BLE001
            pass
        try:
            if time.time() - _state["at"] > 15:
                _state["disk_free"] = shutil.disk_usage(config.DATA_DIR).free / 1e9
                _state["render_free"] = shutil.disk_usage(tempfile.gettempdir()).free / 1e9
                _state["at"] = time.time()
        except Exception:  # noqa: BLE001
            pass


def start():
    global _started
    with _lock:
        if not _started:
            _started = True
            threading.Thread(target=_watch, daemon=True, name="load").start()


def busy() -> bool:
    """True while the machine is close to full: nothing extra should start right now."""
    if _force is not None:
        return _force
    start()
    return _state["cpu"] >= BUSY_CPU or _state["ram_free"] < MIN_FREE_RAM_GB


def refresh_disk():
    """Read free space now. Cleanup calls this so a decision is not stuck on the last sample."""
    try:
        _state["disk_free"] = shutil.disk_usage(config.DATA_DIR).free / 1e9
        _state["render_free"] = shutil.disk_usage(tempfile.gettempdir()).free / 1e9
        _state["at"] = time.time()
    except OSError:
        pass


def _free_gb() -> float:
    return min(_state.get("disk_free", 99.0), _state.get("render_free", 99.0))


def disk_full() -> bool:
    start()
    return _state["disk_free"] < MIN_FREE_DISK_GB


def memory_low() -> bool:
    start()
    return _state["ram_free"] < MIN_FREE_RAM_GB


def ram_free_gb() -> float:
    """Gigabytes still free, from the same sample `busy` uses."""
    start()
    return _state["ram_free"]


def render_disk_full() -> bool:
    return disk_full() or _state.get("render_free", 99) < MIN_FREE_DISK_GB


_relief = {"on": False}


def disk_tight() -> bool:
    """True when a second recording should wait. Stays on until a little extra room comes back,
    so a recording is not stopped and started again every time the number wobbles."""
    start()
    free = _free_gb()
    if free < DISK_TIGHT_GB:
        _relief["on"] = True
        return True
    if _relief["on"] and free < DISK_TIGHT_GB + _DISK_RELIEF_GB:
        return True
    _relief["on"] = False
    return False


def wait_for_disk():
    while render_disk_full():
        time.sleep(1)


@contextmanager
def heavy_work(*, writes_video=False):
    """Put local ASR, frame scans and encodes in the same lane on small machines."""
    if getattr(_working, "active", False):
        yield
        return
    if not config.LOW_RESOURCE:
        if writes_video:
            wait_for_disk()
        yield
        return
    # Release the lane while space or headroom is unavailable so maintenance and the other work can proceed.
    while True:
        with _cpu_slot:
            if not busy() and not (writes_video and render_disk_full()):
                _working.active = True
                try:
                    yield
                finally:
                    _working.active = False
                return
        time.sleep(1)


@contextmanager
def try_heavy():
    """The heavy lane when it is free this instant.

    Live trigger listening uses this so a recording does not wait behind a render, and so it does not
    run beside one on a two-core machine. The caller checks the flag: False means skip this piece.
    """
    if getattr(_working, "active", False) or not config.LOW_RESOURCE:
        yield True
        return
    if busy():
        yield False
        return
    if not _cpu_slot.acquire(blocking=False):
        yield False
        return
    _working.active = True
    try:
        yield True
    finally:
        _working.active = False
        _cpu_slot.release()


def serial_work(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        with heavy_work():
            return fn(*args, **kwargs)
    return run


def serial_ai(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        if not config.LOW_RESOURCE:
            return fn(*args, **kwargs)
        with _ai_slot:
            return fn(*args, **kwargs)
    return run


def ffmpeg_threads():
    return ["-threads", str(config.FFMPEG_THREADS)] if config.LOW_RESOURCE else []


def state() -> dict:
    start()
    return {"cpu": round(_state["cpu"]), "ram_free_gb": round(_state["ram_free"], 1), "disk_free_gb": round(_state["disk_free"], 1),
            "busy": busy(), "busy_cpu": BUSY_CPU, "disk_tight": disk_tight(),
            "min_free_gb": MIN_FREE_DISK_GB, "tight_gb": DISK_TIGHT_GB}
