"""The nova: a four-point star that reacts to what Nova is doing.

  idle        slow twinkle, gold
  listening   cyan, rays stretch with your voice level (live mic meter)
  wake        quick cyan flare (heard "Nova")
  thinking    gold, slowly turning
  speaking    gold, breathing with the speech
  paused      dim coral

Frames are drawn with Pillow at 3x size and scaled down, so edges are smooth
(Tk's own shapes are jagged on Windows).
"""
from __future__ import annotations
import math
import tkinter as tk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

from . import theme as T

STATES = {
    "idle": (T.GOLD, 0.25), "listening": (T.CYAN, 0.9), "wake": (T.CYAN, 1.0), "thinking": (T.GOLD, 0.6),
    "speaking": (T.GOLD, 0.8), "paused": (T.DANGER, 0.15), "transcribing": (T.CYAN, 0.7),
}


def _rgb(hexcol: str) -> tuple[int, int, int]:
    h = hexcol.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


class Star(tk.Label):
    SS = 3                                   # supersampling factor

    def __init__(self, master, size: int = 132, bg: str = T.NIGHT, reduced_motion: bool = False):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.size, self.bg = size, bg
        self.state, self.level = "idle", 0.0
        self._t, self._shown_level, self._flare = 0.0, 0.0, 0.0
        self.reduced = reduced_motion
        self._glow_cache: dict[str, Image.Image] = {}
        self._photo = None
        self._tick()

    def set_state(self, state: str):
        if state in ("wake",) and self.state != "wake":
            self._flare = 1.0
        self.state = state if state in STATES else "idle"

    def set_level(self, level: float):
        self.level = max(0.0, min(1.0, level))

    # ------------------------------------------------------------ drawing
    def _glow(self, colour: str) -> Image.Image:
        if colour not in self._glow_cache:
            s = self.size
            img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            r, g, b = _rgb(colour)
            for i in range(28, 0, -1):
                rad = s * 0.5 * i / 28
                alpha = int(70 * (1 - i / 28) ** 1.8)
                d.ellipse((s / 2 - rad, s / 2 - rad, s / 2 + rad, s / 2 + rad), fill=(r, g, b, alpha))
            self._glow_cache[colour] = img.filter(ImageFilter.GaussianBlur(s * 0.03))
        return self._glow_cache[colour]

    def _frame(self) -> Image.Image:
        colour, energy = STATES[self.state]
        s, k = self.size, self.SS
        t = self._t
        twinkle = 0.5 + 0.5 * math.sin(t * (1.1 if self.state == "idle" else 3.2))
        lvl = self._shown_level
        reach = 0.30 + 0.05 * twinkle * energy + 0.12 * lvl + 0.10 * self._flare
        if self.state == "speaking":
            reach += 0.04 * (0.5 + 0.5 * math.sin(t * 6.0))
        reach = min(reach, 0.48)
        rot = (t * 0.35 if self.state == "thinking" else 0.06 * math.sin(t * 0.4)) if not self.reduced else 0.0

        big = Image.new("RGBA", (s * k, s * k), (0, 0, 0, 0))
        d = ImageDraw.Draw(big)
        cx = cy = s * k / 2

        def sparkle(radius, angle, power=3.2, n=160):
            # an astroid: four curved rays that taper to fine points
            pts = []
            for i in range(n):
                a = 2 * math.pi * i / n
                x = math.copysign(abs(math.cos(a)) ** power, math.cos(a)) * radius
                y = math.copysign(abs(math.sin(a)) ** power, math.sin(a)) * radius
                pts.append((cx + x * math.cos(angle) - y * math.sin(angle),
                            cy + x * math.sin(angle) + y * math.cos(angle)))
            return pts

        R, G, B = _rgb(colour)
        fat = 5.0 - 1.2 * lvl - 0.6 * self._flare          # louder voice -> fuller rays
        d.polygon(sparkle(s * k * reach * 0.55, rot + math.pi / 4, power=4.0), fill=(R, G, B, int(90 + 70 * twinkle)))
        d.polygon(sparkle(s * k * reach, rot, power=fat), fill=(R, G, B, 255))
        core = s * k * (0.03 + 0.01 * twinkle + 0.012 * lvl)
        halo = Image.new("RGBA", big.size, (0, 0, 0, 0))     # soft white-hot centre, blended on top
        hd = ImageDraw.Draw(halo)
        for i in range(10, 0, -1):
            rr = core * (1 + i * 0.3)
            hd.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=(255, 250, 235, int(60 * (1 - i / 11))))
        hd.ellipse((cx - core, cy - core, cx + core, cy + core), fill=(255, 252, 244, 255))
        big.alpha_composite(halo)
        star = big.resize((s, s), Image.LANCZOS)

        base = Image.new("RGBA", (s, s), _rgb(self.bg) + (255,))
        glow = self._glow(colour)
        if energy < 0.5:
            glow = Image.blend(Image.new("RGBA", glow.size, (0, 0, 0, 0)), glow, 0.55 + 0.45 * energy + 0.3 * lvl)
        base.alpha_composite(glow)
        base.alpha_composite(star)
        return base

    def _tick(self):
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        speed = 0.06 if self.state == "idle" else 0.12
        self._t += 0 if self.reduced else speed
        self._shown_level += (self.level - self._shown_level) * 0.35
        self._flare *= 0.88
        self._photo = ImageTk.PhotoImage(self._frame())
        self.configure(image=self._photo)
        self.after(33 if self.state != "idle" else 50, self._tick)
