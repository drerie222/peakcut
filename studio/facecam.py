"""Where the facecam is.

A gaming stream is a game with a small webcam picture in one corner of it. The
short keeps the gameplay readable and shows the webcam separately.

The webcam is found by the one thing a webcam always has and a game almost never
has: a straight border that stays in the same place in every frame. A wall in
the game moves, a HUD bar changes, but the edge of the webcam box does not move
at all. A second thing tells the webcam apart from the game's own panels, which
have straight borders too: the picture inside a webcam is almost still, while
the game behind a panel keeps moving.

Across frames spread through the video, look for a lasting change in brightness
across a line. The lines must also stand out along the sides of the proposed box.

One frame can also be shown to the AI (`detect(path, ask=...)`), which is better
than any measurement at telling a person from a game character. Its answer is
measured again on the picture before it is used, so being wrong costs a search,
not a clip.

Only numpy and ffmpeg, which are already here.
"""

from __future__ import annotations

import subprocess
from io import BytesIO
from pathlib import Path

import numpy as np

from . import load

W, H = 320, 180            # the picture is looked at small: only the lines matter
MAX_FRAMES = 24            # frames spread through the video
MIN_SIZE = 0.12            # the smallest a webcam may be, as a part of the width or height
MAX_SIZE = 0.60            # and the largest
ASPECT_MIN = 0.55          # the narrowest: a phone held upright is about 0.56
ASPECT_MAX = 3.20          # the widest: a banner or a ticker is wider than this
STILL_FRAC = 0.35          # how much of the game's own movement a webcam picture may have
STILL_MIN = 6.0            # and the floor, for a game that itself is almost still
STILL_SHARE = 0.30         # at most this much of a webcam picture may be moving, or the game is showing through
EDGE_FLUSH = 0.02          # a side this close to the frame's own edge is the edge
MATCH = 0.35               # how much a box the AI points at must cover a measured box to be that box
EDGE = 2.2                 # how much brighter than the average line a border must be


@load.serial_work
def _frames(path: str | Path, count: int = MAX_FRAMES) -> np.ndarray:
    """The video as a few grey frames, spread through it."""
    try:
        dur = _duration(path)
        rate = max(count / dur, 0.02) if dur > 0 else 0.2
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", *load.ffmpeg_threads(), "-i", str(path), "-filter_threads", "1",
             "-vf", f"fps={rate:.4f},scale={W}:{H},format=gray",
             "-frames:v", str(count), "-threads", "1", "-f", "rawvideo", "-"],
            capture_output=True, timeout=180)
    except Exception:  # noqa: BLE001 - no ffmpeg or an unreadable file: no facecam, not a failure
        return np.zeros((0, H, W), dtype=np.uint8)
    raw = proc.stdout or b""
    size = W * H
    n = len(raw) // size
    # A killed or failed decode can leave a short tail. Whole frames only, and nothing at all
    # when the read did not succeed: a partial picture must not be measured as a border.
    if proc.returncode != 0 or n < 4:
        return np.zeros((0, H, W), dtype=np.uint8)
    return np.frombuffer(raw[:n * size], dtype=np.uint8).reshape(n, H, W)


