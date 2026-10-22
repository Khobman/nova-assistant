"""Speech-to-text with Whisper (faster-whisper), fully offline.

The model is loaded once and shared (push-to-talk and hands-free use the same
copy). A short "vocabulary prompt" lists the names you use - your apps, sites
and accounts - which makes Whisper much better at spelling them right
("Spotify", "Google Classroom" instead of "spot if I", "Google class room").
"""
from __future__ import annotations
import os
import re
import threading

import numpy as np

_CACHE: dict[str, "Transcriber"] = {}
_CACHE_LOCK = threading.Lock()


def build_prompt(names: list[str], assistant: str = "Nova", limit: int = 24) -> str:
    """Example sentences + your most-used names. Whisper copies the spelling style of its prompt.

    Kept short on purpose: a long list of names is something Whisper starts repeating when the audio is unclear.
    """
    base = (f"{assistant}, open YouTube. {assistant}, play Blinding Lights by The Weeknd on Spotify. "
            f"{assistant}, what's the weather tomorrow? {assistant}, set a timer for 10 minutes.")
    extra, used = [], 0
    for n in names:
        n = re.sub(r"[^\w .'+&-]", "", n).strip()
        if n and len(extra) < limit and used + len(n) < 380 and n.lower() not in {e.lower() for e in extra}:
            extra.append(n.title() if n.islower() else n)
            used += len(n) + 2
    return base + (" " + ", ".join(extra) + "." if extra else "")


