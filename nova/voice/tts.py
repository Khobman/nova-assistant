"""Nova's natural voice - Kokoro, a small open neural voice that runs on your PC (no internet, no account).

How it stays quick: the reply is cut into sentences; while one sentence plays, the next one is being made,
so Nova starts talking after the first sentence is ready (~0.5-0.8 s on a typical desktop CPU).

stop_talking() cuts off mid-word, so "Nova, stop" (or Esc) is instant.
If the voice model isn't installed or fails to load, Nova falls back to the built-in Windows voice.
"""
from __future__ import annotations
import os
import queue
import re
import threading
import time

from .basic import Speaker, speakable

SAMPLE_RATE = 24000

# Friendly names -> Kokoro voice ids. First = default.
VOICES = {
    "george": ("bm_george", "George", "British, calm and clear"),
    "lewis": ("bm_lewis", "Lewis", "British, deeper"),
    "fable": ("bm_fable", "Fable", "British, warm storyteller"),
    "emma": ("bf_emma", "Emma", "British, bright"),
    "heart": ("af_heart", "Heart", "American, warm (most natural)"),
    "nova": ("af_nova", "Nova", "American, light"),
    "michael": ("am_michael", "Michael", "American, relaxed"),
    "onyx": ("am_onyx", "Onyx", "American, deep"),
}
DEFAULT_VOICE = "george"
PREVIEW_LINE = "Hi, I'm {name}. Want me to put on some music, or set a timer?"


