"""Nova's sounds, made with a few lines of maths (no sound files): a soft two-note chime for timers and
reminders, a brighter repeating one for alarms, and tiny blips for "listening" and "got it"."""
from __future__ import annotations
import threading

RATE = 44100
_cache: dict = {}
_play_lock = threading.Lock()


def _bell(freqs, length=1.4, gap=0.18, volume=0.32):
    import numpy as np
    n = int(RATE * (length + gap * (len(freqs) - 1)))
    out = np.zeros(n, dtype=np.float32)
    t = np.arange(int(RATE * length)) / RATE
    for i, f in enumerate(freqs):
        env = np.exp(-t * 3.2) * np.minimum(1.0, t / 0.006)
        tone = (np.sin(2 * np.pi * f * t) + 0.35 * np.sin(2 * np.pi * f * 2.0 * t) * np.exp(-t * 5)
                + 0.12 * np.sin(2 * np.pi * f * 3.01 * t) * np.exp(-t * 8))
        start = int(RATE * gap * i)
        out[start:start + len(t)] += (tone * env).astype(np.float32)
    peak = float(np.abs(out).max()) or 1.0
    return (out / peak * volume).astype(np.float32)


def _blip(f0, f1, length=0.09, volume=0.18):
    import numpy as np
    t = np.arange(int(RATE * length)) / RATE
    f = np.linspace(f0, f1, len(t))
    env = np.sin(np.pi * t / length) ** 2
    return (np.sin(2 * np.pi * np.cumsum(f) / RATE) * env * volume).astype(np.float32)


def sound(name: str):
    if name not in _cache:
        _cache[name] = {
            "chime": lambda: _bell([1318.5, 1975.5]),                 # E6 -> B6
            "alarm": lambda: _bell([1568.0, 1975.5, 2637.0], length=0.9, gap=0.14, volume=0.38),
            "listen": lambda: _blip(880, 1320),
            "done": lambda: _blip(1320, 990),
        }[name]()
    return _cache[name]


def play(name: str) -> None:
    """Fire and forget. Never raises (a missing sound card just means silence)."""
    def go():
        try:
            import sounddevice as sd
            data = sound(name)
            with _play_lock:          # its own stream, so it never cuts off Nova's voice (and vice versa)
                with sd.OutputStream(samplerate=RATE, channels=1, dtype="float32") as out:
                    out.write(data.reshape(-1, 1))
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()
