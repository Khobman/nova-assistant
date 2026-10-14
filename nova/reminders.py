"""Timers, reminders and alarms.

Everything is stored in reminders.json in Nova's data folder, so reminders survive closing Nova or restarting
the PC (Nova has to be running - or in the tray - for them to go off; anything missed while it was closed is
shown when it starts).

Reminders only ever SHOW and SAY their text. They never run commands, so a reminder can't be used to make
Nova do something later.

Time phrases understood (all local time):
  in 20 minutes · in an hour and a half · in half an hour · for 10 minutes · 90 seconds
  at 5 · at 5:30 pm · at noon · at midnight · tonight at 9 · tomorrow at 8 · tomorrow morning
  on friday at 3 · next monday at 9 am · every day at 7 · every weekday at 6:30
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

MAX_ACTIVE = 100
MAX_TEXT = 160

UNITS = {"second": 1, "sec": 1, "s": 1, "minute": 60, "min": 60, "m": 60, "hour": 3600, "hr": 3600, "h": 3600,
         "day": 86400}
ONES = {"zero": 0, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
        "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "couple": 2,
        "a couple": 2, "a couple of": 2, "few": 3, "a few": 3}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
        "ninety": 90}
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

NUM = (r"(?:\d+(?:\.\d+)?|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[- ](?:one|two|three|four|"
       r"five|six|seven|eight|nine))?|zero|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
       r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|(?:a )?couple(?: of)?|(?:a )?few)")
UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|[smh])\b"
DURATION_RE = re.compile(
    rf"(?:(?:in|for|after)\s+)?(?:(?P<half>half an? hour|half hour)|(?P<n1>{NUM})\s*(?P<u1>{UNIT})"
    rf"(?:\s*(?:and\s+)?(?:(?P<andhalf>(?:and\s+)?a half)|(?P<n2>{NUM})\s*(?P<u2>{UNIT})))?(?:\s+and\s+a\s+half)?)",
    re.I)


def to_number(s: str) -> float | None:
    s = s.strip().lower().replace("-", " ")
    try:
        return float(s)
    except ValueError:
        pass
    if s in ONES:
        return ONES[s]
    parts = s.split()
    if parts and parts[0] in TENS:
        return TENS[parts[0]] + (ONES.get(parts[1], 0) if len(parts) > 1 else 0)
    return None


def _unit_seconds(u: str) -> int:
    u = u.lower().rstrip("s") if len(u) > 1 else u.lower()
    return UNITS.get(u, UNITS.get(u.rstrip("s"), 60))


def parse_duration(text: str) -> tuple[float, tuple[int, int]] | None:
    """'20 minutes' -> (1200.0, span). Also 'an hour and a half', 'half an hour', '1 hour 30 minutes'."""
    for m in DURATION_RE.finditer(text):
        if m.group("half"):
            return 1800.0, m.span()
        n1 = to_number(m.group("n1") or "")
        if n1 is None or not m.group("u1"):
            continue
        secs = n1 * _unit_seconds(m.group("u1"))
        if m.group("andhalf") or re.search(r"and\s+a\s+half\s*$", m.group(0), re.I):
            secs += 0.5 * _unit_seconds(m.group("u1"))
        if m.group("n2") and m.group("u2"):
            n2 = to_number(m.group("n2"))
            if n2 is not None:
                secs += n2 * _unit_seconds(m.group("u2"))
        if secs > 0:
            return secs, m.span()
    return None


CLOCK_RE = re.compile(
    r"\b(?:at\s+|for\s+|by\s+)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?\s?m\.?|p\.?\s?m\.?|o'?\s?clock)?"
    r"(?:\s+in\s+the\s+(?P<part>morning|afternoon|evening)|\s+(?P<night>tonight|at night))?(?=\W|$)", re.I)
WORD_TIME = {"noon": (12, 0), "midday": (12, 0), "midnight": (0, 0)}


def _clock(text: str) -> tuple[int, int, bool, tuple[int, int]] | None:
    """(hour, minute, explicit_am_pm, span) for the first clock time in the text."""
    m = re.search(r"\b(?:at\s+)?(noon|midday|midnight)\b", text, re.I)
    if m:
        h, mi = WORD_TIME[m.group(1).lower()]
        return h, mi, True, m.span()
    for m in CLOCK_RE.finditer(text):
        h = int(m.group("h"))
        mi = int(m.group("m") or 0)
        ap = (m.group("ap") or "").lower().replace(".", "").replace(" ", "")
        has_at = m.group(0).lower().lstrip().startswith(("at", "for", "by"))
        if not (m.group("m") or ap.startswith(("a", "p")) or has_at or m.group("part") or m.group("night")):
            continue                     # a bare number isn't a time ("remind me to buy 2 eggs")
        if ap.startswith("o"):
            ap = ""
        if h > 23 or mi > 59:
            continue
        explicit = False
        if ap.startswith("p") and h < 12:
            h += 12
            explicit = True
        elif ap.startswith("a"):
            h = 0 if h == 12 else h
            explicit = True
        part = (m.group("part") or "").lower()
        if part in ("afternoon", "evening") or m.group("night"):
            if h < 12:
                h += 12
            explicit = True
        elif part == "morning":
            explicit = True
        if h > 12:
            explicit = True
        return h, mi, explicit, m.span()
    return None


def parse_when(text: str, now: dt.datetime | None = None) -> tuple[dt.datetime, str | None, list[tuple[int, int]]] | None:
    """When something should happen: (datetime, repeat, spans used). repeat is None, 'daily' or 'weekdays'."""
    now = now or dt.datetime.now()
    t = text.lower()
    spans: list[tuple[int, int]] = []
    d = parse_duration(t)
    clock = _clock(t)
    if d and (not clock or d[1][0] <= clock[3][0]) and not re.search(r"\bat\s+$", t[:d[1][0]]):
        spans.append(d[1])
        return now + dt.timedelta(seconds=d[0]), None, spans

    repeat = None
    m = re.search(r"\bevery\s*(day|morning|night|weekday|week ?day|school day)s?\b|\bdaily\b", t)
    if m:
        repeat = "weekdays" if m.group(1) and m.group(1).replace(" ", "") in ("weekday", "schoolday") else "daily"
        spans.append(m.span())

    day_offset = None
    weekday = None
    m = re.search(r"\b(today|tonight|this (?:morning|afternoon|evening)|tomorrow(?: (?:morning|afternoon|evening|"
                  r"night))?|the day after tomorrow)\b", t)
    if m:
        word = m.group(1)
        day_offset = 2 if word.startswith("the day after") else 1 if word.startswith("tomorrow") else 0
        spans.append(m.span())
    m2 = re.search(r"\b(?:on\s+|next\s+|this\s+)?(" + "|".join(DAYS) + r")\b", t)
    if m2 and day_offset is None:
        weekday = DAYS.index(m2.group(1))
        spans.append(m2.span())

    part_default = None
    pm = re.search(r"\b(morning|afternoon|evening|tonight|night)\b", t)
    if pm:
        part_default = {"morning": (9, 0), "afternoon": (15, 0), "evening": (19, 0), "tonight": (20, 0),
                        "night": (20, 0)}[pm.group(1)]

    if clock:
        h, mi, explicit, span = clock
        spans.append(span)
        if pm and pm.group(1) in ("afternoon", "evening", "tonight", "night") and h < 12:
            h, explicit = h + 12, True
        if pm and pm.group(1) == "morning":
            explicit = True
    elif part_default and (day_offset is not None or weekday is not None):
        (h, mi), explicit = part_default, True
    elif day_offset is not None or weekday is not None:
        (h, mi), explicit = (9, 0), True        # "tomorrow" on its own -> 9 am
    else:
        return None

    base = now.replace(second=0, microsecond=0)
    if weekday is not None:
        ahead = (weekday - now.weekday()) % 7
        if ahead == 0 and (re.search(r"\bnext\s+" + DAYS[weekday], t) or (h, mi) <= (now.hour, now.minute)):
            ahead = 7
        day = base + dt.timedelta(days=ahead)
    else:
        day = base + dt.timedelta(days=day_offset or 0)
    if not explicit and 1 <= h <= 6 and (weekday is not None or (day_offset or 0) > 0):
        h, explicit = h + 12, True                      # "friday at 3" means 3 pm, "tomorrow at 8" stays 8 am
    cand = day.replace(hour=h, minute=mi)
    if not explicit and h < 12:
        # "at 5" -> whichever 5 o'clock comes next (5 am or 5 pm)
        options = [cand, cand + dt.timedelta(hours=12)]
        if day_offset is None and weekday is None:
            options += [o + dt.timedelta(days=1) for o in options]
        future = [o for o in options if o > now]
        cand = min(future) if future else cand
    if cand <= now:
        if day_offset is None and weekday is None:
            cand += dt.timedelta(days=1)                 # "at 7" when it's 8 pm -> tomorrow at 7
        elif cand <= now - dt.timedelta(minutes=1):
            return None                                   # "today at 9 am" when it's already 3 pm
    if repeat == "weekdays":
        while cand.weekday() >= 5:
            cand += dt.timedelta(days=1)
    return cand, repeat, spans


def strip_spans(text: str, spans: list[tuple[int, int]]) -> str:
    out = text
    for a, b in sorted(spans, reverse=True):
        out = out[:a] + " " + out[b:]
    return re.sub(r"\s+", " ", out).strip(" ,.")


def friendly_time(when: dt.datetime, now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now()
    clock = when.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    days = (when.date() - now.date()).days
    if days == 0:
        return f"at {clock}"
    if days == 1:
        return f"tomorrow at {clock}"
    if 1 < days < 7:
        return f"on {when.strftime('%A')} at {clock}"
    return f"on {when.strftime('%a %b %d').replace(' 0', ' ')} at {clock}"


def friendly_duration(seconds: float) -> str:
    s = int(round(seconds))
    if s < 60:
        return f"{s} second{'s' if s != 1 else ''}"
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    if sec and not h and m < 10:
        parts.append(f"{sec} second{'s' if sec != 1 else ''}")
    return " and ".join(parts) if len(parts) <= 2 else ", ".join(parts[:-1]) + " and " + parts[-1]


def countdown(seconds: float) -> str:
    s = max(0, int(seconds + 0.999))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def clean_text(text: str) -> str:
    t = re.sub(r"[\x00-\x1f\x7f]", " ", text or "")
    t = re.sub(r"\s+", " ", t).strip(" ,.")
    return t[:MAX_TEXT]


# ------------------------------------------------------------------ store
@dataclass
class Reminder:
    id: str
    kind: str              # timer | reminder | alarm
    due: float             # epoch seconds
    text: str
    created: float
    repeat: str | None = None
    duration: float = 0    # timers: the original length
    snoozed: int = 0

    @property
    def label(self) -> str:
        if self.kind == "timer":
            return self.text or friendly_duration(self.duration) + " timer"
        if self.kind == "alarm":
            return self.text or "Alarm"
        return self.text


class ReminderStore:
    def __init__(self, path: str, clock=time.time):
        self.path = path
        self.clock = clock
        self._lock = threading.RLock()
        self.items: list[Reminder] = []
        self.changed = 0                 # bumped on every change (the window redraws its pills)
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
            for r in raw.get("items", [])[:MAX_ACTIVE]:
                if isinstance(r, dict) and r.get("kind") in ("timer", "reminder", "alarm") and \
                        isinstance(r.get("due"), (int, float)):
                    self.items.append(Reminder(
                        id=str(r.get("id") or uuid.uuid4().hex[:8])[:12], kind=r["kind"], due=float(r["due"]),
                        text=clean_text(str(r.get("text", ""))), created=float(r.get("created") or 0),
                        repeat=r.get("repeat") if r.get("repeat") in ("daily", "weekdays") else None,
                        duration=float(r.get("duration") or 0), snoozed=int(r.get("snoozed") or 0)))
        except (OSError, ValueError, TypeError):
            self.items = []

    def _save(self):
        self.changed += 1
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "items": [asdict(r) for r in self.items]}, f, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def add(self, kind: str, due: float, text: str = "", repeat: str | None = None, duration: float = 0) -> Reminder:
        with self._lock:
            if len(self.items) >= MAX_ACTIVE:
                raise ValueError(f"You already have {MAX_ACTIVE} timers and reminders. Cancel some first.")
            r = Reminder(uuid.uuid4().hex[:8], kind, float(due), clean_text(text), self.clock(), repeat, duration)
            self.items.append(r)
            self.items.sort(key=lambda x: x.due)
            self._save()
            return r

    def active(self, kind: str | None = None) -> list[Reminder]:
        with self._lock:
            return [r for r in sorted(self.items, key=lambda x: x.due) if kind is None or r.kind == kind]

    def get(self, rid: str) -> Reminder | None:
        return next((r for r in self.items if r.id == rid), None)

    def due_now(self) -> list[Reminder]:
        now = self.clock()
        with self._lock:
            return [r for r in self.items if r.due <= now]

    def fired(self, rid: str) -> None:
        """A reminder went off: repeating ones move to their next time, others are removed."""
        with self._lock:
            r = self.get(rid)
            if not r:
                return
            if r.repeat:
                nxt = dt.datetime.fromtimestamp(r.due)
                now = dt.datetime.fromtimestamp(self.clock())
                while nxt <= now:
                    nxt += dt.timedelta(days=1)
                    while r.repeat == "weekdays" and nxt.weekday() >= 5:
                        nxt += dt.timedelta(days=1)
                r.due, r.snoozed = nxt.timestamp(), 0
            else:
                self.items.remove(r)
            self._save()

    def snooze(self, rid: str, minutes: float = 5) -> Reminder | None:
        with self._lock:
            r = self.get(rid)
            if r is None:
                return None
            if r.repeat:                       # keep the daily alarm; add a one-off copy for the snooze
                self.fired(rid)
                r = Reminder(uuid.uuid4().hex[:8], r.kind, self.clock() + minutes * 60, r.text, self.clock())
                self.items.append(r)
            else:
                r.due = self.clock() + minutes * 60
            r.snoozed += 1
            self.items.sort(key=lambda x: x.due)
            self._save()
            return r

    def cancel(self, rid: str) -> Reminder | None:
        with self._lock:
            r = self.get(rid)
            if r:
                self.items.remove(r)
                self._save()
            return r

    def find(self, query: str = "", kind: str | None = None) -> list[Reminder]:
        """Reminders matching words like 'pizza', 'timer', 'alarm', 'the 7 am alarm'."""
        q = (query or "").lower()
        words = [w for w in re.findall(r"[a-z0-9']+", q)
                 if w not in ("the", "my", "a", "an", "all", "timer", "timers", "reminder", "reminders", "alarm",
                              "alarms", "for", "to", "about", "that", "one", "of", "every", "each", "cancel", "stop")]
        hits = []
        for r in self.active(kind):
            hay = f"{r.text} {r.label} {friendly_time(dt.datetime.fromtimestamp(r.due))}".lower()
            if not words or all(w in hay for w in words):
                hits.append(r)
        return hits

    def clear(self, kind: str | None = None) -> int:
        with self._lock:
            before = len(self.items)
            self.items = [r for r in self.items if kind is not None and r.kind != kind]
            self._save()
            return before - len(self.items)