def split_for_speech(text: str, first_max: int = 90, max_len: int = 200) -> list[str]:
    """Sentences, with a short first piece so speaking starts fast."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", text) if p.strip()]
    out: list[str] = []
    for p in parts:
        limit = first_max if not out else max_len
        while len(p) > limit:
            cut = max(p.rfind(", ", 0, limit), p.rfind("; ", 0, limit), p.rfind(" - ", 0, limit))
            if cut < 20:
                cut = p.rfind(" ", 0, limit)
            if cut < 20:
                break
            out.append(p[:cut + 1].strip())
            p = p[cut + 1:].strip()
            limit = max_len
        if p:
            out.append(p)
    return out


def tidy_for_voice(text: str) -> str:
    """Things that read badly aloud."""
    t = speakable(text, limit=400)
    t = re.sub(r"[“”\"]", "", t)
    t = re.sub(r"[\U0001F000-\U0001FAFF☀-➿✦⏱♪•·]", " ", t)       # emoji and symbols
    t = t.replace("→", " to ").replace("&", " and ").replace("°C", " degrees").replace("°F", " degrees")
    t = re.sub(r"\b(\d{1,2}):(\d{2})\s*([ap])\.?m\.?\b", lambda m: f"{m.group(1)}:{m.group(2)} {m.group(3).upper()}M",
               t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


class NeuralSpeaker:
    """Same interface as the Windows-voice Speaker: enabled, speaking, say(), stop_talking(), stop()."""

    def __init__(self, model_dir: str, voice: str = DEFAULT_VOICE, speed: float = 1.0, fallback: Speaker | None = None):
        self.model_dir = model_dir
        self.voice = voice if voice in VOICES else DEFAULT_VOICE
        speed = speed / 100 if speed > 3 else speed            # settings store a percentage
        self.speed = max(0.7, min(1.4, float(speed)))
        self.fallback = fallback
        self.enabled = True
        self.speaking = threading.Event()
        self.current_text = ""              # what's being said right now (so Nova doesn't "hear" itself)
        self.error: str | None = None
        self._q: queue.Queue = queue.Queue()
        self._gen = 0                       # bumped by stop_talking(): older speech is dropped
        self._kokoro = None
        self._ready = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="nova-voice").start()

    # ------------------------------------------------------------ engine
    def _load(self):
        import onnxruntime as rt
        from kokoro_onnx import Kokoro
        so = rt.SessionOptions()
        so.intra_op_num_threads = max(2, min(8, (os.cpu_count() or 4) // 2))   # measured fastest on 8-16 threads
        so.graph_optimization_level = rt.GraphOptimizationLevel.ORT_ENABLE_ALL
        model = os.path.join(self.model_dir, "kokoro-v1.0.fp16.onnx")
        sess = rt.InferenceSession(model, so, providers=["CPUExecutionProvider"])
        k = Kokoro.from_session(sess, os.path.join(self.model_dir, "voices-v1.0.bin"))
        k.create("Ready.", voice=VOICES[self.voice][0], speed=1.0, lang="en-gb")      # warm up
        return k

    def synth(self, text: str, voice: str | None = None):
        vid = VOICES.get(voice or self.voice, VOICES[DEFAULT_VOICE])[0]
        lang = "en-gb" if vid.startswith("b") else "en-us"
        audio, sr = self._kokoro.create(text, voice=vid, speed=self.speed, lang=lang)
        import numpy as np
        audio = np.asarray(audio, dtype=np.float32)
        fade = min(len(audio), int(sr * 0.012))           # tiny fades: no clicks between sentences
        if fade:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            audio[:fade] *= ramp
            audio[-fade:] *= ramp[::-1]
        return audio, sr

    def _loop(self):
        sd = None
        try:
            import sounddevice as sd
            self._kokoro = self._load()
        except Exception as e:
            self.error = f"The natural voice couldn't start ({type(e).__name__}); using the Windows voice."
            self._kokoro = None
        self._ready.set()
        while True:
            item = self._q.get()
            if item is None:
                break
            gen, text, voice = item
            if gen != self._gen:
                continue
            if self._kokoro is None:
                if self.fallback and self.fallback.enabled:
                    self.fallback.say(text)
                    while self.fallback.speaking.is_set() and gen == self._gen:
                        time.sleep(0.05)
                self._done_if_idle()
                continue
            self.current_text = text
            pieces = split_for_speech(text)
            try:
                nxt = self.synth(pieces[0], voice) if pieces else None
                for i in range(len(pieces)):
                    if gen != self._gen or nxt is None:
                        break
                    audio, sr = nxt
                    sd.play(audio, sr)
                    nxt = self.synth(pieces[i + 1], voice) if i + 1 < len(pieces) else None
                    end = time.monotonic() + len(audio) / sr + 0.3
                    while time.monotonic() < end and gen == self._gen:
                        try:
                            if not sd.get_stream().active:
                                break
                        except RuntimeError:
                            break
                        time.sleep(0.02)
                    if gen != self._gen:
                        sd.stop()
                time.sleep(0.12)              # let the room go quiet before the mic listens again
            except Exception as e:
                self.error = f"Voice playback problem ({type(e).__name__})."
            self._done_if_idle()

    def _done_if_idle(self):
        if self._q.empty():
            self.current_text = ""
            self.speaking.clear()

    # ------------------------------------------------------------ public
    @property
    def neural(self) -> bool:
        self._ready.wait(0)
        return self._kokoro is not None

    def say(self, text: str, voice: str | None = None):
        t = tidy_for_voice(text)
        if t:
            self.speaking.set()
            self._q.put((self._gen, t, voice))

    def preview(self, voice: str, name: str = "Nova"):
        self.stop_talking()
        self.say(PREVIEW_LINE.format(name=name), voice)

    def stop_talking(self):
        self._gen += 1
        try:
            while not self._q.empty():
                self._q.get_nowait()
        except queue.Empty:
            pass
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass
        if self.fallback:
            self.fallback.stop_talking()
        self.current_text = ""
        self.speaking.clear()

    def stop(self):
        self.stop_talking()
        self._q.put(None)
        if self.fallback:
            self.fallback.stop()


def make_speaker(vcfg: dict, data_path: str):
    """The natural voice if it's installed and chosen, otherwise the Windows voice."""
    from . import models
    sapi = Speaker(vcfg.get("rate", 185), vcfg.get("voice_index", 1))
    if vcfg.get("engine", "natural") == "natural" and models.kokoro_installed(data_path):
        try:
            import kokoro_onnx  # noqa: F401
            return NeuralSpeaker(models.kokoro_dir(data_path), vcfg.get("voice", DEFAULT_VOICE),
                                 vcfg.get("speed", 100), fallback=sapi)
        except ImportError:
            pass
    return sapi
