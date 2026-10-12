"""Voice in (microphone) and voice out (text-to-speech).

- Speaking uses pyttsx3, which uses the voices built into Windows (offline).
- Listening uses SpeechRecognition. The prototype uses Google's free speech
  service (needs internet). Upgrade path: switch to Vosk or Whisper for fully
  offline listening - only `listen_once()` needs to change.
Both are optional: if a library is missing, Nova still works by typing.
"""
from __future__ import annotations
import queue
import threading

try:
    import pyttsx3
except ImportError:  # pragma: no cover
    pyttsx3 = None

try:
    import speech_recognition as sr
except ImportError:  # pragma: no cover
    sr = None


class Speaker:
    """Runs the TTS engine on its own thread (pyttsx3 isn't thread-safe)."""

    def __init__(self, rate: int = 185, voice_index: int = 1):
        self.enabled = pyttsx3 is not None
        self._q: queue.Queue[str | None] = queue.Queue()
        self._rate, self._voice_index = rate, voice_index
        if self.enabled:
            threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", self._rate)
            voices = engine.getProperty("voices")
            if voices:
                engine.setProperty("voice", voices[min(self._voice_index, len(voices) - 1)].id)
        except Exception:
            self.enabled = False
            return
        while True:
            text = self._q.get()
            if text is None:
                break
            try:
                engine.say(text)
                engine.runAndWait()
            except Exception:
                pass

    def say(self, text: str):
        if self.enabled:
            self._q.put(text.split("\n")[0])  # speak the first line only; long lists stay on screen

    def stop(self):
        self._q.put(None)


class Listener:
    def __init__(self, timeout: int = 6):
        self.available = sr is not None
        self.timeout = timeout
        self._rec = sr.Recognizer() if sr else None

    def listen_once(self) -> tuple[str | None, str | None]:
        """Returns (text, error). Blocks, so call it from a background thread."""
        if not self.available:
            return None, "Voice input needs the SpeechRecognition and PyAudio packages."
        try:
            with sr.Microphone() as source:
                self._rec.adjust_for_ambient_noise(source, duration=0.4)
                audio = self._rec.listen(source, timeout=self.timeout, phrase_time_limit=8)
            return self._rec.recognize_google(audio), None
        except sr.WaitTimeoutError:
            return None, "I didn't hear anything."
        except sr.UnknownValueError:
            return None, "Sorry, I couldn't make that out."
        except sr.RequestError:
            return None, "Speech service unreachable. Check your internet, or type instead."
        except OSError:
            return None, "I can't find a microphone."
