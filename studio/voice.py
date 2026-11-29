"""Tell the streamer's voice from the rest of a mixed gaming clip.

The clip keeps the mixed soundtrack. This file only decides which words may be
written on it. A small vocal separator pulls singing and speech away from the
game noise, then a saved voice print says whether that speech is the streamer.

The print is learned from a separate microphone track, or from the moment
someone says "clip that", or from two stretches in one clip where the facecam
mouth is moving and the voice is the same. A different voice is left off.
Words that cannot be judged stay off unless plain audio captions are turned on.

The separator is Spleeter (MIT, about 40 MB on disk) and the voice print is
WeSpeaker CAM++ trained on VoxCeleb (Apache-2.0, about 28 MB). Both run here,
on one processor thread, and only for the finished clip.
"""
import json
import re
import shutil
import tarfile
import threading
import urllib.request
from pathlib import Path

import numpy as np

from . import config, load, media

# Measured on two synthetic voices (flite slt and rms) after separation, on two CPUs.
# With the voice louder than a tone, chords or light noise, a different sentence from
# the same voice scored about 0.82 to 0.89. The other voice stayed under about 0.66.
# When both voices play at once the score was about 0.71. A bed louder than the voice
# pushed both scores together near 0.79, so the line is set above that: the loud case
# gets no captions, which is the safe failure. Slices under about 2 seconds are not used.
MATCH = 0.82
REJECT = 0.70
MIN_SECONDS = 2.0
MAX_SECONDS = 120          # captioning is for one short clip, not the whole stream
_SPLEETER = "sherpa-onnx-spleeter-2stems-fp16"
_SPLEETER_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
                 "source-separation-models/sherpa-onnx-spleeter-2stems-fp16.tar.bz2")
_SPEAKER = "wespeaker_en_voxceleb_CAM++.onnx"
_SPEAKER_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
                "speaker-recongition-models/wespeaker_en_voxceleb_CAM++.onnx")
_TRIGGER = re.compile(r"\bclip\s+(?:that|it)\b", re.I)
_lock = threading.Lock()
_engines = {"sep": None, "embed": None}


def model_dir():
    return config.MODELS_DIR / _SPLEETER


def speaker_file():
    return config.MODELS_DIR / _SPEAKER


def ready() -> bool:
    folder = model_dir()
    return (folder / "vocals.fp16.onnx").is_file() and (folder / "accompaniment.fp16.onnx").is_file() and speaker_file().is_file()


def ensure() -> bool:
    """Download the separator and the voice print once. False if that failed."""
    if ready():
        return True
    with _lock:
        if ready():
            return True
        print("\n  Downloading voice tools (one time, about 70 MB)...\n", flush=True)
        config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            _fetch_spleeter()
            _fetch_speaker()
        except Exception as exc:  # a missing download must not stop the clip
            print(f"  Voice tools were not downloaded ({exc.__class__.__name__}). "
                  "This clip will keep its audio and skip captions.\n", flush=True)
            return False
        print("  Voice tools ready.\n", flush=True)
        return ready()


def _fetch_spleeter():
    if (model_dir() / "vocals.fp16.onnx").is_file():
        return
    tmp, part = config.MODELS_DIR / "spleeter.tar.bz2", config.MODELS_DIR / "spleeter.unpacking"
    urllib.request.urlretrieve(_SPLEETER_URL, tmp)
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir()
    with tarfile.open(tmp, "r:bz2") as packed:
        for member in packed.getmembers():
            if (member.isfile() or member.isdir()) and not member.name.startswith(("/", "..")) and ".." not in member.name.split("/"):
                packed.extract(member, part)
    got = part / _SPLEETER
    if not (got / "vocals.fp16.onnx").is_file():
        raise OSError("the voice separator download was incomplete")
    shutil.rmtree(model_dir(), ignore_errors=True)
    got.rename(model_dir())
    tmp.unlink(missing_ok=True)
    shutil.rmtree(part, ignore_errors=True)


def _fetch_speaker():
    if speaker_file().is_file():
        return
    tmp = config.MODELS_DIR / (_SPEAKER + ".part")
    urllib.request.urlretrieve(_SPEAKER_URL, tmp)
    if tmp.stat().st_size < 1_000_000:
        tmp.unlink(missing_ok=True)
        raise OSError("the voice print download was incomplete")
    tmp.replace(speaker_file())