class Transcriber:
    def __init__(self, model_dir: str, threads: int | None = None, beam_size: int = 1):
        self.model_dir = model_dir
        self.threads = threads or max(2, min(8, (os.cpu_count() or 4) // 2))
        self.beam_size = beam_size          # 1 = fastest; commands are short and the name prompt keeps it accurate
        self._model = None
        self._lock = threading.Lock()
        self.error: str | None = None

    @classmethod
    def shared(cls, model_dir: str) -> "Transcriber":
        with _CACHE_LOCK:
            t = _CACHE.get(model_dir)
            if t is None:
                t = _CACHE[model_dir] = cls(model_dir)
            return t

    def load(self) -> bool:
        with self._lock:
            if self._model is not None:
                return True
            try:
                from faster_whisper import WhisperModel
                self._model = WhisperModel(self.model_dir, device="cpu", compute_type="int8",
                                           cpu_threads=self.threads, local_files_only=True)
                return True
            except Exception as e:
                self.error = f"The speech model couldn't load ({type(e).__name__})."
                return False

    def transcribe(self, pcm: bytes, prompt: str = "") -> str:
        """16 kHz mono int16 PCM -> text ('' if nothing was said)."""
        return self.transcribe_detail(pcm, prompt)[0]

    def transcribe_detail(self, pcm: bytes, prompt: str = "", beam_size: int | None = None,
                          max_tokens: int = 96) -> tuple[str, float]:
        """Returns (text, confidence) - confidence is Whisper's lowest average log-probability (0 = certain)."""
        if not pcm or not self.load():
            return "", -9.0
        from .vad import normalize
        audio = np.frombuffer(normalize(pcm), dtype=np.int16).astype(np.float32) / 32768.0
        with self._lock:     # CTranslate2 models are safe to share, but one at a time keeps the CPU calm
            segments, _info = self._model.transcribe(
                audio, language="en", beam_size=beam_size or self.beam_size, temperature=0.0, vad_filter=False,
                condition_on_previous_text=False, without_timestamps=True, initial_prompt=prompt or None,
                no_speech_threshold=0.6, log_prob_threshold=-1.0, max_new_tokens=max_tokens,
                repetition_penalty=1.1, no_repeat_ngram_size=0)
            segs = [s for s in segments if getattr(s, "no_speech_prob", 0) < 0.8]
        conf = min((s.avg_logprob for s in segs), default=-9.0)
        text = clean_transcript(" ".join(s.text for s in segs), conf)
        return (text, conf) if text else ("", -9.0)


class SpeechRecognizer:
    """Picks the speech model(s) for the chosen mode.

    balanced (default)  the fast model answers first (~0.7 s on a modern PC); if it's unsure, or the sentence
                        isn't a simple command, the accurate model double-checks (~2 s). Measured on a
                        Ryzen 7 3700X: fast alone 17/18 exact, accurate alone 18/18.
    accurate            always the accurate model
    fast                always the fast model
    """
    UNSURE = -0.2
    LONG_SECONDS = 2.6           # longer sentences go straight to the accurate model
    ACCURATE_BEAM = 3            # measured on real recordings: beam 2-5 all fixed the fast model's slips; 3 for margin

    def __init__(self, fast: "Transcriber | None", accurate: "Transcriber | None", mode: str = "auto",
                 is_simple=lambda text: True):
        self.fast, self.accurate, self.mode = fast, accurate, mode
        self.is_simple = is_simple
        self.error: str | None = None
        self.last_model = ""

    def load(self) -> bool:
        ok = False
        for t in (self.fast, self.accurate):
            if t is not None and t.load():
                ok = True
            elif t is not None:
                self.error = t.error
        return ok

    def transcribe(self, pcm: bytes, prompt: str = "") -> str:
        return self.transcribe_detail(pcm, prompt)[0]

    def transcribe_detail(self, pcm: bytes, prompt: str = "") -> tuple[str, float]:
        first = self.fast if self.mode in ("auto", "base.en") and self.fast else self.accurate or self.fast
        if self.mode == "auto" and self.accurate is not None and len(pcm) > self.LONG_SECONDS * 32000:
            first = self.accurate                  # a long sentence would get the accurate pass anyway: go straight there
        if first is None:
            self.error = "The speech model isn't installed (Settings → Listening)."
            return "", -9.0
        text, conf = first.transcribe_detail(pcm, prompt, beam_size=self.ACCURATE_BEAM if first is self.accurate else 1)
        self.last_model = "fast" if first is self.fast else "accurate"
        self.error = first.error
        if self.mode == "auto" and first is self.fast and self.accurate is not None:
            long = len(text.split()) >= 7          # long sentences are where the fast model slips ("search for her how...")
            if not text or conf < self.UNSURE or long or not self.is_simple(text):
                better, bconf = self.accurate.transcribe_detail(pcm, prompt, beam_size=self.ACCURATE_BEAM)
                if better:
                    text, conf, self.last_model = better, bconf, "accurate"
        return text, conf

    def quick(self, pcm: bytes, prompt: str = "", seconds: float = 2.2) -> str:
        """The first couple of seconds with the fast model - enough to hear whether you said "Nova"."""
        t = self.fast or self.accurate
        if t is None:
            return ""
        return t.transcribe_detail(pcm[: int(seconds * 16000) * 2], prompt, beam_size=1, max_tokens=24)[0]


# Whisper sometimes "hears" these in silence or noise.
HALLUCINATIONS = {"", "you", "thank you", "thanks for watching", "thank you for watching", "the end", "uh", "um",
                  "hmm", "so", "please subscribe", "subscribe", "like and subscribe", "music", "applause"}
# ...and these are real answers when said clearly, but hallucinations when Whisper is unsure.
SOFT_HALLUCINATIONS = {"bye", "okay", "ok", "thanks", "yeah", "yes", "no"}


def repetitive(text: str) -> bool:
    """Whisper's other failure: looping ("Spotify, Spotify, Spotify...", "I know it's true, I know it's true...")."""
    words = re.findall(r"[a-z0-9']+", text.lower())
    if len(words) < 6:
        return False
    repeats = 0
    for n in (1, 2, 3, 4, 5):
        runs, i = 0, 0
        while i + 2 * n <= len(words):
            if words[i:i + n] == words[i + n:i + 2 * n]:
                runs += 1
                repeats += 1
                if runs >= (3 if n == 1 else 2):   # 1 word 4x in a row, or 2-5 words 3x ("bye bye bye" is fine)
                    return True
                i += n
            else:
                runs = 0
                i += 1
    if repeats >= 2 and len(set(words)) <= len(words) // 2 + 1:   # mostly the same few words, doubled
        return True
    import zlib
    raw = text.encode("utf-8")
    return len(raw) > 60 and len(raw) / len(zlib.compress(raw)) > 2.4


def clean_transcript(text: str, conf: float = 0.0) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    t = re.sub(r"^\W+|[\s.]+$", "", t)
    low = t.lower().strip(" .!?,")
    if low in HALLUCINATIONS or (low in SOFT_HALLUCINATIONS and conf < -0.6) or repetitive(t):
        return ""
    return t
