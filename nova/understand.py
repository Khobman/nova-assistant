"""Forgiving name matching, so speech-to-text slips still work.

"you tube" -> youtube, "google class room" -> google classroom,
"photoshop" -> Adobe Photoshop 2026, "spotifi" -> spotify.

Scores are 0..1. Exact matches win; then the same letters ignoring spaces;
then the name's important words; then close spellings. Anything below the
threshold is "not sure", and Nova asks or hands it to the AI instead of
guessing.
"""
from __future__ import annotations
import difflib
import re
from dataclasses import dataclass

THRESHOLD = 0.80
STOP = {"the", "app", "application", "program", "website", "site", "page", "my", "a", "an", "for", "me",
        "please", "windows", "microsoft", "for windows", "desktop"}
# Speech-to-text often splits or swaps these.
VOICE_FIXES = [
    (r"\byou ?tube\b", "youtube"), (r"\bg ?mail\b", "gmail"), (r"\bspot ?if(?:y| i| ie)\b", "spotify"),
    (r"\bclass ?room\b", "classroom"), (r"\bdis ?cord\b", "discord"), (r"\bnet ?flix\b", "netflix"),
    (r"\bwiki ?pedia\b", "wikipedia"), (r"\bphoto ?shop\b", "photoshop"), (r"\bmine ?craft\b", "minecraft"),
    (r"\bro ?blocks?\b", "roblox"), (r"\btwitch\.?tv\b", "twitch"), (r"\bchat ?gpt\b", "chatgpt"),
    (r"\bgoogle docs?\b", "google docs"), (r"\bdot com\b", ".com"), (r"\bv s code\b", "vs code"),
]


# Common nicknames -> the name apps really use.
NICKNAMES = {"vs code": "visual studio code", "vscode": "visual studio code", "calc": "calculator",
             "ps": "photoshop", "file explorer": "file explorer", "explorer": "file explorer",
             "ms word": "word", "ms excel": "excel", "powerpoint": "powerpoint", "ppt": "powerpoint",
             "the store": "microsoft store", "app store": "microsoft store", "snipping": "snipping tool",
             "yt": "youtube", "insta": "instagram", "ig": "instagram", "lunar": "lunar client"}


def norm(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^\w\s.+'-]", " ", s)
    s = re.sub(r"[.'-](?=\s|$)", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9+]", "", norm(s))


def voice_fix(text: str) -> str:
    t = text
    for pat, rep in VOICE_FIXES:
        t = re.sub(pat, rep, t, flags=re.I)
    return t


_PHON = [("tch", "ch"), ("sch", "sk"), ("ph", "f"), ("ck", "k"), ("gh", "g"), ("dg", "j"), ("wh", "w"),
         ("wr", "r"), ("kn", "n"), ("sh", "x"), ("ch", "x"), ("th", "0"), ("ce", "se"), ("ci", "si"), ("cy", "sy"),
         ("c", "k"), ("q", "k"), ("x", "ks"), ("z", "s"), ("v", "f"), ("ie", "y"), ("ee", "y")]


def phonetic(word: str) -> str:
    """A rough 'sounds like' key: Billie Eilish ~ billy eyelash, Kanye ~ Konya, Lunar Klient ~ Lunar Client."""
    w = re.sub(r"[^a-z]", "", (word or "").lower())
    if not w:
        return ""
    for a, b in _PHON:
        w = w.replace(a, b)
    first, rest = w[0], w[1:]
    rest = re.sub(r"[aeiouyhw]", "", rest)
    first = "a" if first in "aeiouy" else first
    out = first + rest
    return re.sub(r"(.)\1+", r"\1", out)


def phonetic_phrase(s: str) -> str:
    return " ".join(phonetic(w) for w in norm(s).split() if w)


def _words(s: str) -> list[str]:
    return [w for w in norm(s).split() if w not in STOP]


def _version(name: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", name)[:3])


def score(phrase: str, name: str) -> float:
    p, n = norm(phrase), norm(name)
    p = NICKNAMES.get(p, p)
    if not p or not n:
        return 0.0
    if p == n:
        return 1.0
    ps, ns = squash(p), squash(n)
    if ps == ns:
        return 0.97
    pw, nw = _words(p), _words(n)
    if pw and nw:
        if pw == nw:
            return 0.95
        # "photoshop" -> "adobe photoshop 2026"; "classroom" -> "google classroom"
        core = [w for w in nw if not w.isdigit() and not re.fullmatch(r"\(?\d+-?bit\)?|x64|x86|v?\d+(\.\d+)*", w)]
        if set(pw) <= set(core) and len(pw) >= max(1, len(core) - 2):
            return 0.9 if len(pw) == len(core) else 0.86
        if "".join(pw) == "".join(core):
            return 0.93
    pk, nk = phonetic_phrase(p), phonetic_phrase(n)
    if len(ps) >= 4 and pk and pk == nk:
        return 0.88
    if len(ps) >= 5 and pk and pk.replace(" ", "") == nk.replace(" ", "") and len(pk.replace(" ", "")) >= 4:
        return 0.86                                     # "net flicks" -> "netflix"                                     # sounds the same: "lunar klient" -> "lunar client"
    r = difflib.SequenceMatcher(None, ps, ns).ratio()
    if len(ps) >= 4 and (ns.startswith(ps) or ps.startswith(ns)) and min(len(ps), len(ns)) / max(len(ps), len(ns)) > 0.6:
        r = max(r, 0.84)
    return r * 0.95


@dataclass
class Match:
    key: str
    kind: str          # "site" | "app" | "start" | "service"
    score: float
    label: str
    alternatives: list[str] | None = None    # set when it's a toss-up (e.g. Roblox Player / Roblox Studio)

    @property
    def ambiguous(self) -> bool:
        return bool(self.alternatives)


def _base(label: str) -> str:
    return re.sub(r"[\d()]+|\b(x64|x86|bit)\b", "", norm(label)).strip()


def best(phrase: str, candidates: list[tuple[str, str, list[str]]], threshold: float = THRESHOLD) -> Match | None:
    """candidates: (key, kind, [names/aliases]). Returns the best match above threshold."""
    found: list[tuple[float, tuple, int, Match]] = []
    for order, (key, kind, names) in enumerate(candidates):
        s = max((score(phrase, n) for n in names if n), default=0.0)
        if s >= threshold:
            # ties: higher score, then newer version ("Photoshop 2026" over 2025), then list order
            found.append((s, _version(names[0]), -order, Match(key, kind, s, names[0])))
    if not found:
        return None
    found.sort(key=lambda x: (round(x[0], 2), x[1], x[2]), reverse=True)
    top = found[0][3]
    # Different apps that fit equally well -> don't guess, let Nova ask.
    rivals = [m.label for s, _, _, m in found[1:]
              if s >= top.score - 0.015 and _base(m.label) != _base(top.label)
              and squash(m.label) != squash(top.label)]
    if rivals:
        top.alternatives = [top.label] + list(dict.fromkeys(rivals))[:3]
    return top


def suggestions(phrase: str, candidates: list[tuple[str, str, list[str]]], n: int = 3) -> list[str]:
    scored = sorted(((max((score(phrase, x) for x in names if x), default=0), names[0])
                     for _, _, names in candidates), reverse=True)
    return [label for s, label in scored[:n] if s >= 0.55]