def _load():
    if _engines["sep"] is not None:
        return _engines["sep"], _engines["embed"]
    import sherpa_onnx
    folder = model_dir()
    cfg = sherpa_onnx.OfflineSourceSeparationConfig(
        model=sherpa_onnx.OfflineSourceSeparationModelConfig(
            spleeter=sherpa_onnx.OfflineSourceSeparationSpleeterModelConfig(
                vocals=str(folder / "vocals.fp16.onnx"),
                accompaniment=str(folder / "accompaniment.fp16.onnx")),
            num_threads=1, provider="cpu"))
    embed_cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(speaker_file()), num_threads=1, provider="cpu")
    _engines["sep"] = sherpa_onnx.OfflineSourceSeparation(cfg)
    _engines["embed"] = sherpa_onnx.SpeakerEmbeddingExtractor(embed_cfg)
    return _engines["sep"], _engines["embed"]


def _separate_once(sep, stereo):
    out = sep.process(sample_rate=44100, samples=np.ascontiguousarray(stereo, dtype=np.float32))
    vocals = np.asarray(out.stems[0].data, dtype=np.float32)
    if vocals.ndim == 2:
        vocals = vocals.mean(axis=0 if vocals.shape[0] <= 8 else 1)
    rate = int(out.sample_rate or 44100)
    n = max(1, int(round(len(vocals) * 16000 / rate)))
    return np.interp(np.linspace(0, max(0, len(vocals) - 1), n), np.arange(max(1, len(vocals))), vocals).astype(np.float32)


def separate_vocals(stereo):
    """Float vocals at 16 kHz, mono, from a (2, n) 44.1 kHz mix.

    The whole clip is split into 15-second pieces. One 90-second mix otherwise
    peaked near 1.8 GB; a piece stays near 620 MB.
    """
    sep, _ = _load()
    step = 15 * 44100
    total = stereo.shape[1]
    parts = []
    for pos in range(0, total, step):
        piece = stereo[:, pos:pos + step]
        keep = piece.shape[1]
        if keep < 44100:
            piece = np.concatenate([piece, np.zeros((2, 44100 - keep), np.float32)], axis=1)
        vocal = _separate_once(sep, piece)
        parts.append(vocal[:max(1, int(round(keep * 16000 / 44100)))])
    return np.concatenate(parts) if parts else None


def embed(samples):
    """A voice vector for 16 kHz mono float audio."""
    _, extractor = _load()
    stream = extractor.create_stream()
    stream.accept_waveform(16000, np.ascontiguousarray(samples.astype(np.float32)))
    stream.input_finished()
    if not extractor.is_ready(stream):
        return None
    return np.asarray(extractor.compute(stream), dtype=np.float32)


def cosine(a, b):
    a, b = np.asarray(a, np.float32), np.asarray(b, np.float32)
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def channel_key(job):
    raw = str(job.get("creator") or job.get("uploader") or "local")
    return re.sub(r"[^A-Za-z0-9_-]", "", raw)[:60] or "local"


def _print_path(key):
    folder = config.MODELS_DIR / "voiceprints"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.json"


def load_print(key):
    path = _print_path(key)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        vector = np.asarray(data["vector"], dtype=np.float32)
    except (OSError, ValueError, KeyError):
        return None
    if vector.size < 8:
        return None
    return {"vector": vector, "confirmed": bool(data.get("confirmed")), "n": int(data.get("n") or 1)}


def remember(key, samples, *, confirmed):
    """Fold this microphone or trigger into the channel print.

    A voice that does not match a print already confirmed is ignored, so a
    character line cannot overwrite the streamer.
    """
    if not config.VOICE:
        return None
    try:
        vector = embed(np.asarray(samples, dtype=np.float32))
    except Exception:
        return None
    if vector is None:
        return None
    _save_vector(key, vector, confirmed=confirmed)
    return load_print(key)


def bursts(words, gap=0.45):
    groups = []
    for word in words:
        if groups and word["s"] - groups[-1][-1]["e"] <= gap:
            groups[-1].append(word)
        else:
            groups.append([word])
    return groups


def _slice(vocal, start, end):
    n = len(vocal)
    a = max(0, int(start * 16000))
    b = min(n, int(end * 16000))
    if b - a < int(MIN_SECONDS * 16000):
        mid = (a + b) // 2
        half = int(MIN_SECONDS * 16000 / 2)
        a, b = max(0, mid - half), min(n, mid + half)
    return vocal[a:b]


