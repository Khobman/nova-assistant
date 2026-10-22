"""Finds the sentences you say, using Silero VAD - a small neural speech detector that ships inside faster-whisper.

Unlike a simple loudness check it tells speech from music, typing, fans and game audio, so Nova doesn't
transcribe background noise (that's where Whisper "hears" things nobody said). Same interface as Segmenter:
feed(pcm) -> finished sentences, plus .level and .in_speech for the meter.

Falls back to the loudness-based Segmenter if the model can't load.
"""
from __future__ import annotations
import os
from collections import deque

import numpy as np

RATE = 16000
CHUNK = 512                     # 32 ms - what the model expects at 16 kHz
CONTEXT = 64
CHUNK_BYTES = CHUNK * 2


def model_path() -> str | None:
    try:
        import faster_whisper
        p = os.path.join(os.path.dirname(faster_whisper.__file__), "assets", "silero_vad_v6.onnx")
        return p if os.path.isfile(p) else None
    except ImportError:
        return None


class SpeechProbability:
    """Streaming speech probability for 32 ms chunks (keeps the model's memory between calls)."""

    def __init__(self, path: str):
        import onnxruntime as rt
        so = rt.SessionOptions()
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = 1
        so.log_severity_level = 4
        self.sess = rt.InferenceSession(path, so, providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self):
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros((1, CONTEXT), dtype=np.float32)

    def __call__(self, chunk: np.ndarray) -> float:
        x = np.concatenate([self.context, chunk.reshape(1, CHUNK)], axis=1).astype(np.float32)
        out, self.h, self.c = self.sess.run(None, {"input": x, "h": self.h, "c": self.c})
        self.context = x[:, -CONTEXT:]
        return float(np.asarray(out).ravel()[0])


class VadSegmenter:
    def __init__(self, end_silence_ms: int = 700, max_seconds: float = 10.0, preroll_ms: int = 480,
                 min_speech_ms: int = 220, start_prob: float = 0.55, keep_prob: float = 0.35, path: str | None = None):
        path = path or model_path()
        if not path:
            raise RuntimeError("speech detector model not found")
        self.vad = SpeechProbability(path)
        self.start_prob, self.keep_prob = start_prob, keep_prob
        self.end_chunks = max(1, end_silence_ms * RATE // 1000 // CHUNK)
        self.max_chunks = int(max_seconds * RATE / CHUNK)
        self.min_speech_chunks = max(1, min_speech_ms * RATE // 1000 // CHUNK)
        self.preroll: deque[bytes] = deque(maxlen=max(1, preroll_ms * RATE // 1000 // CHUNK))
        self.noise = 0.0
        self.reset()

    def reset(self) -> None:
        self._buf = bytearray()
        self._chunks: list[bytes] = []
        self._in_speech = False
        self._quiet = 0
        self._speech = 0
        self.preroll.clear()
        self.level = 0.0
        self.prob = 0.0
        self.vad.reset()

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def feed(self, pcm: bytes) -> list[bytes]:
        out: list[bytes] = []
        self._buf.extend(pcm)
        while len(self._buf) >= CHUNK_BYTES:
            raw = bytes(self._buf[:CHUNK_BYTES])
            del self._buf[:CHUNK_BYTES]
            done = self._chunk(raw)
            if done:
                out.append(done)
        return out

    def _chunk(self, raw: bytes) -> bytes | None:
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(x * x)))
        self.level = min(rms / 3000.0, 1.0)
        p = self.vad(x / 32768.0)
        self.prob = p
        if not self._in_speech:
            self.noise = 0.97 * self.noise + 0.03 * rms
            self.preroll.append(raw)
            if p >= self.start_prob:
                self._in_speech = True
                self._chunks = list(self.preroll)
                self._quiet = 0
                self._speech = 1
            return None
        self._chunks.append(raw)
        if p >= self.keep_prob:
            self._quiet = 0
            self._speech += 1
        else:
            self._quiet += 1
        if self._quiet >= self.end_chunks or len(self._chunks) >= self.max_chunks:
            audio = b"".join(self._chunks[:len(self._chunks) - max(0, self._quiet - 3)])   # trim the trailing hush
            enough = self._speech >= self.min_speech_chunks
            self._in_speech, self._chunks, self._quiet, self._speech = False, [], 0, 0
            self.preroll.clear()
            return audio if enough else None
        return None


def make_segmenter(**kw):
    """The neural speech detector, or the loudness-based one if it isn't available."""
    try:
        return VadSegmenter(**kw)
    except Exception:
        from .segmenter import Segmenter
        allowed = {k: v for k, v in kw.items() if k in ("end_silence_ms", "max_seconds", "preroll_ms")}
        return Segmenter(**allowed)


def normalize(pcm: bytes, target_rms: float = 2800.0, max_gain: float = 12.0) -> bytes:
    """Bring quiet speech up to a steady level (headset mics are often very quiet). Never clips."""
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if not x.size:
        return pcm
    # loudness of the speech itself (the loudest 30% of 20 ms frames), not the pauses
    n = len(x) // 320 * 320
    if n >= 320:
        frames = np.sqrt(np.mean(x[:n].reshape(-1, 320) ** 2, axis=1))
        loud = float(np.mean(np.sort(frames)[-max(1, len(frames) * 3 // 10):]))
    else:
        loud = float(np.sqrt(np.mean(x * x)))
    if loud < 1:
        return pcm
    peak = float(np.abs(x).max()) or 1.0
    gain = min(max_gain, target_rms / loud, 31000.0 / peak)
    if gain <= 1.05:
        return pcm
    return np.clip(x * gain, -32768, 32767).astype(np.int16).tobytes()
