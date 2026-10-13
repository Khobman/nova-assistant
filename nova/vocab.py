"""Your personal vocabulary: names Nova has learned, and corrections for words it mishears.

  * Names (songs, artists, shows, apps you've used) are given to Whisper as hints, so it spells them
    right next time ("Billie Eilish", not "billy eyelash").
  * Corrections ("spot fun" -> "spotify") fix what Whisper heard before Nova acts on it. You teach them
    by saying "I meant ..." after a mistake, or "when I say X I mean Y".

Safety: this is only text swapped for text. A correction can never introduce a risky word (delete, send,
buy, install, password ...) that you didn't actually say, entries are short and limited in number, and the
file is plain data - nothing in it can run. Risky actions still need your OK or click as always.
"""
from __future__ import annotations
import difflib
import json
import os
import re
import threading

MAX_NAMES = 120
MAX_CORRECTIONS = 200
MAX_LEN = 60
RISKY = re.compile(r"\b(delete|remove|erase|trash|wipe|send|post|publish|buy|pay|purchase|order|install|uninstall|"
                   r"move|rename|transfer|format|shutdown|restart|password|unlock|sign in|log ?in|run|execute|"
                   r"command|powershell|cmd)\b", re.I)
SAFE_TEXT = re.compile(r"^[\w .,'&+!?-]{1,60}$")


class Vocabulary:
    def __init__(self, path: str | None):
        self.path = path
        self.names: list[str] = []
        self.corrections: dict[str, str] = {}
        self._lock = threading.Lock()
        self.load()

    # ------------------------------------------------------------ storage
    def load(self) -> None:
        if not self.path or not os.path.isfile(self.path):
            return
        try:
            if os.path.getsize(self.path) > 128_000:
                return
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        names = data.get("names", []) if isinstance(data, dict) else []
        self.names = [n for n in names if isinstance(n, str) and SAFE_TEXT.fullmatch(n)][:MAX_NAMES]
        corr = data.get("corrections", {}) if isinstance(data, dict) else {}
        for k, v in list(corr.items())[:MAX_CORRECTIONS] if isinstance(corr, dict) else []:
            if isinstance(k, str) and isinstance(v, str) and self._allowed(k, v) is None:
                self.corrections[k.lower()] = v

    def save(self) -> None:
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"names": self.names, "corrections": self.corrections}, f, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    # ------------------------------------------------------------ names
    def add_names(self, *names: str) -> None:
        with self._lock:
            changed = False
            for n in names:
                n = re.sub(r"\s+", " ", (n or "").strip(" .“”\"'"))
                n = re.sub(r"\s*[(\[].*$", "", n)                 # drop "(feat. ...)", "[Official Video]"
                if not n or len(n) > MAX_LEN or not SAFE_TEXT.fullmatch(n) or len(n) < 2:
                    continue
                self.names = [x for x in self.names if x.lower() != n.lower()]
                self.names.insert(0, n)
                changed = True
            del self.names[MAX_NAMES:]
        if changed:
            self.save()

    # ------------------------------------------------------------ corrections
    @staticmethod
    def _allowed(heard: str, meant: str) -> str | None:
        heard, meant = heard.strip(), meant.strip()
        if not heard or not meant:
            return "That's empty."
        if len(heard) > MAX_LEN or len(meant) > MAX_LEN:
            return "That's too long to remember as a correction."
        if not SAFE_TEXT.fullmatch(heard) or not SAFE_TEXT.fullmatch(meant):
            return "Corrections can only use letters, numbers and simple punctuation."
        new_risky = {w.lower() for w in RISKY.findall(meant)} - {w.lower() for w in RISKY.findall(heard)}
        if new_risky:
            return f"For safety, a correction can't add words like “{sorted(new_risky)[0]}”."
        if heard.lower() == meant.lower():
            return "Those are the same."
        return None

    def add_correction(self, heard: str, meant: str) -> str | None:
        """Returns an error message, or None if it was learned."""
        why = self._allowed(heard, meant)
        if why:
            return why
        with self._lock:
            self.corrections[heard.strip().lower()] = meant.strip()
            while len(self.corrections) > MAX_CORRECTIONS:
                self.corrections.pop(next(iter(self.corrections)))
        self.save()
        return None

    def learn_from_retry(self, heard: str, meant: str) -> list[tuple[str, str]]:
        """You said 'I meant X' after Nova misheard: remember the words that differ."""
        hw = re.findall(r"[\w'+&-]+", heard.lower())
        mw = re.findall(r"[\w'+&-]+", meant)
        learned = []
        sm = difflib.SequenceMatcher(None, hw, [w.lower() for w in mw])
        for op, a1, a2, b1, b2 in sm.get_opcodes():
            if op != "replace" or (a2 - a1) > 4 or (b2 - b1) > 4:
                continue
            h, m = " ".join(hw[a1:a2]), " ".join(mw[b1:b2])
            if len(h) >= 3 and self.add_correction(h, m) is None:
                learned.append((h, m))
        if not learned and len(hw) <= 4 and len(mw) <= 4 and self.add_correction(" ".join(hw), meant) is None:
            learned.append((" ".join(hw), meant))
        return learned

    def apply(self, text: str) -> str:
        """Swap learned mishearings in a transcript (whole words/phrases only)."""
        out = text
        for heard, meant in sorted(self.corrections.items(), key=lambda kv: -len(kv[0])):
            out = re.sub(rf"(?<![\w']){re.escape(heard)}(?![\w'])", meant, out, flags=re.I)
        return out

    def forget(self, heard: str) -> bool:
        with self._lock:
            found = self.corrections.pop(heard.strip().lower(), None) is not None
        if found:
            self.save()
        return found
