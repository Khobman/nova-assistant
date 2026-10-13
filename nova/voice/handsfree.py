"""Hands-free listening with an offline wake word ("Hey Nova").

Uses Vosk, a free speech recognizer that runs entirely on your PC - audio
never leaves your computer while Nova waits for its name. Only if you set
voice.command_engine = "google" is the *command* (after "Nova") sent to
Google's free speech service for better accuracy.

How it listens:
  idle      -> hears "Nova ..." or "Hey Nova ..." -> runs the rest as a command
               ("Hey Nova" alone -> chime, then waits up to 8 s for the command)
  follow-up -> after Nova asks you something, your next sentence is taken as
               the answer without needing "Nova" first
  stop      -> "Nova stop" / "stop" / "cancel" while a task runs stops it
While Nova is talking, the microphone input is ignored so it can't hear itself.
"""
from __future__ import annotations
import json
import queue
import re
import threading
import time

WAKE_RE = re.compile(r"^(?:(?:hey|hi|okay|ok|a|hay)\s+)?(nova|nover|novah|nova)\b[\s,]*(.*)$")
STOP_WORDS = {"stop", "cancel", "nova stop", "stop nova", "hey nova stop", "nova cancel", "never mind", "be quiet"}
WAKE_GRAMMAR = ["hey nova", "nova", "okay nova", "nova stop", "stop", "cancel", "[unk]"]
SAMPLE_RATE = 16000
CAPTURE_SECONDS = 8.0


def split_wake(text: str) -> tuple[bool, str]:
    """'hey nova open spotify' -> (True, 'open spotify'); 'open spotify' -> (False, '')."""
    t = re.sub(r"[^\w\s']", " ", text.lower()).strip()
    t = re.sub(r"\s+", " ", t)
    m = WAKE_RE.match(t)
    if not m:
        return False, ""
    return True, m.group(2).strip()


def is_stop(text: str) -> bool:
    t = re.sub(r"[^\w\s]", "", text.lower()).strip()
    return t in STOP_WORDS


class HandsFree:
    def __init__(self, model_path: str, on_command, on_wake=None, on_stop=None, on_error=None,
                 is_muted=lambda: False, is_busy=lambda: False, engine: str = "vosk"):
        self.model_path = model_path
        self.on_command, self.on_wake, self.on_stop, self.on_error = on_command, on_wake, on_stop, on_error
        self.is_muted, self.is_busy = is_muted, is_busy
        self.engine = engine
        self._stop = threading.Event()
        self._follow_until = 0.0
        self._capture_until = 0.0
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ control
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="nova-handsfree")
        self._thread.start()

    def stop(self):
        self._stop.set()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def expect_followup(self, seconds: float = 8.0):
        """Accept the next sentence without the wake word (answers to Nova's questions)."""
        self._follow_until = time.monotonic() + seconds

    # ------------------------------------------------------------ decision logic (testable)
    def handle_utterance(self, text: str, now: float | None = None) -> str | None:
        """Decide what a finished sentence means. Returns the command to run, or None."""
        now = time.monotonic() if now is None else now
        text = (text or "").strip()
        if not text:
            return None
        if self.is_busy() and is_stop(text):
            self.on_stop and self.on_stop()
            return None
        found, rest = split_wake(text)
        if found and is_stop("nova " + rest if rest else "nova"):
            self.on_stop and self.on_stop()
            return None
        if found:
            if rest:
                self._capture_until = 0
                return rest
            self._capture_until = now + CAPTURE_SECONDS     # "Hey Nova" ... (pause) ... command
            self.on_wake and self.on_wake()
            return None
        if now < self._capture_until or now < self._follow_until:
            self._capture_until = self._follow_until = 0
            return text
        return None

    # ------------------------------------------------------------ audio loop
    def _run(self):
        try:
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model, SetLogLevel
            SetLogLevel(-1)
            model = Model(self.model_path)
        except Exception as e:
            self.on_error and self.on_error(f"Hands-free couldn't start: {type(e).__name__}. "
                                            "Check the voice model is installed (Help → Setup).")
            return
        audio: queue.Queue[bytes] = queue.Queue(maxsize=200)

        def callback(indata, frames, t, status):
            try:
                audio.put_nowait(bytes(indata))
            except queue.Full:
                pass

        full = KaldiRecognizer(model, SAMPLE_RATE)
        wake = KaldiRecognizer(model, SAMPLE_RATE, json.dumps(WAKE_GRAMMAR))
        buffer = bytearray()
        heard_wake_at = 0.0
        try:
            with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=4000, dtype="int16", channels=1,
                                   callback=callback):
                was_muted = False
                while not self._stop.is_set():
                    try:
                        chunk = audio.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if self.is_muted():
                        was_muted = True
                        continue
                    if was_muted:                       # Nova just finished talking: start fresh
                        full.Reset(), wake.Reset(), buffer.clear()
                        was_muted = False
                    buffer.extend(chunk)
                    if len(buffer) > SAMPLE_RATE * 2 * 15:
                        del buffer[: len(buffer) - SAMPLE_RATE * 2 * 15]
                    if wake.AcceptWaveform(chunk):
                        w = json.loads(wake.Result()).get("text", "")
                        if "nova" in w:
                            heard_wake_at = time.monotonic()
                    if full.AcceptWaveform(chunk):
                        text = json.loads(full.Result()).get("text", "")
                        # The small model sometimes mishears "Nova"; trust the wake-word detector.
                        if text and not split_wake(text)[0] and time.monotonic() - heard_wake_at < 2.5:
                            text = "nova " + " ".join(text.split()[1:])
                        if self.engine == "google" and split_wake(text)[0] and len(text.split()) > 1:
                            text = self._google(bytes(buffer)) or text
                        buffer.clear()
                        cmd = self.handle_utterance(text)
                        if cmd:
                            self.on_command(cmd)
        except Exception as e:
            self.on_error and self.on_error(f"Microphone problem: {type(e).__name__}. Is a mic plugged in?")

    @staticmethod
    def _google(raw: bytes) -> str | None:
        try:
            import speech_recognition as sr
            return sr.Recognizer().recognize_google(sr.AudioData(raw, SAMPLE_RATE, 2))
        except Exception:
            return None


def listen_once(model_path: str, timeout: float = 8.0, is_muted=lambda: False) -> tuple[str | None, str | None]:
    """Push-to-talk with the offline model: record one sentence and return its text."""
    try:
        import sounddevice as sd
        from vosk import KaldiRecognizer, Model, SetLogLevel
        SetLogLevel(-1)
        rec = KaldiRecognizer(Model(model_path), SAMPLE_RATE)
    except Exception:
        return None, "The offline voice model isn't installed (Help → Setup)."
    end = time.monotonic() + timeout
    try:
        with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=4000, dtype="int16", channels=1) as stream:
            while time.monotonic() < end:
                data, _ = stream.read(4000)
                if rec.AcceptWaveform(bytes(data)):
                    text = json.loads(rec.Result()).get("text", "")
                    if text:
                        return text, None
            text = json.loads(rec.FinalResult()).get("text", "")
            return (text, None) if text else (None, "I didn't hear anything.")
    except Exception:
        return None, "I can't use the microphone. Is one plugged in?"