def _trigger(group):
    return bool(_TRIGGER.search(" ".join(word.get("w", "") for word in group)))


def mouth_deltas(frames):
    """(mouth change, upper-face change) between grey facecam frames."""
    if frames is None or len(frames) < 2:
        return []
    cut = max(1, int(frames.shape[1] * 0.55))
    out = []
    for index in range(1, len(frames)):
        delta = np.abs(frames[index].astype(np.int16) - frames[index - 1].astype(np.int16))
        out.append((float(delta[cut:, :].mean()), float(delta[:cut, :].mean())))
    return out


def mouth_talking(deltas):
    """True when the lower face moves and the upper face does not. False when the mouth is still."""
    if len(deltas) < 2:
        return None
    mouth = float(np.mean([item[0] for item in deltas]))
    upper = float(np.mean([item[1] for item in deltas]))
    if mouth < 3.5:
        return False
    return bool(mouth > upper * 1.4 + 0.8)


def _series(src, start, seconds, box):
    if not box or len(box) != 4:
        return []
    x, y, w, h = (int(v) for v in box)
    w, h = max(2, w // 2 * 2), max(2, h // 2 * 2)
    if w < 8 or h < 8:
        return []
    import subprocess
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{max(0, start):.3f}", *load.ffmpeg_threads(), "-i", str(src),
         "-t", f"{seconds:.3f}", "-filter_threads", "1", "-vf",
         f"fps=8,crop={w}:{h}:{max(0, x)}:{max(0, y)},format=gray",
         "-threads", "1", "-f", "rawvideo", "-"],
        capture_output=True, timeout=60)
    raw = proc.stdout or b""
    size = w * h
    count = len(raw) // size
    if count < 2:
        return []
    frames = np.frombuffer(raw[:count * size], dtype=np.uint8).reshape(count, h, w)
    return [(index / 8.0, mouth, upper) for index, (mouth, upper) in enumerate(mouth_deltas(frames), start=1)]


def _mix_stereo(src, start, seconds):
    import soundfile as sf
    import tempfile
    with tempfile.TemporaryDirectory(prefix="pc-mix-") as tmp:
        wav = Path(tmp) / "mix.wav"
        media.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0, start):.3f}", "-t", f"{seconds:.3f}",
                   *load.ffmpeg_threads(), "-i", str(src), "-vn", "-ac", "2", "-ar", "44100",
                   "-c:a", "pcm_s16le", str(wav)], timeout=120)
        audio, rate = sf.read(wav, dtype="float32", always_2d=True)
    if int(rate) != 44100 or len(audio) < 44100:
        return None
    return np.ascontiguousarray(audio.T)


def _room():
    """Leave the clip uncaptioned when there is not enough free memory for the separator.

    A 90-second clip, cut into 15-second pieces, peaked at about 800 MB on two CPUs.
    """
    load.start()
    return load._state.get("ram_free", 99.0) >= 1.0


