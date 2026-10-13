"""Reusable pieces of the conversation: approval cards, sources, chips."""
from __future__ import annotations

import customtkinter as ctk

from . import theme as T
from .star import Star  # noqa: F401  (re-exported for older imports)


class ConfirmCard(ctk.CTkFrame):
    """'Should I do X?' - the exact details, the risk level, and Allow / Cancel."""

    def __init__(self, master, req, on_answer, wrap=560):
        tier = req.tier.name
        label, colour = T.TIER_STYLE.get(tier, ("", T.WARN))
        super().__init__(master, fg_color=T.CARD, corner_radius=14)
        self.on_answer = on_answer
        stripe = ctk.CTkFrame(self, width=4, height=10, fg_color=colour, corner_radius=2)
        stripe.pack(side="left", fill="y", padx=(10, 0), pady=12)
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(side="left", fill="both", expand=True, padx=(12, 16), pady=(10, 12))

        ctk.CTkLabel(body, text=label, text_color=colour,
                     font=(T.FONT, 12), anchor="w").pack(fill="x")
        ctk.CTkLabel(body, text=req.summary, wraplength=wrap, justify="left", anchor="w", text_color=T.TEXT,
                     font=(T.DISPLAY, 16, "bold")).pack(fill="x", pady=(2, 0))
        for w in req.warnings:
            ctk.CTkLabel(body, text=w, wraplength=wrap - 20, justify="left", anchor="w", text_color=T.WARN,
                         fg_color=T.WARN_BG, corner_radius=8, font=(T.FONT, 12), padx=10).pack(fill="x", pady=(8, 0), ipady=5)
        if req.details:
            ctk.CTkLabel(body, text="\n".join(req.details[:12]), wraplength=wrap, justify="left", anchor="w",
                         text_color=T.MUTED, font=(T.FONT, 12)).pack(fill="x", pady=(8, 0))
        how = {"button": "Only a click on Allow counts for this one.",
               "no_voice": "Click Allow or type yes. A spoken yes won't count here.",
               "any": "Say or type yes or no, or click."}[req.mode]
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", pady=(12, 0))
        self.yes_btn = ctk.CTkButton(row, text="Allow", width=96, height=34, corner_radius=17, fg_color=T.GOLD,
                                     hover_color=T.GOLD_HOVER, text_color=T.GOLD_INK, font=(T.FONT, 13, "bold"),
                                     command=lambda: self.on_answer(True, "button"))
        self.yes_btn.pack(side="left")
        self.no_btn = ctk.CTkButton(row, text="Cancel", width=90, height=34, corner_radius=17, fg_color="transparent",
                                    border_width=1, border_color=T.LINE, hover_color=T.CARD_HOVER,
                                    text_color=T.TEXT, font=(T.FONT, 13), command=lambda: self.on_answer(False, "button"))
        self.no_btn.pack(side="left", padx=8)
        self.status = ctk.CTkLabel(row, text=how, text_color=T.FAINT, font=(T.FONT, 11), wraplength=260, justify="left")
        self.status.pack(side="left", padx=6)

    def close(self, text: str):
        self.yes_btn.configure(state="disabled", fg_color=T.CARD_HOVER, text_color=T.MUTED)
        self.no_btn.configure(state="disabled")
        self.status.configure(text=text, text_color=T.MUTED)


class SourcesCard(ctk.CTkFrame):
    def __init__(self, master, sources, on_click, wrap=540):
        super().__init__(master, fg_color="transparent")
        ctk.CTkLabel(self, text="Sources", text_color=T.FAINT, font=(T.FONT, 12)).pack(anchor="w", pady=(0, 2))
        for s in sources:
            lbl = ctk.CTkLabel(self, text=f"[{s.number}]  {s.title}", text_color=T.LINK, cursor="hand2", anchor="w",
                               justify="left", wraplength=wrap, font=(T.FONT, 12, "underline"))
            lbl.pack(fill="x")
            lbl.bind("<Button-1>", lambda e, u=s.url: on_click(u))


class Chip(ctk.CTkButton):
    def __init__(self, master, text, command):
        super().__init__(master, text=text, height=30, corner_radius=15, fg_color="transparent", border_width=1,
                         border_color=T.LINE, hover_color=T.CARD, text_color=T.MUTED, font=(T.FONT, 12),
                         command=command, width=10)
