"""Nova's window. Built with CustomTkinter for a modern dark look.

All assistant calls run on the window's own thread (they're fast), so two
requests or confirmations can never race each other. Only microphone
listening runs in the background.
"""
from __future__ import annotations
import math
import os
import sys
import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from .brain import Assistant
from .config import config_path, data_dir, load_config
from .security import CONFIRM_BUTTON, SingleInstance
from .voice import Listener, Speaker

# ---- palette ----
BG = "#0E1117"
PANEL = "#151A23"
CARD = "#1C2330"
CARD_HOVER = "#252D3D"
ACCENT = "#7C5CFF"
ACCENT_HOVER = "#6A4BF0"
TEXT = "#E8EAF0"
MUTED = "#8A93A6"
USER_BUBBLE = "#2B2F6B"
DANGER = "#E5484D"
DANGER_HOVER = "#C93C41"
OK = "#30A46C"
OK_HOVER = "#268A5B"
WARN = "#F5A623"
WARN_BG = "#3A2A10"

QUICK_ACTIONS = [
    ("▶  YouTube", "open youtube on my personal account"),
    ("🎓  Classroom", "open google classroom on my school account"),
    ("🎵  Spotify", "open spotify"),
    ("✉  Gmail", "open gmail"),
    ("🔎  Google", "open google"),
]


class Orb(tk.Canvas):
    """Animated status orb: idle / listening / thinking / speaking / paused."""
    COLORS = {"idle": ACCENT, "listening": "#3DD6F5", "thinking": WARN, "speaking": OK, "paused": DANGER}

    def __init__(self, master, size=120):
        super().__init__(master, width=size, height=size, bg=PANEL, highlightthickness=0)
        self.size, self.state, self._t = size, "idle", 0.0
        self._animate()

    def set_state(self, state: str):
        self.state = state

    def _animate(self):
        self.delete("all")
        c, s = self.COLORS.get(self.state, ACCENT), self.size
        self._t += 0.25 if self.state in ("listening", "speaking") else 0.08
        pulse = (math.sin(self._t) + 1) / 2
        for i, frac in enumerate((0.48, 0.40, 0.33)):
            r = s * frac * (0.85 + 0.15 * pulse) if i == 0 else s * frac
            self.create_oval(s/2 - r, s/2 - r, s/2 + r, s/2 + r, outline=c, width=2 if i == 0 else 1)
        core = s * 0.24 * (0.92 + 0.08 * pulse)
        self.create_oval(s/2 - core, s/2 - core, s/2 + core, s/2 + core, fill=c, outline="")
        self.after(40, self._animate)


class ReviewDialog(ctk.CTkToplevel):
    """Shows config changes made outside Nova and asks you to approve or reject them."""

    def __init__(self, app: "NovaApp"):
        super().__init__(app)
        self.app = app
        self.title("Review settings changes")
        self.geometry("620x440")
        self.configure(fg_color=BG)
        self.transient(app)
        self.grab_set()

        ctk.CTkLabel(self, text="⚠  Your settings were changed outside Nova", font=("Segoe UI", 17, "bold"),
                     text_color=WARN).pack(anchor="w", padx=20, pady=(18, 4))
        ctk.CTkLabel(self, text="These changes are ON HOLD and not being used. Only approve them if you made "
                                "them yourself. If you didn't, reject them and run a virus scan.",
                     wraplength=570, justify="left", text_color=MUTED).pack(anchor="w", padx=20)

        box = ctk.CTkScrollableFrame(self, fg_color=PANEL)
        box.pack(fill="both", expand=True, padx=20, pady=12)
        for ch in app.brain.pending_changes:
            ctk.CTkLabel(box, text="•  " + ch.describe(), wraplength=540, justify="left", anchor="w",
                         text_color=TEXT, font=("Consolas", 12)).pack(fill="x", anchor="w", pady=3)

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
            self.app.say_bot(self.app.brain.approve_changes())
            self.app.refresh_security_ui()
            self.destroy()

    def _reject(self):
        self.app.say_bot(self.app.brain.reject_changes())
        self.app.refresh_security_ui()
        self.destroy()


