"""Speaking (offline Windows voices) and the simple push-to-talk fallback."""
from __future__ import annotations
import queue
import re
import threading

try:
    import pyttsx3
except ImportError:  # pragma: no cover
    pyttsx3 = None

try:
    import speech_recognition as sr
except ImportError:  # pragma: no cover
    sr = None


def speakable(text: str, limit: int = 260) -> str:
    """Trim what gets read aloud: no source numbers, links or long lists."""
    t = re.sub(r"\[\d{1,2}\]", "", text)
    t = re.sub(r"https?://\S+", "", t)
    t = t.split("\n\n")[0]
    if len(t) > limit:
        cut = t[:limit]
        t = cut[: cut.rfind(". ") + 1] if ". " in cut else cut + "…"
    return re.sub(r"\s+", " ", t).strip()


class Speaker:
    """Runs the TTS engine on its own thread (pyttsx3 isn't thread-safe)."""

    def __init__(self, rate: int = 185, voice_index: int = 1):
        self.enabled = pyttsx3 is not None
        self.neural = False
        self.current_text = ""
        self.error = None
        self.speaking = threading.Event()
        self._q: queue.Queue[str | None] = queue.Queue()
        self._rate, self._voice_index = rate, voice_index
        self._engine = None
        if self.enabled:
            threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", self._rate)
            voices = engine.getProperty("voices")
            if voices:
                engine.setProperty("voice", voices[min(self._voice_index, len(voices) - 1)].id)
            self._engine = engine
        except Exception:
            self.enabled = False
            return
        while True:
            text = self._q.get()
            if text is None:
                break
            self.speaking.set()
            self.current_text = text
            try:
                engine.say(text)
                engine.runAndWait()
            except Exception:
                pass
            finally:
                if self._q.empty():
                    self.current_text = ""
                    self.speaking.clear()

    def say(self, text: str, voice=None):
        t = speakable(text)
        if self.enabled and t:
            self.speaking.set()
            self._q.put(t)

    def stop_talking(self):
        try:
            while not self._q.empty():
                self._q.get_nowait()
            if self._engine:
                self._engine.stop()
        except Exception:
            pass
        self.speaking.clear()

    def preview(self, voice=None, name: str = "Nova"):
        self.stop_talking()
        self.say(f"Hi, I'm {name}. This is the built-in Windows voice.")

    def stop(self):
        self._q.put(None)


class Listener:
    """Fallback push-to-talk using Google's free speech service (needs PyAudio + internet)."""

    def __init__(self, timeout: int = 6):
        self.available = sr is not None
        self.timeout = timeout
        self._rec = sr.Recognizer() if sr else None
        if sr:
            try:
                sr.Microphone  # needs PyAudio
                import pyaudio  # noqa: F401
            except Exception:
                self.available = False

    def listen_once(self) -> tuple[str | None, str | None]:
        if not self.available:
            return None, "Voice input needs the offline voice model (Help → Setup) or PyAudio."
        try:
            with sr.Microphone() as source:
                self._rec.adjust_for_ambient_noise(source, duration=0.4)
                audio = self._rec.listen(source, timeout=self.timeout, phrase_time_limit=10)
            return self._rec.recognize_google(audio), None
        except sr.WaitTimeoutError:
            return None, "I didn't hear anything."
        except sr.UnknownValueError:
            return None, "Sorry, I couldn't make that out."
        except sr.RequestError:
            return None, "Speech service unreachable. Check your internet, or type instead."
        except OSError:
            return None, "I can't find a microphone."
