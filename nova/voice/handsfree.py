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
  5. While Nova is talking, only "Nova, stop" / "stop" / "Nova, <something else>" get through (barge-in). What
     Nova hears is compared with what it's saying, so it doesn't interrupt itself through your speakers.
  6. After Nova answers something you SAID, it keeps listening for a few seconds, so you can just keep talking
     ("what about tomorrow?") - background chatter that isn't a command is ignored.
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
QUICK_SECONDS = 2.2              # the "did you say Nova?" check listens to this much of each sentence


def split_wake(text: str) -> tuple[bool, str]:
    """'Hey Nova, open Spotify.' -> (True, 'open spotify'); 'open spotify' -> (False, '')."""
    from .wake import find_wake
    return find_wake(text)


def is_stop(text: str) -> bool:
    t = re.sub(r"[^\w\s]", "", (text or "").lower()).strip()
    return t in STOP_WORDS


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s']", " ", (text or "").lower())).strip()


BARGE_WAKE = re.compile(rf"\b(?:(?:hey|hi|okay|ok)\s+)?{WAKE_WORDS}\b[\s,]*(.*)$")
BARGE_STOP = re.compile(r"\b(stop|be quiet|shut up|cancel|enough|pause|quiet)\b")


def barge_decision(heard: str, speaking: str) -> tuple[str, str | None] | None:
    """While Nova talks: ('stop', None), ('cmd', 'play x') or None (it was just Nova's own voice / noise)."""
    t, s = _norm(heard), _norm(speaking)
    if not t:
        return None
    said = set(s.split())
    from .wake import find_wake
    found, rest = find_wake(t)
    if not found:                                   # "Nova" may come mid-sentence while Nova is talking
        m = BARGE_WAKE.search(t)
        found, rest = (True, m.group(1).strip()) if m else (False, "")
    if found and "nova" not in said:
        if not rest or is_stop(rest) or is_stop("nova " + rest) or BARGE_STOP.match(rest):
            return "stop", None
        words = rest.split()
        echoed = sum(w in said for w in words) / max(1, len(words))
        if echoed < 0.6 and len(words) <= 20:
            return "cmd", rest
        return "stop", None
    m2 = BARGE_STOP.search(t)
    if m2 and m2.group(1) not in said and len(t.split()) <= 6:
        return "stop", None
    return None


