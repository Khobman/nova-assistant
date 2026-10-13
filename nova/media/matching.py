"""Choosing the right result: "god's plan drake" vs "God's Plan by Rockabye Baby!" vs "God's Plan by Drake".

Scores combine how many of your words appear in the result (spelling- and sound-tolerant), whether the
artist/channel you named matches, and the site's own ranking as a tie-breaker. Ordinals ("the second
one") pick by position instead.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

from ..understand import phonetic, squash

ORDINALS = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "third": 3, "3rd": 3, "three": 3,
            "fourth": 4, "4th": 4, "four": 4, "fifth": 5, "5th": 5, "five": 5, "sixth": 6, "6th": 6, "six": 6,
            "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "last": -1, "top": 1}
FILLER = {"the", "a", "an", "song", "track", "video", "by", "from", "on", "of", "please", "music", "official",
          "audio", "lyrics", "lyric", "feat", "ft", "featuring", "and", "&", "with", "one", "about", "called"}


@dataclass
class Item:
    label: str                  # what you'd read: "God's Plan by Drake"
    title: str = ""
    by: str = ""                # artist / channel / owner
    kind: str = ""              # song, artist, playlist, album, video, show...
    rank: int = 0               # position on the page (0 = first)
    ref: object = None          # whatever is needed to click it
    extra: dict = field(default_factory=dict)


def words(s: str) -> list[str]:
    s = re.sub(r"[’']", "", (s or "").lower())
    return [w for w in re.findall(r"[a-z0-9]+", s) if w not in FILLER]


def _word_match(w: str, pool: list[str]) -> float:
    if w in pool:
        return 1.0
    if any(squash(w) == squash(p) for p in pool):
        return 1.0
    pw = phonetic(w)
    best = 0.0
    for p in pool:
        if len(w) >= 4 and (p.startswith(w) or w.startswith(p)) and min(len(p), len(w)) >= 4:
            best = max(best, 0.85)
        if pw and pw == phonetic(p):
            best = max(best, 0.8)
    return best


def similarity(query: str, item: Item) -> float:
    q = words(query)
    if not q:
        return 0.0
    pool = words(item.label + " " + item.title + " " + item.by)
    hits = sum(_word_match(w, pool) for w in q) / len(q)
    # penalise results with lots of extra words (covers, remixes, "lullaby renditions" ...)
    extra = max(0, len(set(words(item.title or item.label))) - len(q))
    return hits - min(0.15, 0.03 * extra)


def ordinal(text: str) -> int | None:
    m = re.search(r"\b(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|6th|seventh|eighth|ninth|tenth|last|top)\b",
                  (text or "").lower())
    return ORDINALS[m.group(1)] if m else None


def choose(query: str, items: list[Item], by: str = "", min_score: float = 0.5) -> tuple[Item | None, float]:
    """Best item for the request, or (None, score) if nothing is a decent match."""
    if not items:
        return None, 0.0
    n = ordinal(query)
    rest = re.sub(r"\b(the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|6th|seventh|eighth|ninth|"
                  r"tenth|last|top)\b(\s+(one|video|result|song|item|option))?", "", query.lower()).strip()
    if n is not None and len(words(rest)) == 0:
        idx = n - 1 if n > 0 else len(items) - 1
        return (items[idx], 1.0) if 0 <= idx < len(items) else (None, 0.0)
    scored = []
    for it in items:
        s = similarity(rest or query, it)
        if by:
            s += 0.25 * (sum(_word_match(w, words(it.by + " " + it.label)) for w in words(by)) / max(1, len(words(by)))) - 0.1
        if words(it.title or it.label) == words(rest or query):
            s += 0.1                                 # exactly what was asked for ("Taylor Swift" the artist)
        s -= 0.01 * it.rank                          # the site's own ranking breaks ties
        scored.append((s, -it.rank, it))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    best_s, _, best = scored[0]
    return (best, best_s) if best_s >= min_score else (None, best_s)


def split_by(query: str) -> tuple[str, str]:
    """'gods plan by drake' -> ('gods plan', 'drake')."""
    m = re.match(r"(.+?)\s+(?:by|from)\s+(.+)$", (query or "").strip(), re.I)
    return (m.group(1), m.group(2)) if m else (query, "")
