"""Splits microphone audio into sentences ("utterances").

Works on 16 kHz mono 16-bit audio in 30 ms frames. It learns how loud your
room normally is (the noise floor) and treats anything clearly louder as
speech. A sentence starts after ~90 ms of speech and ends after ~0.7 s of
quiet, so you can pause briefly mid-sentence. A little audio from before the
start is kept so the first word isn't clipped.
"""
from __future__ import annotations
from collections import deque

import numpy as np

RATE = 16000
FRAME_MS = 30
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2          # 960 bytes


class Segmenter:
    def __init__(self, start_frames: int = 3, end_silence_ms: int = 750, max_seconds: float = 12.0,
                 preroll_ms: int = 300, min_speech_ms: int = 250, min_threshold: float = 220.0):
        self.start_frames = start_frames
        self.end_frames = end_silence_ms // FRAME_MS
        self.max_frames = int(max_seconds * 1000 / FRAME_MS)
        self.min_speech_frames = min_speech_ms // FRAME_MS
        self.min_threshold = min_threshold
        self.preroll: deque[bytes] = deque(maxlen=preroll_ms // FRAME_MS)
        self.reset()

    def reset(self) -> None:
        self._buf = bytearray()
        self._frames: list[bytes] = []
        self._in_speech = False
        self._run = 0                  # consecutive loud frames (before start)
        self._quiet = 0                # consecutive quiet frames (during speech)
        self._speech_frames = 0
        self.preroll.clear()
        if not hasattr(self, "noise"):
            self.noise = 120.0
        self.level = 0.0               # 0..1 for the UI meter

    @property
    def threshold(self) -> float:
        return max(self.noise * 2.6, self.min_threshold)

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def feed(self, pcm: bytes) -> list[bytes]:
        """Add audio; returns any sentences that just finished (as raw PCM bytes)."""
        out: list[bytes] = []
        self._buf.extend(pcm)
        while len(self._buf) >= FRAME_BYTES:
            frame = bytes(self._buf[:FRAME_BYTES])
            del self._buf[:FRAME_BYTES]
            done = self._frame(frame)
            if done:
                out.append(done)
        return out

    def _frame(self, frame: bytes) -> bytes | None:
        samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
        self.level = min(rms / 4000.0, 1.0)
        loud = rms > self.threshold
        if not self._in_speech:
            if not loud:
                # learn the room's background level (slowly, and only when it's quiet)
                self.noise = 0.95 * self.noise + 0.05 * min(rms, self.noise * 3 + 50)
            self.preroll.append(frame)
            self._run = self._run + 1 if loud else 0
            if self._run >= self.start_frames:
                self._in_speech = True
                self._frames = list(self.preroll)
                self._quiet = 0
                self._speech_frames = self._run
            return None
        self._frames.append(frame)
        if rms > self.threshold * 0.7:          # hysteresis: a bit easier to stay "in speech"
            self._quiet = 0
            self._speech_frames += 1
        else:
            self._quiet += 1
        if self._quiet >= self.end_frames or len(self._frames) >= self.max_frames:
            audio = b"".join(self._frames)
            enough = self._speech_frames >= self.min_speech_frames
            self._in_speech, self._frames, self._run, self._quiet = False, [], 0, 0
            self.preroll.clear()
            return audio if enough else None
        return None
