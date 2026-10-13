"""Hands-free listening: say "Nova, ..." and Nova does it. 100% offline.

How it works (two models, so it's both cheap and accurate):
  1. The microphone audio is split into sentences (segmenter.py).
  2. A tiny model (Vosk, limited to a handful of words) checks each sentence
     for something that sounds like "Nova". This costs almost no CPU, so it
     can run all the time.
  3. Only then does Whisper (accurate, but heavier) transcribe the sentence.
     Whisper's text must really start with "Nova" - the tiny model is just a
     gate, so a TV saying "over" doesn't trigger anything.
  4. While Nova is waiting for your answer to a question (or just after you
     said "Nova" on its own), the next sentence is transcribed directly, no
     "Nova" needed.
  5. While Nova is talking, the microphone is ignored so it can't hear itself.
"""
from __future__ import annotations
import json
import queue
import re
import threading
import time

WAKE_WORDS = r"(?:nova|novah|nover|noba|noah|novo|nolva)"
WAKE_RE = re.compile(rf"^(?:(?:hey|hi|okay|ok|a|hay|yo|so)\s+)?{WAKE_WORDS}(?:'s)?\b[\s,]*(.*)$")
STOP_WORDS = {"stop", "cancel", "nova stop", "stop nova", "hey nova stop", "nova cancel", "never mind",
              "nevermind", "be quiet", "shut up", "stop it", "stop that", "nova stop it"}
# The gate only needs to notice something "Nova-like"; Whisper does the real check.
GATE_GRAMMAR = ["nova", "hey nova", "okay nova", "noah", "over", "stop", "cancel", "[unk]"]
GATE_HITS = {"nova", "noah", "over", "stop", "cancel"}
SAMPLE_RATE = 16000
CAPTURE_SECONDS = 8.0


def split_wake(text: str) -> tuple[bool, str]:
    """'Hey Nova, open Spotify.' -> (True, 'open spotify'); 'open spotify' -> (False, '')."""
    t = re.sub(r"[^\w\s']", " ", (text or "").lower()).strip()
    t = re.sub(r"\s+", " ", t)
    m = WAKE_RE.match(t)
    if not m:
        return False, ""
    return True, m.group(1).strip()


def is_stop(text: str) -> bool:
    t = re.sub(r"[^\w\s]", "", (text or "").lower()).strip()
    return t in STOP_WORDS


