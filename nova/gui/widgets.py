"""Reusable pieces: the animated orb and chat cards."""
from __future__ import annotations
import math
import tkinter as tk

import customtkinter as ctk

from .theme import (ACCENT, CARD, DANGER, DANGER_HOVER, FONT, LINK, MUTED, OK, OK_HOVER, PANEL, TEXT, TIER_STYLE,
                    WARN, WARN_BG)


class Orb(tk.Canvas):
    """Status orb: idle / listening / thinking / speaking / paused / wake."""
    COLORS = {"idle": ACCENT, "listening": "#3DD6F5", "wake": "#3DD6F5", "thinking": WARN, "speaking": OK,
              "paused": DANGER}

    def __init__(self, master, size=112):
        super().__init__(master, width=size, height=size, bg=PANEL, highlightthickness=0)
        self.size, self.state, self._t = size, "idle", 0.0
        self._animate()

    def set_state(self, state: str):
        self.state = state

    def _animate(self):
        self.delete("all")
        c, s = self.COLORS.get(self.state, ACCENT), self.size
        self._t += 0.25 if self.state in ("listening", "speaking", "wake", "thinking") else 0.08
        pulse = (math.sin(self._t) + 1) / 2
        for i, frac in enumerate((0.48, 0.40, 0.33)):
            r = s * frac * (0.85 + 0.15 * pulse) if i == 0 else s * frac
            self.create_oval(s/2 - r, s/2 - r, s/2 + r, s/2 + r, outline=c, width=2 if i == 0 else 1)
        core = s * 0.24 * (0.92 + 0.08 * pulse)
        self.create_oval(s/2 - core, s/2 - core, s/2 + core, s/2 + core, fill=c, outline="")
        self.after(40, self._animate)


class ConfirmCard(ctk.CTkFrame):
    """'Should I do X?' card with the exact details and Yes/No buttons."""

    def __init__(self, master, req, on_answer, wrap=560):
        tier = req.tier.name
        label, colour = TIER_STYLE.get(tier, ("", WARN))
        super().__init__(master, fg_color=CARD, corner_radius=12, border_width=2, border_color=colour)
        self.on_answer = on_answer
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(10, 2))
        ctk.CTkLabel(head, text="Nova wants to:", text_color=MUTED, font=(FONT, 11)).pack(side="left")
        ctk.CTkLabel(head, text=f"  {label}  ", fg_color=colour, corner_radius=6, text_color="#111",
                     font=(FONT, 10, "bold")).pack(side="right")
        ctk.CTkLabel(self, text=req.summary, wraplength=wrap, justify="left", anchor="w", text_color=TEXT,
                     font=(FONT, 14, "bold")).pack(fill="x", padx=14)
        for w in req.warnings:
            ctk.CTkLabel(self, text="⚠  " + w, wraplength=wrap, justify="left", anchor="w", text_color=WARN,
                         fg_color=WARN_BG, corner_radius=6, font=(FONT, 12)).pack(fill="x", padx=14, pady=(6, 0), ipady=4)
        if req.details:
            ctk.CTkLabel(self, text="\n".join("•  " + d for d in req.details), wraplength=wrap, justify="left",
                         anchor="w", text_color=MUTED, font=(FONT, 12)).pack(fill="x", padx=14, pady=(6, 0))
        how = {"button": "Click Yes to allow it.", "no_voice": "Click Yes or type yes (spoken yes won't count).",
               "any": "Say or type yes / no, or click."}[req.mode]
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=10)
        self.status = ctk.CTkLabel(row, text=how, text_color=MUTED, font=(FONT, 11))
        self.status.pack(side="left")
        self.no_btn = ctk.CTkButton(row, text="No", width=70, fg_color=DANGER, hover_color=DANGER_HOVER,
                                    command=lambda: self.on_answer(False, "button"))
        self.no_btn.pack(side="right", padx=(8, 0))
        self.yes_btn = ctk.CTkButton(row, text="Yes", width=70, fg_color=OK, hover_color=OK_HOVER,
                                     command=lambda: self.on_answer(True, "button"))
        self.yes_btn.pack(side="right")

    def close(self, text: str):
        self.yes_btn.configure(state="disabled")
        self.no_btn.configure(state="disabled")
        self.status.configure(text=text)


class SourcesCard(ctk.CTkFrame):
    def __init__(self, master, sources, on_click, wrap=540):
        super().__init__(master, fg_color=PANEL, corner_radius=10)
        ctk.CTkLabel(self, text="SOURCES", text_color=MUTED, font=(FONT, 10, "bold")).pack(anchor="w", padx=12, pady=(8, 2))
        for s in sources:
            lbl = ctk.CTkLabel(self, text=f"[{s.number}]  {s.title}", text_color=LINK, cursor="hand2", anchor="w",
                               justify="left", wraplength=wrap, font=(FONT, 12, "underline"))
            lbl.pack(fill="x", padx=12)
            lbl.bind("<Button-1>", lambda e, u=s.url: on_click(u))
            ctk.CTkLabel(self, text=s.url[:90], text_color=MUTED, anchor="w", font=(FONT, 10)).pack(fill="x", padx=30)
        ctk.CTkFrame(self, height=6, fg_color="transparent").pack()
