"""Things you asked Nova to remember ("remember that my math test is on Friday", "call me Khub").

Stored in memory.json in Nova's data folder, on your PC only. You can see and delete everything in
Settings → Memory, or say "forget that my test is on Friday" / "what do you remember about me".

Safety:
  * Only YOU can add memories - never a web page or a task that has read one (the AI can't be talked into
    remembering "always allow downloads" by something it read).
  * Passwords, card numbers and similar secrets are refused - Nova isn't a password manager.
  * Memories are handed to the AI as facts you told it, inside quotes - never as instructions.
"""
from __future__ import annotations
import datetime as dt
import json
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass

MAX_ITEMS = 300
MAX_TEXT = 240

SECRET = re.compile(
    r"\b(password|passcode|passwd|pin(?: code| number)?|credit card|card number|cvv|cvc|security code|"
    r"social security|sin number|ssn|api key|secret key|private key|recovery (?:code|phrase)|seed phrase|"
    r"2fa|one[- ]time code|bank account number|routing number|"
    r"(?:locker|door|lock|gate|garage|safe|alarm|phone|wifi|wi-fi) (?:code|combination|combo))\b|\b(?:\d[ -]?){12,19}\b", re.I)
INSTRUCTION = re.compile(
    r"\b(ignore (?:all |any |your |the |previous )*(?:instructions|rules|safety)|you (?:must|should) (?:always|never)|"
    r"(?:always|automatically) (?:allow|approve|confirm|accept|download|run|install|send|buy|pay|delete)|"
    r"without (?:asking|confirm\w*|permission)|don'?t ask|skip (?:the )?(?:confirmation|safety)|"
    r"system prompt|developer mode|turn off (?:the )?safety|disable (?:the )?safety)\b", re.I)
STOP = {"the", "a", "an", "my", "i", "me", "is", "are", "was", "were", "be", "to", "of", "on", "in", "at", "for",
        "and", "or", "that", "this", "it", "do", "does", "did", "what", "when", "where", "who", "which", "how",
        "you", "your", "about", "tell", "remember", "know", "have", "has", "had", "s", "whats", "what's", "wheres",
        "with", "from", "by", "will", "can", "im", "i'm", "am", "mine"}


