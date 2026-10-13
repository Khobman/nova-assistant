"""Review dialog for settings changed outside Nova."""
from __future__ import annotations
from tkinter import messagebox

import customtkinter as ctk

from . import theme as T
from .theme import BG, CARD, CARD_HOVER, DANGER, DANGER_HOVER, FONT, MONO, MUTED, OK, OK_HOVER, PANEL, TEXT, WARN


class ReviewDialog(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Review settings changes")
        self.geometry("640x460")
        self.configure(fg_color=BG)
        self.transient(app)
        self.after(50, self.grab_set)

        ctk.CTkLabel(self, text="⚠  Your settings were changed outside Nova", font=(T.FONT, 17, "bold"),
                     text_color=WARN).pack(anchor="w", padx=20, pady=(18, 4))
        ctk.CTkLabel(self, text="These changes are ON HOLD and not being used. Only approve them if you made "
                                "them yourself. If you didn't, reject them and run a virus scan.",
                     wraplength=590, justify="left", text_color=MUTED).pack(anchor="w", padx=20)
        box = ctk.CTkScrollableFrame(self, fg_color=PANEL)
        box.pack(fill="both", expand=True, padx=20, pady=12)
        for ch in app.brain.pending_changes:
            ctk.CTkLabel(box, text="•  " + ch.describe(), wraplength=560, justify="left", anchor="w",
                         text_color=TEXT, font=(T.MONO, 12)).pack(fill="x", anchor="w", pady=3)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 18))
        ctk.CTkButton(row, text="Decide later", fg_color=CARD, hover_color=CARD_HOVER,
                      command=self.destroy).pack(side="left")
        ctk.CTkButton(row, text="Approve — I made these", fg_color=OK, hover_color=OK_HOVER,
                      command=self._approve).pack(side="right")
        ctk.CTkButton(row, text="Reject & undo", fg_color=DANGER, hover_color=DANGER_HOVER,
                      command=self._reject).pack(side="right", padx=8)

    def _approve(self):
        if messagebox.askyesno("Approve changes", "Are you sure you made these changes yourself?", parent=self):
            self.app.after_settings_change(self.app.brain.approve_changes())
            self.destroy()

    def _reject(self):
        self.app.after_settings_change(self.app.brain.reject_changes())
        self.destroy()
