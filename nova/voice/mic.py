"""Which microphone Nova listens to.

"Automatic" uses Windows' default mic - unless that's a virtual/processing device (SteelSeries Sonar, Voicemeeter,
VB-Cable, Stereo Mix...). Those often send silence or heavily processed audio (a noise gate that clips the first
word, which is usually "Nova"), so Nova picks the real microphone behind it instead. You can also pick one in
Settings → Listening, which shows a live level meter for each.
"""
from __future__ import annotations
import re
from dataclasses import dataclass

VIRTUAL = re.compile(r"sonar|virtual|vb-audio|voicemeeter|cable output|stereo mix|what u hear|wave link|"
                     r"steam streaming|\bobs\b|loopback|line in|mapper|primary sound capture|wdm|oculus", re.I)
HEADSET = re.compile(r"headset|arctis|hyperx|razer|logitech|corsair|astro|jabra|blue yeti|yeti|rode|shure|"
                     r"fifine|samson|at2020|microphone|mic", re.I)


@dataclass
class Mic:
    index: int
    name: str
    default: bool = False

    @property
    def virtual(self) -> bool:
        return bool(VIRTUAL.search(self.name))


def list_mics() -> list[Mic]:
    """Input devices through Windows' standard (MME) layer, which converts any sample rate for us."""
    import sounddevice as sd
    try:
        default_in = sd.default.device[0]
        apis = sd.query_hostapis()
        mme = next((i for i, a in enumerate(apis) if a["name"] == "MME"), None)
        out = []
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] <= 0 or (mme is not None and d["hostapi"] != mme):
                continue
            name = d["name"].strip()
            if name.lower().startswith(("microsoft sound mapper", "primary sound capture")):
                continue
            out.append(Mic(i, name, i == default_in))
        return out
    except Exception:
        return []


def same_device(a: str, b: str) -> bool:
    """MME cuts names at 31 characters, so compare the start."""
    a, b = a.strip().lower(), b.strip().lower()
    n = min(len(a), len(b), 31)
    return n >= 6 and a[:n] == b[:n]


def choose(setting: str = "auto", mics: list[Mic] | None = None) -> Mic | None:
    """The mic to use for a setting ("auto" or a device name). None = let Windows decide."""
    mics = list_mics() if mics is None else mics
    if not mics:
        return None
    if setting and setting != "auto":
        for m in mics:
            if same_device(m.name, setting):
                return m
    default = next((m for m in mics if m.default), None)
    if default and not default.virtual:
        return default
    real = [m for m in mics if not m.virtual]
    if not real:
        return default
    real.sort(key=lambda m: (not HEADSET.search(m.name), "headset microphone" in m.name.lower(), m.index))
    return real[0]


def level(index: int | None, seconds: float = 1.0) -> tuple[float, float]:
    """(rms, peak) of the mic over a moment - for the meter and for spotting a silent device."""
    import numpy as np
    import sounddevice as sd
    a = sd.rec(int(seconds * 16000), samplerate=16000, channels=1, dtype="int16", device=index)
    sd.wait()
    x = a[:, 0].astype(np.float32)
    return float(np.sqrt(np.mean(x * x))) if x.size else 0.0, float(np.abs(x).max()) if x.size else 0.0