class NovaApp(ctk.CTk):
    def __init__(self, cfg: dict, warnings: list[str]):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.brain = Assistant(cfg)
        self.name = self.brain.cfg.get("assistant_name", "Nova")
        vcfg = self.brain.cfg["voice"]
        self.speaker = Speaker(vcfg.get("rate", 185), vcfg.get("voice_index", 1))
        self.listener = Listener(vcfg.get("listen_timeout", 6))
        self.voice_on = tk.BooleanVar(value=vcfg.get("speak_replies", True))
        self._listening = False
        self._confirm_id: int | None = None

        self.title(f"{self.name} — Personal Assistant (v0.2)")
        self.geometry("1000x660")
        self.minsize(840, 540)
        self.configure(fg_color=BG)
        root = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(__file__), ".."))
        icon = os.path.join(root, "assets", "nova.ico")
        if os.path.exists(icon):
            try:
                self.iconbitmap(icon)
            except tk.TclError:
                pass

        self._build_sidebar()
        self._build_main()
        self.bind("<Escape>", lambda e: self.toggle_pause())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.refresh_security_ui()
        self.after(300, lambda: self._startup(warnings))

    def _startup(self, warnings: list[str]):
        self.say_bot(f"Hi, I'm {self.name}. Type or tap the mic and tell me what to open. Say 'help' for ideas.")
        for w in warnings:
            self._bubble("⚠  Settings: " + w, mine=False, color=WARN_BG)
        if self.brain.pending_changes:
            ReviewDialog(self)

    # ---------------- layout ----------------
    def _build_sidebar(self):
        side = ctk.CTkFrame(self, width=236, fg_color=PANEL, corner_radius=0)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        ctk.CTkLabel(side, text=self.name.upper(), font=("Segoe UI", 26, "bold"), text_color=TEXT).pack(pady=(24, 0))
        ctk.CTkLabel(side, text="personal assistant · v0.2", font=("Segoe UI", 11), text_color=MUTED).pack()
        self.orb = Orb(side)
        self.orb.pack(pady=14)
        self.status = ctk.CTkLabel(side, text="Ready", font=("Segoe UI", 12), text_color=MUTED)
        self.status.pack()
        self.shield = ctk.CTkLabel(side, text="", font=("Segoe UI", 11))
        self.shield.pack(pady=(2, 0))

        ctk.CTkLabel(side, text="QUICK ACTIONS", font=("Segoe UI", 10, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=20, pady=(14, 6))
        for label, cmd in QUICK_ACTIONS:
            ctk.CTkButton(side, text=label, anchor="w", height=32, corner_radius=8, fg_color=CARD,
                          hover_color=CARD_HOVER, text_color=TEXT, font=("Segoe UI", 13),
                          command=lambda c=cmd: self.submit(c, source="button")).pack(fill="x", padx=16, pady=2)

        bottom = ctk.CTkFrame(side, fg_color="transparent")
        bottom.pack(side="bottom", fill="x", padx=16, pady=14)
        ctk.CTkSwitch(bottom, text="Speak replies", variable=self.voice_on, progress_color=ACCENT,
                      text_color=TEXT).pack(anchor="w", pady=4)
        self.review_btn = ctk.CTkButton(bottom, text="", height=30, fg_color=WARN, hover_color="#D98E10",
                                        text_color="#1A1A1A", command=lambda: ReviewDialog(self))
        self.pause_btn = ctk.CTkButton(bottom, text="", height=34, command=self.toggle_pause)
        self.pause_btn.pack(fill="x", pady=4)
        row = ctk.CTkFrame(bottom, fg_color="transparent")
        row.pack(fill="x")
        for text, cmd, side_ in (("Settings", self.open_settings, "left"), ("Reload", self.reload_settings, "left"),
                                 ("Log", self.open_log, "right")):
            ctk.CTkButton(row, text=text, width=64, height=28, fg_color=CARD, hover_color=CARD_HOVER,
                          command=cmd).pack(side=side_, padx=(0, 4) if side_ == "left" else 0)

    def _build_main(self):
        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.pack(side="left", fill="both", expand=True)

        if self.brain.elevated:
            ctk.CTkLabel(main, text="⚠  Nova is running as Administrator, so all actions are disabled. "
                                    "Close it and open it normally.", fg_color=DANGER, corner_radius=8,
                         text_color="white", wraplength=640).pack(fill="x", padx=18, pady=(14, 0), ipady=6)

        self.chat = ctk.CTkScrollableFrame(main, fg_color=BG)
        self.chat.pack(fill="both", expand=True, padx=18, pady=(14, 6))

        self.confirm_bar = ctk.CTkFrame(main, fg_color=CARD, corner_radius=10)
        self.confirm_label = ctk.CTkLabel(self.confirm_bar, text="", text_color=TEXT)
        self.confirm_label.pack(side="left", padx=14, pady=8)
        ctk.CTkButton(self.confirm_bar, text="No", width=70, fg_color=DANGER, hover_color=DANGER_HOVER,
                      command=lambda: self._answer(False, "button")).pack(side="right", padx=8)
        ctk.CTkButton(self.confirm_bar, text="Yes", width=70, fg_color=OK, hover_color=OK_HOVER,
                      command=lambda: self._answer(True, "button")).pack(side="right")

        bar = ctk.CTkFrame(main, fg_color=PANEL, corner_radius=14)
        bar.pack(fill="x", padx=18, pady=(6, 18))
        self.input_bar = bar
        self.entry = ctk.CTkEntry(bar, placeholder_text="e.g. open google classroom on my school account",
                                  height=44, border_width=0, fg_color=PANEL, text_color=TEXT, font=("Segoe UI", 14))
        self.entry.pack(side="left", fill="x", expand=True, padx=(12, 6), pady=6)
        self.entry.bind("<Return>", lambda e: self.submit(self.entry.get()))
        self.mic_btn = ctk.CTkButton(bar, text="🎤", width=44, height=40, corner_radius=20, fg_color=CARD,
                                     hover_color=CARD_HOVER, font=("Segoe UI", 18), command=self.start_listening)
        self.mic_btn.pack(side="left", padx=4)
        ctk.CTkButton(bar, text="Send", width=80, height=40, corner_radius=20, fg_color=ACCENT,
                      hover_color=ACCENT_HOVER, command=lambda: self.submit(self.entry.get())).pack(side="left", padx=(4, 10))
        self.entry.focus()

    # ---------------- security UI ----------------
    def refresh_security_ui(self):
        g = self.brain.guard
        if g.paused:
            self.pause_btn.configure(text="▶  Resume actions", fg_color=OK, hover_color=OK_HOVER)
        else:
            self.pause_btn.configure(text="⏸  Pause actions (Esc)", fg_color=DANGER, hover_color=DANGER_HOVER)
        n = len(self.brain.pending_changes)
        if n:
            self.review_btn.configure(text=f"⚠  Review {n} settings change{'s' if n > 1 else ''}")
            self.review_btn.pack(fill="x", pady=4, before=self.pause_btn)
        else:
            self.review_btn.pack_forget()
        if self.brain.elevated:
            self.shield.configure(text="🛡  Admin mode — locked", text_color=DANGER)
        elif g.paused:
            self.shield.configure(text="🛡  Paused", text_color=DANGER)
        elif n:
            self.shield.configure(text="🛡  Changes on hold", text_color=WARN)
        else:
            self.shield.configure(text="🛡  Protected", text_color=OK)
        self._idle()

    # ---------------- chat ----------------
    def _bubble(self, text: str, mine: bool, color: str | None = None):
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=4)
        ctk.CTkLabel(row, text=text, wraplength=540, justify="left", anchor="w",
                     fg_color=color or (USER_BUBBLE if mine else CARD), corner_radius=12, text_color=TEXT,
                     font=("Segoe UI", 13), padx=14, pady=9).pack(side="right" if mine else "left", padx=4)
        self.after(50, lambda: self.chat._parent_canvas.yview_moveto(1.0))

    def say_bot(self, text: str, color: str | None = None):
        self._bubble(text, mine=False, color=color)
        if self.voice_on.get() and self.speaker.enabled:
            self.orb.set_state("speaking")
            self.speaker.say(text)
            self.after(min(600 + 55 * len(text.split("\n")[0]), 6000), self._idle)
        else:
            self._idle()

    def _idle(self):
        if self.brain.guard.paused or self.brain.elevated:
            self.orb.set_state("paused")
            self.status.configure(text="Actions blocked")
        else:
            self.orb.set_state("idle")
            self.status.configure(text="Ready")

    # ---------------- requests ----------------
    def submit(self, text: str, source: str = "text"):
        text = (text or "").strip()
        if not text:
            return
        if source != "button":
            self.entry.delete(0, "end")
        self._bubble(text, mine=True)

        if self.brain.awaiting_confirm:
            yn = self.brain.interpret_yes_no(text)
            if yn is not None:
                return self._answer(yn, via="voice" if source == "voice" else "typed", echo=False)

        self._show_reply(self.brain.handle(text, source=source))

    def _show_reply(self, reply):
        if reply.alert:
            self.say_bot(reply.text)
            self.say_bot("🛑  " + reply.alert, color="#4A1518")
            self.refresh_security_ui()
            self.bell()
        else:
            self.say_bot(reply.text, color=WARN_BG if reply.warnings else None)
        if reply.awaiting_confirm:
            self._confirm_id = reply.action_id
            self.confirm_label.configure(
                text="Click Yes to allow this" if reply.confirm_mode == CONFIRM_BUTTON else "Nova needs your OK")
            self.confirm_bar.pack(fill="x", padx=18, before=self.input_bar)
        else:
            self._confirm_id = None
            self.confirm_bar.pack_forget()

    def _answer(self, yes: bool, via: str, echo: bool = True):
        if echo:
            self._bubble("Yes" if yes else "No", mine=True)
        self._show_reply(self.brain.confirm(yes, via=via, action_id=self._confirm_id))

    # ---------------- voice ----------------
    def start_listening(self):
        if self._listening:
            return
        if not self.listener.available:
            return self.say_bot("Voice input isn't set up. Install SpeechRecognition and PyAudio, or just type.")
        self._listening = True
        self.mic_btn.configure(fg_color=ACCENT)
        self.orb.set_state("listening")
        self.status.configure(text="Listening…")
        threading.Thread(target=self._listen_worker, daemon=True).start()

    def _listen_worker(self):
        text, err = self.listener.listen_once()
        self.after(0, lambda: self._after_listen(text, err))

    def _after_listen(self, text, err):
        self._listening = False
        self.mic_btn.configure(fg_color=CARD)
        if err:
            self.say_bot(err)
        else:
            self.submit(text, source="voice")

    # ---------------- controls ----------------
    def toggle_pause(self):
        paused = not self.brain.guard.paused
        self.brain.set_paused(paused)
        self.confirm_bar.pack_forget()
        self.refresh_security_ui()
        self.say_bot("Safety pause is on. I won't open anything until you resume." if paused
                     else "Resumed. Ready when you are.")

    def open_settings(self):
        if hasattr(os, "startfile"):
            os.startfile(config_path())  # type: ignore[attr-defined]
        self.say_bot("I opened config.json. Save it, then press Reload. You'll be asked to approve the changes.")

    def reload_settings(self):
        cfg, warnings = load_config()
        self.brain.load(cfg)
        self.confirm_bar.pack_forget()
        self.refresh_security_ui()
        self.say_bot("Settings reloaded.")
        for w in warnings:
            self._bubble("⚠  Settings: " + w, mine=False, color=WARN_BG)
        if self.brain.pending_changes:
            ReviewDialog(self)

    def open_log(self):
        ok, msg = self.brain.audit.verify()
        self.say_bot(("✅ " if ok else "🛑 Log tampering detected: ") + msg, color=None if ok else "#4A1518")
        if hasattr(os, "startfile") and os.path.exists(self.brain.audit.path):
            os.startfile(self.brain.audit.path)  # type: ignore[attr-defined]

    def _on_close(self):
        self.speaker.stop()
        self.destroy()


def run():
    lock = SingleInstance(data_dir())
    if not lock.acquire():
        tk.Tk().withdraw()
        messagebox.showinfo("Nova", "Nova is already running.")
        return
    try:
        cfg, warnings = load_config()
        NovaApp(cfg, warnings).mainloop()
    finally:
        lock.release()
