"""Nova's window. Built with CustomTkinter for a modern dark look."""
from __future__ import annotations
import math
import os
import sys
import threading
import tkinter as tk

import customtkinter as ctk

from .brain import Assistant
from .config import config_path, load_config
from .voice import Listener, Speaker

# ---- palette ----
BG = "#0E1117"
PANEL = "#151A23"
CARD = "#1C2330"
ACCENT = "#7C5CFF"
ACCENT_HOVER = "#6A4BF0"
TEXT = "#E8EAF0"
MUTED = "#8A93A6"
USER_BUBBLE = "#2B2F6B"
DANGER = "#E5484D"
OK = "#30A46C"

QUICK_ACTIONS = [
    ("▶  YouTube", "open youtube on my personal account"),
    ("🎓  Classroom", "open google classroom on my school account"),
    ("🎵  Spotify", "open spotify"),
    ("✉  Gmail", "open gmail"),
    ("🔎  Google", "open google"),
]


class Orb(tk.Canvas):
    """Animated status orb: idle / listening / thinking / speaking / paused."""
    COLORS = {"idle": ACCENT, "listening": "#3DD6F5", "thinking": "#F5A623",
              "speaking": OK, "paused": DANGER}

    def __init__(self, master, size=120):
        super().__init__(master, width=size, height=size, bg=PANEL, highlightthickness=0)
        self.size, self.state, self._t = size, "idle", 0.0
        self._animate()

    def set_state(self, state: str):
        self.state = state

    def _animate(self):
        self.delete("all")
        c, s = self.COLORS.get(self.state, ACCENT), self.size
        speed = 0.25 if self.state in ("listening", "speaking") else 0.08
        self._t += speed
        pulse = (math.sin(self._t) + 1) / 2
        for i, alpha_r in enumerate((0.48, 0.40, 0.33)):
            r = s * alpha_r * (0.85 + 0.15 * pulse) if i == 0 else s * alpha_r
            width = 2 if i == 0 else 1
            self.create_oval(s/2 - r, s/2 - r, s/2 + r, s/2 + r, outline=c, width=width)
        core = s * 0.24 * (0.92 + 0.08 * pulse)
        self.create_oval(s/2 - core, s/2 - core, s/2 + core, s/2 + core, fill=c, outline="")
        self.after(40, self._animate)


class NovaApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.cfg = load_config()
        self.name = self.cfg.get("assistant_name", "Nova")
        self.brain = Assistant(self.cfg)
        vcfg = self.cfg["voice"]
        self.speaker = Speaker(vcfg.get("rate", 185), vcfg.get("voice_index", 1))
        self.listener = Listener(vcfg.get("listen_timeout", 6))
        self.voice_on = tk.BooleanVar(value=vcfg.get("speak_replies", True))
        self._listening = False

        self.title(f"{self.name} — Personal Assistant (prototype)")
        self.geometry("980x640")
        self.minsize(820, 520)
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
        self.after(300, lambda: self.say_bot(
            f"Hi, I'm {self.name}. Type or tap the mic and tell me what to open. Say 'help' for ideas."))

    # ---------------- layout ----------------
    def _build_sidebar(self):
        side = ctk.CTkFrame(self, width=230, fg_color=PANEL, corner_radius=0)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        ctk.CTkLabel(side, text=self.name.upper(), font=("Segoe UI", 26, "bold"),
                     text_color=TEXT).pack(pady=(26, 0))
        ctk.CTkLabel(side, text="personal assistant · v0.1", font=("Segoe UI", 11),
                     text_color=MUTED).pack()

        self.orb = Orb(side)
        self.orb.pack(pady=18)
        self.status = ctk.CTkLabel(side, text="Ready", font=("Segoe UI", 12), text_color=MUTED)
        self.status.pack()

        ctk.CTkLabel(side, text="QUICK ACTIONS", font=("Segoe UI", 10, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=20, pady=(20, 6))
        for label, cmd in QUICK_ACTIONS:
            ctk.CTkButton(side, text=label, anchor="w", height=34, corner_radius=8,
                          fg_color=CARD, hover_color="#252D3D", text_color=TEXT,
                          font=("Segoe UI", 13),
                          command=lambda c=cmd: self.submit(c)).pack(fill="x", padx=16, pady=3)

        bottom = ctk.CTkFrame(side, fg_color="transparent")
        bottom.pack(side="bottom", fill="x", padx=16, pady=16)
        ctk.CTkSwitch(bottom, text="Speak replies", variable=self.voice_on,
                      progress_color=ACCENT, text_color=TEXT).pack(anchor="w", pady=4)
        self.pause_btn = ctk.CTkButton(bottom, text="⏸  Pause actions (Esc)", height=34,
                                       fg_color=DANGER, hover_color="#C93C41",
                                       command=self.toggle_pause)
        self.pause_btn.pack(fill="x", pady=4)
        row = ctk.CTkFrame(bottom, fg_color="transparent")
        row.pack(fill="x")
        ctk.CTkButton(row, text="Settings", width=95, height=30, fg_color=CARD,
                      hover_color="#252D3D", command=self.open_settings).pack(side="left")
        ctk.CTkButton(row, text="Activity log", width=95, height=30, fg_color=CARD,
                      hover_color="#252D3D", command=self.open_log).pack(side="right")

    def _build_main(self):
        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.pack(side="left", fill="both", expand=True)

        self.chat = ctk.CTkScrollableFrame(main, fg_color=BG)
        self.chat.pack(fill="both", expand=True, padx=18, pady=(18, 6))

        self.confirm_bar = ctk.CTkFrame(main, fg_color=CARD, corner_radius=10)
        ctk.CTkLabel(self.confirm_bar, text="Nova needs your OK for this action",
                     text_color=TEXT).pack(side="left", padx=14, pady=8)
        ctk.CTkButton(self.confirm_bar, text="No", width=70, fg_color=DANGER,
                      hover_color="#C93C41", command=lambda: self._answer(False)).pack(side="right", padx=8)
        ctk.CTkButton(self.confirm_bar, text="Yes", width=70, fg_color=OK,
                      hover_color="#268A5B", command=lambda: self._answer(True)).pack(side="right")

        bar = ctk.CTkFrame(main, fg_color=PANEL, corner_radius=14)
        bar.pack(fill="x", padx=18, pady=(6, 18))
        self.input_bar = bar
        self.entry = ctk.CTkEntry(bar, placeholder_text="e.g. open google classroom on my school account",
                                  height=44, border_width=0, fg_color=PANEL, text_color=TEXT,
                                  font=("Segoe UI", 14))
        self.entry.pack(side="left", fill="x", expand=True, padx=(12, 6), pady=6)
        self.entry.bind("<Return>", lambda e: self.submit(self.entry.get()))
        self.mic_btn = ctk.CTkButton(bar, text="🎤", width=44, height=40, corner_radius=20,
                                     fg_color=CARD, hover_color="#252D3D", font=("Segoe UI", 18),
                                     command=self.start_listening)
        self.mic_btn.pack(side="left", padx=4)
        ctk.CTkButton(bar, text="Send", width=80, height=40, corner_radius=20, fg_color=ACCENT,
                      hover_color=ACCENT_HOVER, command=lambda: self.submit(self.entry.get())
                      ).pack(side="left", padx=(4, 10))
        self.entry.focus()

    # ---------------- chat ----------------
    def _bubble(self, text: str, mine: bool):
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=4)
        bubble = ctk.CTkLabel(row, text=text, wraplength=520, justify="left", anchor="w",
                              fg_color=USER_BUBBLE if mine else CARD, corner_radius=12,
                              text_color=TEXT, font=("Segoe UI", 13), padx=14, pady=9)
        bubble.pack(side="right" if mine else "left", padx=4)
        self.after(50, lambda: self.chat._parent_canvas.yview_moveto(1.0))

    def say_bot(self, text: str):
        self._bubble(text, mine=False)
        if self.voice_on.get() and self.speaker.enabled:
            self.orb.set_state("speaking")
            self.speaker.say(text)
            self.after(min(600 + 55 * len(text.split("\n")[0]), 6000), self._idle)
        else:
            self._idle()

    def _idle(self):
        if self.brain.guard.paused:
            self._set_status("paused", "Paused — actions blocked")
        else:
            self._set_status("idle", "Ready")

    def _set_status(self, state: str, text: str):
        self.orb.set_state(state)
        self.status.configure(text=text)

    # ---------------- actions ----------------
    def submit(self, text: str):
        text = (text or "").strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._bubble(text, mine=True)

        if self.brain.awaiting_confirm:
            low = text.lower()
            if low in ("yes", "y", "yeah", "yep", "sure", "ok", "okay", "do it"):
                return self._answer(True, echo=False)
            if low in ("no", "n", "nope", "cancel", "stop"):
                return self._answer(False, echo=False)

        self._set_status("thinking", "Working…")
        threading.Thread(target=self._worker, args=(text,), daemon=True).start()

    def _worker(self, text: str):
        reply = self.brain.handle(text)
        self.after(0, lambda: self._show_reply(reply))

    def _show_reply(self, reply):
        self.say_bot(reply.text)
        if reply.awaiting_confirm:
            self.confirm_bar.pack(fill="x", padx=18, before=self.input_bar)
        else:
            self.confirm_bar.pack_forget()

    def _answer(self, yes: bool, echo: bool = True):
        if echo:
            self._bubble("Yes" if yes else "No", mine=True)
        self.confirm_bar.pack_forget()
        self.say_bot(self.brain.confirm(yes).text)

    def start_listening(self):
        if self._listening:
            return
        if not self.listener.available:
            return self.say_bot("Voice input isn't set up. Install SpeechRecognition and PyAudio, or just type.")
        self._listening = True
        self.mic_btn.configure(fg_color=ACCENT)
        self._set_status("listening", "Listening…")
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
            self.submit(text)

    def toggle_pause(self):
        g = self.brain.guard
        g.paused = not g.paused
        if g.paused:
            self.pause_btn.configure(text="▶  Resume actions", fg_color=OK, hover_color="#268A5B")
            self.say_bot("Safety pause is on. I won't open anything until you resume.")
        else:
            self.pause_btn.configure(text="⏸  Pause actions (Esc)", fg_color=DANGER, hover_color="#C93C41")
            self.say_bot("Resumed. Ready when you are.")

    def open_settings(self):
        # Opens config.json in Notepad. A full settings screen is on the roadmap.
        os.startfile(config_path()) if hasattr(os, "startfile") else None
        self.say_bot("I opened config.json. Save it, then restart me to apply changes.")

    def open_log(self):
        path = self.brain.guard.log_file
        if not os.path.exists(path):
            open(path, "a").close()
        os.startfile(path) if hasattr(os, "startfile") else None

    def _on_close(self):
        self.speaker.stop()
        self.destroy()


def run():
    NovaApp().mainloop()