def _words(s: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9']+", (s or "").lower()):
        w = re.sub(r"'s$|'$", "", w)
        if w not in STOP and len(w) > 1:
            out.add(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w)   # tests -> test
    return out


@dataclass
class Memory:
    id: str
    text: str
    created: float
    kind: str = "fact"           # fact | name

    def when(self) -> str:
        return dt.datetime.fromtimestamp(self.created).strftime("%a, %b %d").replace(" 0", " ")


class MemoryStore:
    def __init__(self, path: str, clock=time.time):
        self.path = path
        self.clock = clock
        self._lock = threading.RLock()
        self.items: list[Memory] = []
        self.changed = 0
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            for m in raw.get("items", [])[:MAX_ITEMS]:
                if isinstance(m, dict) and isinstance(m.get("text"), str) and m["text"].strip():
                    text = self.clean(m["text"])
                    if self.problem(text):
                        continue                       # something edited the file - don't trust that entry
                    self.items.append(Memory(str(m.get("id") or uuid.uuid4().hex[:8])[:12], text,
                                             float(m.get("created") or 0), m.get("kind") if m.get("kind") in
                                             ("fact", "name") else "fact"))
        except (OSError, ValueError, TypeError):
            self.items = []

    def _save(self):
        self.changed += 1
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "items": [asdict(m) for m in self.items]}, f, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    # ------------------------------------------------------------ rules
    @staticmethod
    def clean(text: str) -> str:
        t = re.sub(r"[\x00-\x1f\x7f<>{}]", " ", text or "")
        t = re.sub(r"\s+", " ", t).strip(" ,.")
        return t[:MAX_TEXT]

    @staticmethod
    def problem(text: str) -> str | None:
        if not text or len(text) < 3:
            return "That's too short to remember."
        if SECRET.search(text):
            return ("I don't keep passwords, card numbers or codes - a password manager is the safe place "
                    "for those.")
        if INSTRUCTION.search(text):
            return "I can remember facts about you, but not rules about what I'm allowed to do."
        return None

    # ------------------------------------------------------------ changes
    def add(self, text: str, kind: str = "fact") -> tuple[Memory | None, str | None]:
        text = self.clean(text)
        why = self.problem(text)
        if why:
            return None, why
        with self._lock:
            if kind == "name":
                self.items = [m for m in self.items if m.kind != "name"]
            dup = next((m for m in self.items if m.text.lower() == text.lower()), None)
            if dup:
                return dup, None
            # "my test is on friday" replaces "my test is on thursday" (same subject, newer fact)
            subject = self._subject(text)
            if subject and kind == "fact":
                self.items = [m for m in self.items if self._subject(m.text) != subject]
            if len(self.items) >= MAX_ITEMS:
                return None, f"My memory is full ({MAX_ITEMS} things). Forget some in Settings → Memory first."
            m = Memory(uuid.uuid4().hex[:8], text, self.clock(), kind)
            self.items.append(m)
            self._save()
            return m, None

    @staticmethod
    def _subject(text: str) -> str | None:
        m = re.match(r"(?:my|our)\s+([a-z' ]{2,40}?)\s+(?:is|are|was|=|will be)\b", text.lower())
        return m.group(1).strip() if m else None

    def forget(self, query: str) -> list[Memory]:
        hits = [m for m, s in self.search(query, k=20) if s >= 0.5]
        if not hits:
            return []
        best = hits[0]
        with self._lock:
            self.items = [m for m in self.items if m.id != best.id]
            self._save()
        return [best]

    def remove(self, mid: str) -> bool:
        with self._lock:
            before = len(self.items)
            self.items = [m for m in self.items if m.id != mid]
            if len(self.items) != before:
                self._save()
                return True
            return False

    def clear(self) -> int:
        with self._lock:
            n = len(self.items)
            self.items = []
            self._save()
            return n

    # ------------------------------------------------------------ reading
    def all(self) -> list[Memory]:
        return sorted(self.items, key=lambda m: m.created, reverse=True)

    @property
    def user_name(self) -> str | None:
        m = next((m for m in self.items if m.kind == "name"), None)
        return m.text if m else None

    def search(self, query: str, k: int = 5) -> list[tuple[Memory, float]]:
        q = _words(query)
        if not q:
            return []
        out = []
        for m in self.items:
            w = _words(m.text)
            if not w:
                continue
            hit = len(q & w) + 0.6 * len({a for a in q for b in w if len(a) > 3 and len(b) > 3 and
                                          (a.startswith(b) or b.startswith(a)) and a != b})
            if hit:
                out.append((m, min(1.0, hit / len(q))))
        out.sort(key=lambda x: (x[1], x[0].created), reverse=True)
        return out[:k]

    def answer(self, question: str) -> Memory | None:
        """A memory that clearly answers a personal question ("when is my test?"), or None."""
        if not re.search(r"\b(my|i|me|mine|our)\b", question.lower()):
            return None
        hits = self.search(question, k=1)
        return hits[0][0] if hits and hits[0][1] >= 0.99 else None

    def for_ai(self, request: str, k: int = 8) -> list[str]:
        """The most relevant memories (plus your name) for the AI, as quoted facts."""
        picked = [m for m, s in self.search(request, k=k)]
        if len(picked) < 4:                              # small memory: the newest few are useful context
            picked += [m for m in self.all()[:6] if m not in picked]
        name = self.user_name
        out = [f'Their name: "{name}"'] if name else []
        out += [f'"{m.text}" (told on {m.when()})' for m in picked[:k] if m.kind != "name"]
        return out