def _duration(path: str | Path) -> float:
    try:
        proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                               "-of", "default=nw=1:nk=1", str(path)],
                              capture_output=True, text=True, timeout=60)
        return float((proc.stdout or "").strip() or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def _edges(frames: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The contrast that lasts across each pixel boundary in the sampled frames."""
    f = frames.astype(np.int16)
    lower, upper = (len(f) - 1) // 2, len(f) // 2

    def persistent(axis):
        contrast = np.diff(f, axis=axis)
        contrast.partition((lower, upper), axis=0)
        # Use the middle sample closer to zero. If they straddle zero, neither
        # direction has a majority, even if one is brighter than the other.
        return np.maximum(0, np.maximum(contrast[lower], -contrast[upper]))

    return persistent(2), persistent(1)


def _peaks(profile: np.ndarray, limit: int) -> list[tuple[int, float]]:
    """The lines that stand out: (where, how much)."""
    if len(profile) < 3:
        return []
    med = float(np.median(profile)) or 1.0
    out = []
    for i in range(1, len(profile) - 1):
        if profile[i] >= profile[i - 1] and profile[i] > profile[i + 1] and profile[i] > EDGE * med:
            out.append((i, float(profile[i] / med)))
    return sorted(out, key=lambda p: -p[1])[:limit]


def _has_borders(box, edges):
    """Check the lines along the box itself, where edges elsewhere in the picture cannot help."""
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    vertical, horizontal = edges
    cols = vertical[y0:y1, :].sum(axis=0)
    rows = horizontal[:, x0:x1].sum(axis=1)
    for profile, extent, sides in ((cols, W, (x0, x1)), (rows, H, (y0, y1))):
        floor = EDGE * (float(np.median(profile)) or 1.0)
        for side in sides:
            if 0 < side < extent:
                # A boundary snapped at full size can be one pixel away on the small grid.
                nearby = profile[max(0, side - 1):side + 2]
                if nearby.max() <= floor:
                    return False
    return True


def _size(path: str | Path) -> tuple[int, int]:
    proc = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                           "-show_entries", "stream=width,height", "-of", "default=nw=1", str(path)],
                          capture_output=True, text=True, timeout=60)
    w = h = 0
    for line in (proc.stdout or "").splitlines():
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        try:
            if k.strip() == "width":
                w = int(v.strip())
            elif k.strip() == "height":
                h = int(v.strip())
        except ValueError:
            continue
    return w, h


def _stillness(frames: np.ndarray) -> np.ndarray:
    """How much each pixel changes over the frames.

    A webcam picture barely changes: a person sits in a room and shifts a little. The game changes every
    frame. This is the one thing that tells a webcam apart from the game's own panels, which have straight
    borders too and are drawn over the game with the game showing through them."""
    return frames.astype(np.float32).std(axis=0)


def _plausible(x0, y0, x1, y1, still, light, game, share=STILL_SHARE):
    """Could this rectangle be a webcam picture? Judged on its shape, its stillness and its light.

    Returns how much it moves, or None. Nothing here says which corner it is in: a webcam may sit in a
    corner, along one edge, or with a margin all round."""
    bw, bh = (x1 - x0) / W, (y1 - y0) / H
    if not (MIN_SIZE <= bw <= MAX_SIZE and MIN_SIZE <= bh <= MAX_SIZE):
        return None
    # measured in pixels: a 4:3 picture is 1.33, a phone held upright is 0.56
    aspect = (bw * W) / max(1e-6, bh * H)
    if not (ASPECT_MIN <= aspect <= ASPECT_MAX):
        return None
    a, b, c, d = int(x0), int(y0), int(x1), int(y1)
    inside = still[b:d, a:c]
    if not inside.size:
        return None
    cut = max(STILL_MIN, STILL_FRAC * game)
    moving = float(np.median(inside))
    if moving > cut:
        return None                    # it changes with the game: it is the game
    if float((inside > cut).mean()) > share:
        return None                    # a good part of it moves: the game is showing through
    if float(light[b:d, a:c].mean()) < 0.30 * float(light.mean()):
        return None                    # a black hole, not a picture
    if _game_past_border(inside, game):
        return None                    # one side is the game, past the webcam's own border
    return moving


def _game_past_border(inside, game) -> bool:
    """True when a strip along one side moves like the game while the middle sits still.

    The frame's own edge is not a line in the picture, but it is offered as a side of a box.
    A webcam that stops short of that edge would otherwise grow until it hits the frame, and
    the game in the gap would be treated as part of the camera. The middle of a real camera
    is the quiet part. A strip that moves like the game does not belong to it."""
    height, width = inside.shape
    band = max(2, min(height, width) // 8)
    if height <= band * 2 + 1 or width <= band * 2 + 1:
        return False
    middle = float(np.median(inside[band:-band, band:-band]))
    # Halfway from the quiet middle toward the game. Bleed on a real border stays nearer
    # the middle; the game in the gap does not.
    limit = middle + max(3.0, 0.45 * max(0.0, float(game) - middle))
    strips = (inside[:band], inside[-band:], inside[:, :band], inside[:, -band:])
    return any(float(np.median(strip)) > limit for strip in strips)


def _past_real_border(side, opposite, peaks, extent, own) -> bool:
    """True when this side is only the picture's edge, and the camera border is further in.

    A webcam that touches the frame has its border on that edge. One that stops short has a
    strong line of its own, with the game in between. The frame edge is offered as a side even
    when nothing is drawn there, so without this check the box grows across the gap. How much
    the gap moves depends on the encoder: a newer ffmpeg can leave that noise almost still, so
    the check looks at the line, not at the movement."""
    edge = float(extent)
    if side not in (0.0, edge) or side in peaks:
        return False
    flush = max(3.0, EDGE_FLUSH * extent)
    floor = max(8.0, 0.2 * own) if own else 8.0
    best_pos, best_score = None, 0.0
    for pos, score in peaks.items():
        inside = (0.0 < pos < opposite) if side == 0.0 else (opposite < pos < edge)
        if inside and score > best_score:
            best_pos, best_score = pos, score
    if best_pos is None or best_score < floor:
        return False
    return abs(side - best_pos) > flush


def _local(vpeaks, hpeaks, still, light, edges):
    """Every rectangle the strong straight lines can make, that still looks like a camera.

    Returns them best first: the one whose weakest border is the strongest, and of those the bigger."""
    game = float(np.median(still))
    xs = sorted({0.0, float(W)} | {float(x) for x, _ in vpeaks[:10]})
    ys = sorted({0.0, float(H)} | {float(y) for y, _ in hpeaks[:10]})
    vs = {float(x): s for x, s in vpeaks}
    hs = {float(y): s for y, s in hpeaks}
    out = []
    for i, x0 in enumerate(xs):
        wx = [vs[v] for v in (x0,) if v in vs]
        for x1 in xs[i + 1:]:
            wscore = wx + [vs[v] for v in (x1,) if v in vs]
            for j, y0 in enumerate(ys):
                hy0 = [hs[v] for v in (y0,) if v in hs]
                for y1 in ys[j + 1:]:
                    score = wscore + hy0 + [hs[v] for v in (y1,) if v in hs]
                    if len(score) < 2:
                        continue       # a box needs two borders of its own, or it is just the frame
                    moving = _plausible(x0, y0, x1, y1, still, light, game)
                    if moving is None or not _has_borders((x0, y0, x1, y1), edges):
                        continue
                    own = min(score)
                    if (_past_real_border(x0, x1, vs, W, own) or _past_real_border(x1, x0, vs, W, own)
                            or _past_real_border(y0, y1, hs, H, own) or _past_real_border(y1, y0, hs, H, own)):
                        continue
                    key = (min(score), (x1 - x0) * (y1 - y0))
                    out.append({"key": key, "x": x0, "y": y0, "x1": x1, "y1": y1,
                                "score": round(min(score), 2), "moving": moving})
    return sorted(out, key=lambda c: c["key"], reverse=True)


def _overlap(a, box) -> float:
    """How much two boxes cover the same ground: 1 when they are the same, 0 when they do not touch."""
    ax0, ay0, ax1, ay1 = a["x"], a["y"], a["x1"], a["y1"]
    bx, by, bw, bh = box
    bx0, by0, bx1, by1 = bx * W, by * H, (bx + bw) * W, (by + bh) * H
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = ix * iy
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / union if union > 0 else 0.0


def _framing(best, candidates):
    """Prefer the surrounding webcam border over a strong interior edge of the same camera."""
    area = (best["x1"] - best["x"]) * (best["y1"] - best["y"])
    larger = [box for box in candidates if box["x"] <= best["x"] + 1 and box["y"] <= best["y"] + 1
              and box["x1"] >= best["x1"] - 1 and box["y1"] >= best["y1"] - 1
              and area < (box["x1"] - box["x"]) * (box["y1"] - box["y"]) <= area * 2.1
              and box["score"] >= best["score"] * 0.5 and box["moving"] <= max(3.0, best["moving"] * 1.5)]
    return max(larger, key=lambda box: (box["x1"] - box["x"]) * (box["y1"] - box["y"]), default=best)


def _gray_frame(path: str | Path, w: int, h: int, moment: float) -> np.ndarray | None:
    """One full-size grey frame at `moment` seconds. A failed read is skipped, not guessed."""
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, moment):.1f}", *load.ffmpeg_threads(),
             "-i", str(path), "-filter_threads", "1", "-threads", "1", "-frames:v", "1",
             "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            capture_output=True, timeout=30)
    except Exception:  # noqa: BLE001
        return None
    raw = proc.stdout or b""
    if proc.returncode != 0 or len(raw) < w * h:
        return None
    return np.frombuffer(raw[:w * h], dtype=np.uint8).reshape(h, w).astype(np.float32)


@load.serial_work
def _full_frame(path: str | Path) -> np.ndarray | None:
    """A full-size grey picture of the borders, taken from several moments.

    One frame can put a bright line of the game next to the webcam and pull the box onto it.
    The median of several moments keeps the line that is there every time and drops the rest.
    The moments are spread through the video, with a seek to each one, so a long recording is
    not decoded from the start."""
    w, h = _size(path)
    if not w or not h:
        return None
    dur = _duration(path)
    moments = [0.0] if dur <= 0 else [dur * (i + 1) / 6.0 for i in range(5)]
    frames = []
    for moment in moments:
        frame = _gray_frame(path, w, h, moment)
        if frame is not None:
            frames.append(frame)
    if not frames:
        return None
    return np.median(np.stack(frames, axis=0), axis=0)


def _best(profile: np.ndarray, approx: float, span: float) -> float:
    """The strongest change near a guessed line."""
    lo, hi = max(0, int(approx - span)), min(len(profile), int(approx + span) + 1)
    seg = profile[lo:hi]
    return float(lo + seg.argmax()) if len(seg) else float(approx)


def _snap(path: str | Path, box, w: int, h: int, span: float = 0.0):
    """A box on the small grid, put onto the borders that are really in the picture.

    A border the small grid found is a pixel or two out; a box a model proposed can be a good part of the
    frame out, which is what `span` is for. A side within a hair of the frame's own edge is the edge."""
    frame = _full_frame(path)
    if frame is None:
        return None
    fh, fw = frame.shape
    x0, y0, x1, y1 = box
    a, b, c, d = (int(x0 * fw / W), int(y0 * fh / H), int(x1 * fw / W), int(y1 * fh / H))
    col = np.abs(np.diff(frame[b:d, :], axis=1)).sum(axis=0)
    row = np.abs(np.diff(frame[:, a:c], axis=0)).sum(axis=1)
    # The small grid is coarse: the border it names can be two of its own pixels off, and each of
    # those is several pixels in the full picture. A box the model proposed can be much further
    # out, which is what `span` is for. The picture is the median of several moments, so a line
    # that shows up in only one of them cannot win.
    spread = max(4.0, span * max(fw, fh), 2.0 * max(fw / W, fh / H))

    def line(profile, approx, edge, extent):
        if abs(approx - edge) <= EDGE_FLUSH * extent:
            return float(edge)
        return _best(profile, approx, spread)

    return (line(col, x0 * fw / W, 0, fw), line(row, y0 * fh / H, 0, fh),
            line(col, x1 * fw / W, fw, fw), line(row, y1 * fh / H, fh, fh))


def _corner(x0, y0, x1, y1, w, h) -> str:
    """What part of the frame the box is on: its corner, its edge, or the middle."""
    near = EDGE_FLUSH
    left, right = x0 <= w * near, x1 >= w * (1 - near)
    top, bottom = y0 <= h * near, y1 >= h * (1 - near)
    if left and top:
        return "top-left"
    if right and top:
        return "top-right"
    if left and bottom:
        return "bottom-left"
    if right and bottom:
        return "bottom-right"
    if left or right:
        return "right" if right else "left"
    if top or bottom:
        return "bottom" if bottom else "top"
    return "middle"


def _finish(path: str | Path, found: dict, w: int, h: int, still: np.ndarray) -> dict | None:
    """The box in source pixels, with how sure it is that this is really a camera."""
    snapped = _snap(path, (found["x"], found["y"], found["x1"], found["y1"]), w, h)
    if not snapped:
        return None
    x0, y0, x1, y1 = snapped
    if x1 - x0 < w * MIN_SIZE or y1 - y0 < h * MIN_SIZE:
        return None
    inside = still[int(found["y"]):int(found["y1"]), int(found["x"]):int(found["x1"])]
    game = float(np.median(still))
    moving = float(np.median(inside)) if inside.size else 99.0
    # sure of it when the picture inside hardly moves while the game around it is racing
    conf = "high" if moving <= max(3.0, 0.25 * game) else "low"
    return {"x": int(round(x0)), "y": int(round(y0)), "w": int(round(x1 - x0)), "h": int(round(y1 - y0)),
            "corner": _corner(x0, y0, x1, y1, w, h), "score": found.get("score", 0.0), "conf": conf}


@load.serial_work
def _frame_jpeg(path: str | Path, width: int = 768, at=None) -> bytes:
    """One frame of the stream, small, as a JPEG: what a model is shown."""
    try:
        moment = _duration(path) / 2.0 if at is None else at
        seek = ["-ss", f"{max(0.0, moment):.1f}"]
        # A short .ts piece is often one group of pictures. Seeking before the file can jump past it.
        accurate = at is not None and Path(path).suffix.lower() == ".ts"
        return subprocess.run(
            ["ffmpeg", "-v", "error", *( [] if accurate else seek), *load.ffmpeg_threads(), "-i", str(path),
             *(seek if accurate else []), "-filter_threads", "1", "-threads", "1",
             "-frames:v", "1", "-vf", f"scale={width}:-2", "-pix_fmt", "yuvj420p", "-q:v", "4",
             "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
            capture_output=True, timeout=120 if at is None else 10).stdout or b""
    except Exception:  # noqa: BLE001
        return b""


def _frame_activity(frames) -> float:
    """How much the picture changes from one sampled frame to the next, as mean luma difference.

    A frozen screen, a menu or a black frame sits near zero. Ordinary play, even when it is quiet, moves."""
    prev = None
    changes = []
    for im in frames:
        gray = np.asarray(im.convert("L"), dtype=np.float32)
        if prev is not None and prev.shape == gray.shape:
            changes.append(float(np.abs(gray - prev).mean()))
        prev = gray
    return sum(changes) / len(changes) if changes else 0.0


@load.serial_work
def frame_sheet(segments, times):
    """(jpeg, captured stream times, motion) for a strip of frames. Motion is zero when fewer than two decode."""
    from PIL import Image

    frames, captured = [], []
    for t in sorted({round(float(t), 1) for t in times}):
        part = next(((path, start) for path, start, end in segments if start <= t < end), None)
        if not part:
            continue
        raw = _frame_jpeg(part[0], width=480, at=t - part[1])
        if not raw:
            continue
        try:
            with Image.open(BytesIO(raw)) as im:
                frames.append(im.convert("RGB"))
        except OSError:
            continue
        captured.append(t)
    if len(frames) < 2:
        for im in frames:
            im.close()
        return b"", [], 0.0
    activity = _frame_activity(frames)
    sheet = Image.new("RGB", (480, sum(im.height for im in frames)))
    offset = 0
    try:
        for im in frames:
            sheet.paste(im, (0, offset))
            offset += im.height
        result = BytesIO()
        sheet.save(result, format="JPEG", quality=80)
        return result.getvalue(), captured, activity
    finally:
        sheet.close()
        for im in frames:
            im.close()


def frame_strip(segments, times):
    """Combine a few frames from the rolling buffer for a single visual check."""
    jpeg, _, _ = frame_sheet(segments, times)
    return jpeg


def _asked(path: str | Path, ask):
    """One frame to the model: (did it look, its box as parts of the frame or None)."""
    jpeg = _frame_jpeg(path)
    if not jpeg:
        return False, None
    try:
        answer = ask(jpeg) or {}
    except Exception:  # noqa: BLE001 - a model that cannot look is not a failure
        return False, None
    return bool(answer.get("looked")), answer.get("box")


def _seen(path: str | Path, box, w: int, h: int, still: np.ndarray, light: np.ndarray, edges) -> dict | None:
    """A box the model proposed, put onto the picture's real borders and checked like any other.

    A model reads a picture well but places a box roughly, and it can be wrong about the whole thing. So
    its box is only believed where the borders are really there and the picture inside really is still."""
    fx, fy, fw, fh = box
    snapped = _snap(path, (fx * W, fy * H, (fx + fw) * W, (fy + fh) * H), w, h, span=0.12)
    if not snapped:
        return None
    x0, y0, x1, y1 = snapped
    if x1 - x0 < w * MIN_SIZE or y1 - y0 < h * MIN_SIZE:
        return None
    small = (x0 * W / w, y0 * H / h, x1 * W / w, y1 * H / h)
    # The model has already said a person is here, so the picture inside is allowed to move more than a
    # measured box would be; what it may not be is the game itself.
    if _plausible(*small, still, light, float(np.median(still)), share=1.0) is None or not _has_borders(small, edges):
        return None
    found = {"x": small[0], "y": small[1], "x1": small[2], "y1": small[3], "score": 0.0}
    return _finish(path, found, w, h, still)


def detect(path: str | Path, ask=None) -> dict | None:
    """The facecam's box in the source, in source pixels, or None.

    The box is given as x, y, width, height, with the confidence in "score" and
    how sure we are that it is a camera in "conf".

    `ask` is shown one frame of the stream and says where the webcam is (brain.look_for_facecam). Its
    answer is measured again on the picture before it is believed, so a model that is wrong costs the
    search an idea, not a broken clip. Without `ask` nothing outside the file is looked at, which is how
    the tests run and how a job with no AI set still works."""
    frames = _frames(path)
    if len(frames) < 4:
        return None
    w, h = _size(path)
    if not w or not h:
        return None
    still = _stillness(frames)
    light = frames.astype(np.float32).mean(axis=0)
    looked, hinted = (False, None)
    if ask is not None:
        looked, hinted = _asked(path, ask)
        if looked and not hinted:
            return None                    # it looked, and there is no webcam on this stream
    edges = _edges(frames)
    vertical, horizontal = edges
    vpeaks, hpeaks = _peaks(vertical.sum(axis=0), 40), _peaks(horizontal.sum(axis=1), 40)
    found = _local(vpeaks, hpeaks, still, light, edges) if (vpeaks and hpeaks) else []
    if looked and hinted:
        # The model is better than any measurement at saying "that is a person", and worse at saying
        # exactly where the lines are. So it picks which of the measured boxes it is, and only if it
        # matches none of them is its own box measured and used.
        match = max(found, key=lambda c: _overlap(c, hinted)) if found else None
        if match and _overlap(match, hinted) >= MATCH:
            return _finish(path, _framing(match, found), w, h, still)
        seen = _seen(path, hinted, w, h, still, light, edges)
        if seen:
            return seen
    if not found:
        return None
    return _finish(path, _framing(found[0], found), w, h, still)
