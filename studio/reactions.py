"""What kind of reaction a chat line is, decided on this machine.

The line is read once and dropped. What stays is a short label (laugh, hype, shock, clip) or, for a
short repeated line that is not in the list, an 8-character hash. The words themselves are not
returned, not stored and not written to a log. No model and no network are used.

A burst is measured against the channel's own recent level, not against a fixed crowd size. A chat
that is always full of the same emote therefore does not stay triggered. One person repeating a
line counts once.
"""
import hashlib
import re

# Labels a person can read on the live card and on a candidate. They are the only text we keep.
LABELS = {
    "clip": "Chat-Clip",
    "laugh": "Chat-Lachen",
    "hype": "Chat-Hype",
    "shock": "Chat-Schock",
    "wave": "Chat-Welle",
}
KINDS = ("clip", "laugh", "hype", "shock")
# How many different people in the last few seconds are enough when the channel has been quiet.
# Clip requests are the stronger sign, so two people are enough. The others need three, so one
# person (or one account with no id) cannot open a clip by itself.
FLOOR = {"clip": 2, "laugh": 3, "hype": 3, "shock": 3, "wave": 3}
WINDOW = 8
# A person id never looks like this. Every message with no id shares it, so they count as one person.
ANON = "*"
MAX_PEOPLE = 32
MAX_KEYS = 24

_WAVE_KEY = re.compile(r"[0-9a-f]{8}")
_CLIP = re.compile(
    r"(?:^|[^a-z0-9])(?:"
    r"clips?\s*(?:it|that|this|pls|please|das|bitte)"
    r"|clip(?:it|that|this)"
    r"|clippt(?:\s*(?:das|mal))?"
    r"|schneid(?:e|et)?\s+(?:das|den|es|mal)"
    r"|bitte\s+clip(?:pen)?"
    r"|clippen"
    r")(?:[^a-z0-9]|$)"
)
_LAUGH = frozenset({
    "kekw", "lul", "lulw", "lule", "omegalul", "lmao", "lmfao", "lol", "rofl", "roflmao",
    "xd", "xdd", "xddd", "haha", "hahaha", "hahahaha", "hehe", "hehehe", "hihi", "jaja",
    "jajaja", "kkk", "kkkk", "icant",
})
_HYPE = frozenset({
    "w", "ww", "www", "wwww", "pog", "pogchamp", "pogu", "poggers", "poggies", "letsgo",
    "letsgoo", "letsgooo", "insane", "sheesh", "fire", "goat", "clutch", "cracked", "hype",
    "hyped", "ez", "gg", "ggez", "krass", "geil", "hammer", "wahnsinn", "stark", "mega",
    "sauber", "wild", "f",
})
_SHOCK = frozenset({
    "huh", "huhh", "wtf", "bruh", "oof", "omg", "scared", "hae", "haeh", "huch", "was",
    "wat", "nein", "nooo", "noooo", "wait", "what", "bittewas",
})
_PHRASE = {
    "lets go": "hype", "lets goo": "hype", "lets gooo": "hype",
    "holy shit": "shock", "oh nein": "shock", "no way": "shock", "wie bitte": "shock",
    "oh no": "shock", "im dead": "laugh", "i am dead": "laugh", "ich sterbe": "laugh",
}
_STOP = frozenset({
    "hi", "hey", "hello", "hallo", "moin", "ok", "okay", "k", "kk", "thanks", "thank you",
    "ty", "thx", "yes", "ja", "yo", "sup", "follow", "sub", "subscribe", "danke", "pls",
    "please", "late", "bye", "gn", "wp", "na", "servus", "tschau", "good", "night",
})
_EMOJI = {
    "😂": "laugh", "🤣": "laugh", "😆": "laugh", "💀": "laugh", "😭": "laugh",
    "🔥": "hype", "💯": "hype", "👏": "hype", "🙌": "hype",
    "😱": "shock", "🤯": "shock", "😨": "shock",
}
_LAUGH_WORD = re.compile(r"(?:ha){2,}h?a?|(?:he){2,}|(?:hi){2,}|(?:ja){2,}|x+d+|lol+|kekw+|lul+|k{3,}")
_HYPE_WORD = re.compile(r"w{1,8}|letsgo+|pog(?:champ|u|gers|gies|ger)?")
_SHOCK_WORD = re.compile(r"no{3,}|a{4,}|o{4,}")


def keep_mark(reaction):
    """A mark is safe to count only when it is one of the labels or an 8-character hash.

    Anything else, including the original line, is thrown away."""
    if not isinstance(reaction, tuple) or len(reaction) != 2:
        return "", ""
    kind, wave = reaction
    if kind not in KINDS:
        kind = ""
    if not isinstance(wave, str) or not _WAVE_KEY.fullmatch(wave):
        wave = ""
    return kind, wave


