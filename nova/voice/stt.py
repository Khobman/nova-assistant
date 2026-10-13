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


def build_prompt(names: list[str], assistant: str = "Nova") -> str:
    """Example sentences + your names. Whisper copies the spelling style of its prompt."""
    base = (f"{assistant}, open YouTube. {assistant}, open Spotify. {assistant}, search for lo-fi music on YouTube. "
            f"{assistant}, open Google Classroom on my school account. {assistant}, switch to Chrome.")
    extra, used = [], len(base)
    for n in names:
        n = re.sub(r"[^\w .'+&-]", "", n).strip()
        if n and used + len(n) + 2 < 800 and n.lower() not in {e.lower() for e in extra}:
            extra.append(n.title() if n.islower() else n)
            used += len(n) + 2
    return base + (" Names: " + ", ".join(extra) + "." if extra else "")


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

    def transcribe_detail(self, pcm: bytes, prompt: str = "") -> tuple[str, float]:
        """Returns (text, confidence) - confidence is Whisper's lowest average log-probability (0 = certain)."""
        if not pcm or not self.load():
            return "", -9.0
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        with self._lock:     # CTranslate2 models are safe to share, but one at a time keeps the CPU calm
            segments, _info = self._model.transcribe(
                audio, language="en", beam_size=self.beam_size, temperature=0.0, vad_filter=False,
                condition_on_previous_text=False, without_timestamps=True, initial_prompt=prompt or None,
                no_speech_threshold=0.6, log_prob_threshold=-1.0)
            segs = [s for s in segments if getattr(s, "no_speech_prob", 0) < 0.8]
        conf = min((s.avg_logprob for s in segs), default=-9.0)
        return clean_transcript(" ".join(s.text for s in segs)), conf


class SpeechRecognizer:
    """Picks the speech model(s) for the chosen mode.

    balanced (default)  the fast model answers first (~0.7 s on a modern PC); if it's unsure, or the sentence
                        isn't a simple command, the accurate model double-checks (~2 s). Measured on a
                        Ryzen 7 3700X: fast alone 17/18 exact, accurate alone 18/18.
    accurate            always the accurate model
    fast                always the fast model
    """
    UNSURE = -0.2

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
        first = self.fast if self.mode in ("auto", "base.en") and self.fast else self.accurate or self.fast
        if first is None:
            self.error = "The speech model isn't installed (Setup → Voice)."
            return ""
        text, conf = first.transcribe_detail(pcm, prompt)
        self.last_model = "fast" if first is self.fast else "accurate"
        self.error = first.error
        if self.mode == "auto" and first is self.fast and self.accurate is not None:
            if not text or conf < self.UNSURE or not self.is_simple(text):
                better, _ = self.accurate.transcribe_detail(pcm, prompt)
                if better:
                    text, self.last_model = better, "accurate"
        return text


# Whisper sometimes "hears" these in silence or noise.
HALLUCINATIONS = {"", "you", "thank you", "thanks for watching", "thank you for watching", "bye", "okay",
                  "thanks", "so", "uh", "um", "hmm", "the end"}


def clean_transcript(text: str) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    t = re.sub(r"^\W+|[\s.]+$", "", t)
    return "" if t.lower().strip(" .!?,") in HALLUCINATIONS else t