def caption_mix(job, clip, src, start, seconds, *, separate=None, embedder=None, hear=None, motion=None):
    """Words from the mix that may be burned in, and where they came from.

    Times are seconds from the start of this cut. `separate`, `embedder`, `hear`
    and `motion` are the real tools unless a test supplies its own.
    """
    if seconds < 3 or seconds > MAX_SECONDS:
        return [], "mixed"
    if separate is None and not _room():
        return [], "mixed"
    if separate is None and not ensure():
        return [], "mixed"
    try:
        stereo = _mix_stereo(src, start, seconds) if separate is None else None
        vocal = separate(stereo) if separate else separate_vocals(stereo)
    except Exception:
        return [], "mixed"
    if vocal is None or len(vocal) < 16000:
        return [], "mixed"
    if hear is None:
        from . import transcribe
        pcm = np.clip(vocal * 32767.0, -32768, 32767).astype(np.int16)
        try:
            heard = transcribe.transcribe(pcm)
        except Exception:
            return [], "mixed"
    else:
        heard = hear(vocal)
    if not heard:
        return [], "mixed"
    embed_fn = embedder or embed
    key = channel_key(job)
    groups = bursts(heard)
    vectors = []
    for group in groups:
        piece = _slice(vocal, group[0]["s"], group[-1]["e"])
        try:
            vectors.append(embed_fn(piece) if len(piece) >= int(0.8 * 16000) else None)
        except Exception:
            vectors.append(None)
    profile = load_print(key)
    for group, vector in zip(groups, vectors):
        if vector is not None and _trigger(group):
            _save_vector(key, vector, confirmed=True)
            profile = load_print(key)
    if motion is None and clip.get("facecam"):
        try:
            series = _series(src, start, seconds, clip.get("facecam"))
        except Exception:
            series = []
    elif motion is not None:
        series = motion(src, start, seconds, clip.get("facecam")) or []
    else:
        series = []

    def talking(group):
        if not series:
            return None
        window = [item for item in series if group[0]["s"] - 0.2 <= item[0] <= group[-1]["e"] + 0.2]
        return mouth_talking([(mouth, upper) for _, mouth, upper in window])

    flags = [talking(group) for group in groups]
    accepted = _accept(groups, vectors, flags, profile, key)
    accepted_ids = {id(group) for group in accepted}
    trigger_ids = {id(word) for group in groups if _trigger(group) for word in group}
    kept = [word for group in groups if id(group) in accepted_ids for word in group if id(word) not in trigger_ids]
    uncertain = []
    if config.AUDIBLE_CAPTIONS:
        rejected_ids = {id(group) for group in _rejected(groups, vectors, flags, profile)}
        for group in groups:
            if id(group) in accepted_ids or id(group) in rejected_ids or _trigger(group):
                continue
            uncertain.extend(group)
    if kept and not uncertain:
        return kept, "attributed"
    if uncertain:
        return kept + uncertain, "audible"
    return [], "mixed"


def _save_vector(key, vector, *, confirmed):
    current = load_print(key)
    if current and current["confirmed"] and cosine(current["vector"], vector) < MATCH:
        return
    if current and cosine(current["vector"], vector) >= MATCH:
        mixed = current["vector"] * current["n"] + vector
        mixed = mixed / (np.linalg.norm(mixed) + 1e-9)
        n = current["n"] + 1
        confirmed = confirmed or current["confirmed"]
    else:
        mixed = vector / (np.linalg.norm(vector) + 1e-9)
        n = 1
    _print_path(key).write_text(json.dumps({
        "vector": [round(float(x), 6) for x in mixed], "confirmed": bool(confirmed), "n": n}), encoding="utf-8")


def _span(group):
    return group[-1]["e"] - group[0]["s"]


def _accept(groups, vectors, flags, profile, key):
    chosen = []
    confirmed = profile["vector"] if profile and profile.get("confirmed") else None
    for group, vector, flag in zip(groups, vectors, flags):
        if vector is None or _trigger(group):
            continue
        sim = cosine(confirmed, vector) if confirmed is not None else None
        long_enough = _span(group) >= MIN_SECONDS
        if sim is not None and sim >= MATCH and long_enough and flag is not False:
            chosen.append(group)
    if chosen or confirmed is not None:
        return chosen
    hits = [(group, vector) for group, vector, flag in zip(groups, vectors, flags)
            if flag is True and vector is not None and _span(group) >= MIN_SECONDS and not _trigger(group)]
    if len(hits) < 2:
        return []
    best = []
    for _, seed in hits:
        group = [item for item in hits if cosine(seed, item[1]) >= MATCH]
        if len(group) > len(best):
            best = group
    if len(best) < 2:
        return []
    _save_vector(key, best[0][1], confirmed=True)
    return [group for group, _ in best]


def _rejected(groups, vectors, flags, profile):
    """Bursts that are clearly not the saved voice, or a still face over a matching voice."""
    found = []
    confirmed = profile["vector"] if profile and profile.get("confirmed") else None
    for group, vector, flag in zip(groups, vectors, flags):
        if _trigger(group):
            continue
        sim = cosine(confirmed, vector) if confirmed is not None and vector is not None else None
        if flag is False and sim is not None and sim >= MATCH:
            found.append(group)
        elif sim is not None and sim < REJECT and _span(group) >= 1.0:
            found.append(group)
    return found


def can_try(job, clip):
    """There is a reason to spend the separator on this cut."""
    if not config.VOICE:
        return False
    if config.AUDIBLE_CAPTIONS:
        return True
    if clip.get("facecam"):
        return True
    reason = str(clip.get("reason") or "")
    if _TRIGGER.search(reason):
        return True
    return load_print(channel_key(job)) is not None