def classify(text):
    """(kind, wave hash). Both are empty when the line is ordinary chat.

    `kind` is laugh, hype, shock or clip. `wave` is set only for a short line that is not already
    one of those, so a room pasting the same custom emote can still be seen."""
    if not isinstance(text, str) or not text:
        return "", ""
    raw = text.replace("\u200b", "").replace("\ufeff", "")[:120]
    folded = raw.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    folded = folded.replace("'", "").replace("\u2019", "").replace("\u2018", "")
    folded = re.sub(r"https?://\S+", " ", folded)
    folded = re.sub(r"\s+", " ", folded).strip()
    if not folded and not any(ch in _EMOJI for ch in raw):
        return "", ""
    if folded and _CLIP.search(folded) and len(folded) <= 60:
        return "clip", ""
    compact = re.sub(r"\s", "", folded)
    if re.fullmatch(r"\?{2,}", compact) or (re.fullmatch(r"[?!]{2,}", compact) and compact.count("?") >= 2):
        return "shock", ""
    if re.fullmatch(r"!{2,}", compact):
        return "hype", ""
    spoken = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", "", folded)).strip()
    phrase = _PHRASE.get(spoken)
    if phrase:
        return phrase, ""
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", folded) if tok]
    kinds = [_token_kind(tok) for tok in tokens]
    if tokens and all(kinds) and len(set(kinds)) == 1:
        return kinds[0], ""
    emoji_kinds = []
    for ch in raw:
        kind = _EMOJI.get(ch)
        if kind:
            emoji_kinds.append(kind)
    if not tokens and emoji_kinds and len(set(emoji_kinds)) == 1:
        return emoji_kinds[0], ""
    return "", _wave_key(spoken or folded, tokens)


def _token_kind(token):
    if token in _LAUGH or _LAUGH_WORD.fullmatch(token):
        return "laugh"
    if token in _HYPE or _HYPE_WORD.fullmatch(token):
        return "hype"
    if token in _SHOCK or _SHOCK_WORD.fullmatch(token):
        return "shock"
    return ""


def _wave_key(folded, tokens):
    """Hash of a short chant. The chant itself is not kept. Ordinary greetings are ignored."""
    if not folded or len(folded) > 24 or folded in _STOP:
        return ""
    if len(tokens) == 1 and 3 <= len(tokens[0]) <= 24 and tokens[0] not in _STOP and not tokens[0].isdigit():
        chosen = tokens[0]
    elif 2 <= len(tokens) <= 4 and len(set(tokens)) == 1 and 2 <= len(tokens[0]) <= 16 and tokens[0] not in _STOP:
        chosen = tokens[0]
    else:
        return ""
    return hashlib.sha256(chosen.encode("utf-8")).hexdigest()[:8]


def window_count(buckets, start, end, key):
    """How many different people sent this kind of reaction between the two seconds.

    The same person in several of those seconds counts once."""
    people = set()
    for second in range(start, end):
        people.update(buckets.get(second, {}).get(key, ()))
    return len(people)


def wave_count(buckets, start, end):
    """The largest group that pasted one identical short line in the window."""
    grouped = {}
    for second in range(start, end):
        for key, people in buckets.get(second, {}).items():
            grouped.setdefault(key, set()).update(people)
    return max((len(found) for found in grouped.values()), default=0)


def mean_windows(buckets, start, end, measure, width=WINDOW):
    """Average size of the non-overlapping windows that end where the recent window begins."""
    total = 0.0
    count = 0
    cursor = end
    while cursor - width >= start:
        cursor -= width
        total += measure(buckets, cursor, cursor + width)
        count += 1
    return total / count if count else 0.0


# How far back the live watcher looks, and how a busy second is compared with the minutes before it.
# A VOD uses these same numbers against that video's own chat, not a second formula.
LOOKBACK = 190
RATE_FLOOR = 1.5


def jump_fraction(raw, default=0.6):
    """How much busier than the recent average counts as a jump. 0.6 means 60 percent.

    `raw` is the creator setting in percent. A missing or unusable value keeps `default`.
    Saved values sit between 20 and 300; the same bounds apply here."""
    if raw is None or raw == "":
        return default
    try:
        pct = float(raw) / 100.0
    except (TypeError, ValueError):
        return default
    if pct != pct:  # NaN
        return default
    return min(3.0, max(0.20, pct))


def rate_levels(series):
    """(baseline, recent) people or messages per second.

    The last 10 seconds stay out of the baseline. The last 8 seconds are the burst.
    `series` is oldest first and ends at the current second. Empty means there is no chat."""
    if not series:
        return None, None
    base = sum(series[:-10]) / max(1, len(series) - 10)
    now = sum(series[-8:]) / 8
    return base, now