class HandsFree:
    def __init__(self, gate_model_path: str | None, on_command, on_wake=None, on_stop=None, on_error=None,
                 is_muted=lambda: False, is_busy=lambda: False, transcriber=None, prompt=lambda: "",
                 on_heard=None, on_level=None, on_state=None, barge_in: bool = False, spoken=lambda: "",
                 on_barge=None, accept_followup=None, device=None, on_silent_mic=None):
        self.gate_model_path = gate_model_path
        self.on_command, self.on_wake, self.on_stop, self.on_error = on_command, on_wake, on_stop, on_error
        self.on_heard, self.on_level, self.on_state = on_heard, on_level, on_state
        self.is_muted, self.is_busy = is_muted, is_busy
        self.transcriber = transcriber
        self.prompt = prompt
        self._stop = threading.Event()
        self._follow_until = 0.0
        self._follow_filtered = False     # conversation follow-up (filtered) vs answering a question (anything)
        self._capture_until = 0.0
        self.barge_in, self.spoken, self.on_barge = barge_in, spoken, on_barge
        self.accept_followup = accept_followup
        self.device = device                    # sounddevice input index (None = Windows' default)
        self.on_silent_mic = on_silent_mic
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

    def expect_followup(self, seconds: float = 8.0, conversational: bool = False):
        """Accept the next sentence without the wake word (answers to Nova's questions, or a follow-up)."""
        self._follow_until = time.monotonic() + seconds
        self._follow_filtered = conversational

    def end_followup(self):
        self._follow_until = 0.0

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
            filtered = self._follow_filtered and not now < self._capture_until
            cmd = re.sub(r"[.!]+$", "", text)
            if filtered and self.accept_followup is not None and not self.accept_followup(cmd):
                return None                     # chatter in the room, not a follow-up - keep waiting
            self._capture_until = self._follow_until = 0
            return cmd
        return None

    def gate_says_maybe(self, gate_text: str) -> bool:
        return bool(set(gate_text.lower().split()) & GATE_HITS)

    # ------------------------------------------------------------ audio loop
    def _run(self):
        try:
            import sounddevice as sd
            from .vad import make_segmenter
            if self.transcriber is None or not self.transcriber.load():
                raise RuntimeError((self.transcriber.error if self.transcriber else None)
                                   or "The speech model isn't installed (Settings → Listening).")
        except Exception as e:
            msg = str(e) if isinstance(e, RuntimeError) else f"Hands-free couldn't start ({type(e).__name__})."
            self.on_error and self.on_error(msg + " Check Settings → Listening.")
            return

        audio: queue.Queue[bytes] = queue.Queue(maxsize=400)

        def callback(indata, frames, t, status):
            try:
                audio.put_nowait(bytes(indata))
            except queue.Full:
                pass

        seg = make_segmenter()
        bseg = make_segmenter(end_silence_ms=450, max_seconds=4.0)      # short pieces while Nova talks
        self.on_state and self.on_state("ready")
        silent_since, warned = time.monotonic(), False
        try:
            with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=1600, dtype="int16", channels=1,
                                   callback=callback, device=self.device):
                was_muted = False
                while not self._stop.is_set():
                    try:
                        chunk = audio.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    # A mic that sends pure digital silence is muted, or a virtual device with nothing behind it.
                    if max(chunk[1::2]) not in (0, 255) or len(set(chunk)) > 4:
                        silent_since = time.monotonic()
                    elif not warned and time.monotonic() - silent_since > 20:
                        warned = True
                        self.on_silent_mic and self.on_silent_mic()
                    if self.is_muted():
                        if not was_muted:
                            bseg.reset()
                        was_muted = True
                        if self.barge_in:
                            for utt in bseg.feed(chunk):
                                self._handle_barge(utt)
                        continue
                    if was_muted:                       # Nova just finished talking: start fresh
                        seg.reset()
                        while not audio.empty():
                            audio.get_nowait()
                        was_muted = False
                        continue
                    for utt in seg.feed(chunk):
                        self._handle_audio(utt)
                    if self.on_level:
                        self.on_level(seg.level, seg.in_speech)
        except Exception as e:
            self.on_error and self.on_error(f"Microphone problem ({type(e).__name__}). Is a mic plugged in "
                                            "and allowed in Windows Settings → Privacy → Microphone?")

    def _quick(self, pcm: bytes) -> str:
        q = getattr(self.transcriber, "quick", None)
        return q(pcm, self.prompt()) if q else self.transcriber.transcribe(pcm, self.prompt())

    def _handle_barge(self, pcm: bytes, gate_model=None) -> None:
        """Someone spoke while Nova was talking: was it "Nova, stop" / a new command, or Nova's own voice?"""
        head = self._quick(pcm)
        if not head or not (split_wake(head)[0] or BARGE_STOP.search(head.lower())):
            return
        text = self.transcriber.transcribe(pcm, self.prompt())
        decision = barge_decision(text or head, self.spoken())
        if decision and self.on_barge:
            if self.on_heard:
                self.on_heard(text or head, True)
            self.on_barge(decision[1])

    def _handle_audio(self, pcm: bytes, gate_model=None) -> None:
        direct = self.listening_for_anything()
        heard_wake, head = False, ""
        if not direct:
            # Cheap check first: the fast model on the first ~2 seconds. Only "Nova ..." goes further.
            head = self._quick(pcm)
            if not head:
                return
            heard_wake = split_wake(head)[0] or is_stop(head) and self.is_busy()
            if not heard_wake:
                return
        self.on_state and self.on_state("transcribing")
        short = not direct and len(pcm) <= QUICK_SECONDS * SAMPLE_RATE * 2 and head and len(head.split()) <= 6
        # A short sentence was already fully heard by the quick check - no need to listen to it twice.
        text = head if short else self.transcriber.transcribe(pcm, self.prompt())
        self.on_state and self.on_state("ready")
        if not text:
            return
        if heard_wake and not split_wake(text)[0] and not is_stop(text):
            text = "Nova, " + text              # the full pass dropped the wake word the quick pass heard
        cmd = self.handle_utterance(text)
        if self.on_heard:
            self.on_heard(text, cmd is not None or split_wake(text)[0])
        if cmd:
            self.on_command(cmd)


def record_once(timeout: float = 8.0, is_muted=lambda: False, on_level=None, cancel=None,
                device=None) -> bytes | None:
    """Push-to-talk: wait for you to speak, return that sentence's audio (or None)."""
    import sounddevice as sd
    from .vad import make_segmenter
    seg = make_segmenter(end_silence_ms=900, max_seconds=15.0)
    q: queue.Queue[bytes] = queue.Queue(maxsize=400)

    def callback(indata, frames, t, status):
        try:
            q.put_nowait(bytes(indata))
        except queue.Full:
            pass

    end = time.monotonic() + timeout
    with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=1600, dtype="int16", channels=1, callback=callback,
                           device=device):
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