class HandsFree:
    def __init__(self, gate_model_path: str | None, on_command, on_wake=None, on_stop=None, on_error=None,
                 is_muted=lambda: False, is_busy=lambda: False, transcriber=None, prompt=lambda: "",
                 on_heard=None, on_level=None, on_state=None):
        self.gate_model_path = gate_model_path
        self.on_command, self.on_wake, self.on_stop, self.on_error = on_command, on_wake, on_stop, on_error
        self.on_heard, self.on_level, self.on_state = on_heard, on_level, on_state
        self.is_muted, self.is_busy = is_muted, is_busy
        self.transcriber = transcriber
        self.prompt = prompt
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

    def listening_for_anything(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        return now < self._capture_until or now < self._follow_until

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
            self._capture_until = now + CAPTURE_SECONDS     # "Nova" ... (pause) ... command
            self.on_wake and self.on_wake()
            return None
        if now < self._capture_until or now < self._follow_until:
            self._capture_until = self._follow_until = 0
            return re.sub(r"[.!]+$", "", text)
        return None

    def gate_says_maybe(self, gate_text: str) -> bool:
        return bool(set(gate_text.lower().split()) & GATE_HITS)

    # ------------------------------------------------------------ audio loop
    def _run(self):
        try:
            import sounddevice as sd
            from .segmenter import Segmenter
            gate_model = None
            if self.gate_model_path:
                from vosk import KaldiRecognizer, Model, SetLogLevel
                SetLogLevel(-1)
                gate_model = Model(self.gate_model_path)
            if self.transcriber is None or not self.transcriber.load():
                raise RuntimeError((self.transcriber.error if self.transcriber else None)
                                   or "The speech model isn't installed (Help → Setup).")
        except Exception as e:
            msg = str(e) if isinstance(e, RuntimeError) else f"Hands-free couldn't start ({type(e).__name__})."
            self.on_error and self.on_error(msg + " Check Help → Setup → Voice.")
            return

        audio: queue.Queue[bytes] = queue.Queue(maxsize=400)

        def callback(indata, frames, t, status):
            try:
                audio.put_nowait(bytes(indata))
            except queue.Full:
                pass

        seg = Segmenter()
        self.on_state and self.on_state("ready")
        try:
            with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=1600, dtype="int16", channels=1,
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
                        seg.reset()
                        while not audio.empty():
                            audio.get_nowait()
                        was_muted = False
                        continue
                    for utt in seg.feed(chunk):
                        self._handle_audio(utt, gate_model)
                    if self.on_level:
                        self.on_level(seg.level, seg.in_speech)
        except Exception as e:
            self.on_error and self.on_error(f"Microphone problem ({type(e).__name__}). Is a mic plugged in "
                                            "and allowed in Windows Settings → Privacy → Microphone?")

    def _handle_audio(self, pcm: bytes, gate_model) -> None:
        direct = self.listening_for_anything()
        if not direct and gate_model is not None:
            from vosk import KaldiRecognizer
            rec = KaldiRecognizer(gate_model, SAMPLE_RATE, json.dumps(GATE_GRAMMAR))
            rec.AcceptWaveform(pcm)
            gate = json.loads(rec.FinalResult()).get("text", "")
            if not self.gate_says_maybe(gate):
                return
        self.on_state and self.on_state("transcribing")
        text = self.transcriber.transcribe(pcm, self.prompt())
        self.on_state and self.on_state("ready")
        if not text:
            return
        cmd = self.handle_utterance(text)
        if self.on_heard:
            self.on_heard(text, cmd is not None or split_wake(text)[0])
        if cmd:
            self.on_command(cmd)


def record_once(timeout: float = 8.0, is_muted=lambda: False, on_level=None, cancel=None) -> bytes | None:
    """Push-to-talk: wait for you to speak, return that sentence's audio (or None)."""
    import sounddevice as sd
    from .segmenter import Segmenter
    seg = Segmenter(end_silence_ms=900)
    q: queue.Queue[bytes] = queue.Queue(maxsize=400)

    def callback(indata, frames, t, status):
        try:
            q.put_nowait(bytes(indata))
        except queue.Full:
            pass

    end = time.monotonic() + timeout
    with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=1600, dtype="int16", channels=1, callback=callback):
        while True:
            if cancel is not None and cancel.is_set():
                return None
            if time.monotonic() > end and not seg.in_speech:
                return None
            try:
                chunk = q.get(timeout=0.3)
            except queue.Empty:
                continue
            if is_muted():
                continue
            done = seg.feed(chunk)
            if on_level:
                on_level(seg.level, seg.in_speech)
            if done:
                return done[0]


def listen_once(model_path: str, timeout: float = 8.0, is_muted=lambda: False) -> tuple[str | None, str | None]:
    """Fallback push-to-talk with only the small Vosk model (when Whisper isn't installed)."""
    try:
        from vosk import KaldiRecognizer, Model, SetLogLevel
        SetLogLevel(-1)
        rec = KaldiRecognizer(Model(model_path), SAMPLE_RATE)
        pcm = record_once(timeout, is_muted)
    except Exception:
        return None, "I can't use the microphone or the voice model (Help → Setup)."
    if not pcm:
        return None, "I didn't hear anything."
    rec.AcceptWaveform(pcm)
    text = json.loads(rec.FinalResult()).get("text", "")
    return (text, None) if text else (None, "I didn't catch that.")