def rate_line(series, pct):
    """The chat-rate reason, or nothing. Same comparison the live watcher uses."""
    base, now = rate_levels(series)
    if base is None or now is None:
        return ""
    try:
        bar = max(RATE_FLOOR, float(base) * (1 + float(pct)))
    except (TypeError, ValueError):
        return ""
    if bar != bar or now < bar:  # NaN, or not a jump
        return ""
    return f"chat +{round((now / max(base, 0.01) - 1) * 100)}%"


def reaction_lines(react, waves, n, pct, *, enabled=True, origin=0):
    """Labels for a reaction burst that stands out from the recent baseline.

    `origin` is the first second that belongs to this recording. Seconds before it are not
    part of the baseline, so a replay that starts mid-video is not compared with empty time.
    Nothing here is the text of a message."""
    if not enabled:
        return []
    start = max(int(origin), n - LOOKBACK)
    now = n - WINDOW
    lines = []
    for kind in KINDS:
        current = window_count(react, now, n, kind)
        baseline = mean_windows(
            react, start, now, lambda buckets, a, b, kind=kind: window_count(buckets, a, b, kind))
        if above_baseline(current, baseline, pct, FLOOR[kind]):
            lines.append(reason(kind, current, baseline))
    current = wave_count(waves, now, n)
    baseline = mean_windows(waves, start, now, wave_count)
    if above_baseline(current, baseline, pct, FLOOR["wave"]):
        lines.append(reason("wave", current, baseline))
    return lines


_RATE_PART = re.compile(r"chat \+\d{1,6}%")
_PERCENT = re.compile(r"\+\d{1,6}%")


def _known_part(part):
    if _RATE_PART.fullmatch(part):
        return True
    for name in LABELS.values():
        if part == name:
            return True
        prefix = name + " "
        if part.startswith(prefix) and _PERCENT.fullmatch(part[len(prefix):]):
            return True
    return False


def safe_why(why):
    """Keep only a rate line and the known reaction labels. Anything else, including a message, is dropped."""
    if not isinstance(why, str) or not why:
        return ""
    kept = []
    for part in why.split(","):
        part = " ".join(part.split())
        if part and part not in kept and _known_part(part):
            kept.append(part)
    return ", ".join(kept)


def spikes(counts, react, waves, pct, *, gap=60, enabled=True, begin=0, until=None):
    """Moments where this recording's own chat jumps, using the live watcher's windows.

    `counts` maps a second to how many different people spoke, or to messages when no id exists.
    A moment is at least `gap` seconds after the previous one. The list is short: one entry per
    moment, with a reason and no message text. The scan stops just after the last counted second.
    """
    counts = counts or {}
    react = react or {}
    waves = waves or {}
    last_event = 0
    for bucket in (counts, react, waves):
        if bucket:
            last_event = max(last_event, max(bucket))
    try:
        origin = max(0, int(begin))
    except (TypeError, ValueError):
        origin = 0
    end = last_event + 1
    if until:
        try:
            end = min(end, int(until) + 1)
        except (TypeError, ValueError):
            pass
    if end < origin + 60:
        return []
    try:
        pct = float(pct)
    except (TypeError, ValueError):
        pct = 0.6
    if pct != pct:
        pct = 0.6
    found = []
    previous = -10 ** 9
    for n in range(origin + 60, end + 1):
        if n - previous < gap:
            continue
        # A quiet stretch cannot be a jump. Skip it instead of walking the whole baseline again.
        if not any(counts.get(t) or react.get(t) or waves.get(t) for t in range(max(origin, n - WINDOW), n)):
            continue
        lo = max(origin, n - LOOKBACK)
        series = [counts.get(t, 0) for t in range(lo, n)]
        why = []
        rate = rate_line(series, pct)
        if rate:
            why.append(rate)
        why.extend(reaction_lines(react, waves, n, pct, enabled=enabled, origin=origin))
        if why:
            found.append({
                "t": float(n - 3),
                "start": float(max(origin, n - WINDOW)),
                "end": float(n),
                "why": ", ".join(why),
            })
            previous = n
    return found


def above_baseline(current, baseline, pct, floor):
    """True when this window jumps above the channel's own recent level.

    Below `floor` people it is never a jump. Above that, a channel that already reacts this much
    has to clear the creator's usual percentage as well, so a steady emote chat does not keep firing."""
    if current < floor:
        return False
    try:
        bar = float(baseline) * (1 + float(pct))
    except (TypeError, ValueError):
        return False
    if bar != bar:  # NaN
        return False
    return current >= max(float(floor), bar)


def reason(kind, current, baseline):
    """The short label shown to a person. A percentage is added only when the channel already had some."""
    name = LABELS[kind]
    if baseline >= 1 and current >= baseline:
        return f"{name} +{round((current / baseline - 1) * 100)}%"
    return name
