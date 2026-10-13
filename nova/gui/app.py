"""Nova's main window.

Threading model (keeps things simple and race-free):
  * The window (Tk) runs on the main thread and only draws things.
  * ONE worker thread runs requests one at a time (brain.run).
  * When the worker needs you (a yes/no or a question), GuiChannel shows a
    card and the worker waits until you answer or it times out.
  * Hands-free listening runs on its own thread and just submits text.
"""
from __future__ import annotations
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from ..brain import Assistant, ConfirmAnswer, ConfirmRequest
from ..config import config_path, data_dir, load_config
from ..security import SingleInstance
from ..voice import HandsFree, Listener, Speaker, listen_once
from ..voice import models as voice_models
from .dialogs import ReviewDialog
from .help import HelpWindow
from .theme import (ACCENT, ACCENT_HOVER, BG, CARD, CARD_HOVER, DANGER, DANGER_BG, DANGER_HOVER, FONT, MUTED,
                    OK, OK_HOVER, PANEL, TEXT, USER_BUBBLE, WARN, WARN_BG)
from .widgets import ConfirmCard, Orb, SourcesCard

CONFIRM_TIMEOUT = 60
ASK_TIMEOUT = 120
QUICK_ACTIONS = [
    ("▶  YouTube", "open youtube on my personal account"),
    ("🎓  Classroom", "open google classroom on my school account"),
    ("🎵  Spotify", "open spotify"),
    ("📦  Unzip latest download", "extract the zip i just downloaded"),
    ("📁  Downloads", "open my downloads folder"),
]


class GuiChannel:
    """How the worker thread talks to you. Every method is safe to call from the worker."""

    def __init__(self, app: "NovaApp"):
        self.app = app

    def say(self, text, kind="reply", sources=None):
        self.app.after(0, lambda: self.app.show_reply(text, kind, sources or []))

    def progress(self, text, speak=True):
        self.app.after(0, lambda: self.app.show_progress(text, speak))

    def confirm(self, req: ConfirmRequest) -> ConfirmAnswer:
        box = {"ev": threading.Event(), "ans": None}
        self.app.after(0, lambda: self.app.show_confirm(req, box))
        if not box["ev"].wait(CONFIRM_TIMEOUT):
            self.app.after(0, self.app.expire_pending)
            return ConfirmAnswer(False, "timeout")
        return box["ans"]

    def ask(self, question: str) -> str | None:
        box = {"ev": threading.Event(), "ans": None}
        self.app.after(0, lambda: self.app.show_question(question, box))
        if not box["ev"].wait(ASK_TIMEOUT):
            self.app.after(0, self.app.expire_pending)
            return None
        return box["ans"]


class NovaApp(ctk.CTk):
    def __init__(self, cfg: dict, warnings: list[str], brain: Assistant | None = None):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.brain = brain or Assistant(cfg)
        self.name = self.brain.cfg.get("assistant_name", "Nova")
        vcfg = self.brain.cfg["voice"]
        self.speaker = Speaker(vcfg.get("rate", 185), vcfg.get("voice_index", 1))
        self.listener = Listener(vcfg.get("listen_timeout", 6))
        self.voice_on = tk.BooleanVar(value=vcfg.get("speak_replies", True))
        self.hands_free_on = tk.BooleanVar(value=False)
        self.handsfree: HandsFree | None = None
        self.channel = GuiChannel(self)
        self.jobs: queue.Queue = queue.Queue()
        self.busy = False
        self.pending: dict | None = None          # {"type": "confirm"/"ask", "box":..., "card":..., "req":...}
        self.ai_ready, self.ai_message = False, "Checking the AI brain…"
        self._listening = False
        self._help: HelpWindow | None = None

        self.title(f"{self.name} — Personal Assistant (v0.3)")
        self.geometry("1060x700")
        self.minsize(880, 560)
        self.configure(fg_color=BG)
        root = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(__file__), "..", ".."))
        icon = os.path.join(root, "assets", "nova.ico")
        if os.path.exists(icon):
            try:
                self.iconbitmap(icon)
            except tk.TclError:
                pass

        self._build_sidebar()
        self._build_main()
        self.bind("<Escape>", lambda e: self.stop_task(pause=False) if self.busy else self.toggle_pause())
        self.bind("<F1>", lambda e: self.open_help())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._worker, daemon=True, name="nova-worker").start()
        self.refresh_security_ui()
        self.check_ai()
        self.after(300, lambda: self._startup(warnings + self.brain.folder_warnings))
        if vcfg.get("hands_free") and voice_models.is_installed(self.brain.data_path):
            self.after(800, lambda: (self.hands_free_on.set(True), self.toggle_hands_free()))

    def _startup(self, warnings):
        self.show_reply(f"Hi, I'm {self.name}. Type, tap the mic, or turn on hands-free and say \"{self.name}\" before a command. "
                        "Press F1 or say 'help' to see everything I can do.", "reply", [])
        for w in warnings:
            self._bubble("⚠  Settings: " + w, mine=False, color=WARN_BG)
        bad = self.brain.account_problems()
        if bad:
            self._bubble(f"⚠  Your {' and '.join(bad)} account isn't linked to a real Chrome profile yet, so links "
                         "could open in the wrong account. Fix it in Help → Setup → 1. Your accounts.",
                         mine=False, color=WARN_BG)
        if self.brain.pending_changes:
            ReviewDialog(self)

    # ================================================================ layout
    def _build_sidebar(self):
        side = ctk.CTkFrame(self, width=244, fg_color=PANEL, corner_radius=0)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        ctk.CTkLabel(side, text=self.name.upper(), font=(FONT, 26, "bold"), text_color=TEXT).pack(pady=(20, 0))
        ctk.CTkLabel(side, text="personal assistant · v0.3", font=(FONT, 11), text_color=MUTED).pack()
        self.orb = Orb(side)
        self.orb.pack(pady=10)
        self.status = ctk.CTkLabel(side, text="Ready", font=(FONT, 12), text_color=MUTED)
        self.status.pack()
        self.shield = ctk.CTkLabel(side, text="", font=(FONT, 11))
        self.shield.pack()
        self.ai_label = ctk.CTkLabel(side, text="", font=(FONT, 11), cursor="hand2", wraplength=210)
        self.ai_label.pack(pady=(2, 0))
        self.ai_label.bind("<Button-1>", lambda e: self.open_help("Setup"))

        ctk.CTkLabel(side, text="QUICK ACTIONS", font=(FONT, 10, "bold"), text_color=MUTED).pack(anchor="w", padx=20, pady=(10, 4))
        for label, cmd in QUICK_ACTIONS:
            ctk.CTkButton(side, text=label, anchor="w", height=30, corner_radius=8, fg_color=CARD,
                          hover_color=CARD_HOVER, text_color=TEXT, font=(FONT, 12),
                          command=lambda c=cmd: self.submit(c, source="button")).pack(fill="x", padx=16, pady=2)

        bottom = ctk.CTkFrame(side, fg_color="transparent")
        bottom.pack(side="bottom", fill="x", padx=16, pady=12)
        ctk.CTkSwitch(bottom, text="Hands-free (say \"Nova\")", variable=self.hands_free_on, progress_color=ACCENT,
                      text_color=TEXT, command=self.toggle_hands_free).pack(anchor="w", pady=3)
        ctk.CTkSwitch(bottom, text="Speak replies", variable=self.voice_on, progress_color=ACCENT,
                      text_color=TEXT).pack(anchor="w", pady=3)
        self.review_btn = ctk.CTkButton(bottom, text="", height=30, fg_color=WARN, hover_color="#D98E10",
                                        text_color="#1A1A1A", command=lambda: ReviewDialog(self))
        self.pause_btn = ctk.CTkButton(bottom, text="", height=34, command=self.toggle_pause)
        self.pause_btn.pack(fill="x", pady=4)
        row = ctk.CTkFrame(bottom, fg_color="transparent")
        row.pack(fill="x")
        for text, cmd in (("Help", self.open_help), ("Settings", self.open_settings), ("Reload", self.reload_settings),
                          ("Log", self.open_log)):
            ctk.CTkButton(row, text=text, width=48, height=28, fg_color=ACCENT if text == "Help" else CARD,
                          hover_color=ACCENT_HOVER if text == "Help" else CARD_HOVER, font=(FONT, 11),
                          command=cmd).pack(side="left", padx=(0, 4), expand=True, fill="x")

    def _build_main(self):
        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.pack(side="left", fill="both", expand=True)
        if self.brain.elevated:
            ctk.CTkLabel(main, text="⚠  Nova is running as Administrator, so all actions are disabled. "
                                    "Close it and open it normally.", fg_color=DANGER, corner_radius=8,
                         text_color="white", wraplength=680).pack(fill="x", padx=18, pady=(14, 0), ipady=6)
        self.chat = ctk.CTkScrollableFrame(main, fg_color=BG)
        self.chat.pack(fill="both", expand=True, padx=18, pady=(14, 6))

        self.task_bar = ctk.CTkFrame(main, fg_color=PANEL, corner_radius=10)
        self.task_label = ctk.CTkLabel(self.task_bar, text="", text_color=TEXT, anchor="w", font=(FONT, 12))
        self.task_label.pack(side="left", padx=12, pady=6, fill="x", expand=True)
        ctk.CTkButton(self.task_bar, text="■  Stop", width=80, fg_color=DANGER, hover_color=DANGER_HOVER,
                      command=lambda: self.stop_task(pause=False)).pack(side="right", padx=8, pady=6)

        bar = ctk.CTkFrame(main, fg_color=PANEL, corner_radius=14)
        bar.pack(fill="x", padx=18, pady=(6, 18))
        self.input_bar = bar
        self.entry = ctk.CTkEntry(bar, placeholder_text="Ask or tell me anything… e.g. extract the zip I just downloaded",
                                  height=44, border_width=0, fg_color=PANEL, text_color=TEXT, font=(FONT, 14))
        self.entry.pack(side="left", fill="x", expand=True, padx=(12, 6), pady=6)
        self.entry.bind("<Return>", lambda e: self.submit(self.entry.get()))
        self.mic_btn = ctk.CTkButton(bar, text="🎤", width=44, height=40, corner_radius=20, fg_color=CARD,
                                     hover_color=CARD_HOVER, font=(FONT, 18), command=self.start_listening)
        self.mic_btn.pack(side="left", padx=4)
        ctk.CTkButton(bar, text="Send", width=80, height=40, corner_radius=20, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      command=lambda: self.submit(self.entry.get())).pack(side="left", padx=(4, 10))
        self.entry.focus()

    # ================================================================ chat drawing
    def _scroll(self):
        self.after(60, lambda: self.chat._parent_canvas.yview_moveto(1.0))

    def _bubble(self, text, mine, color=None, font_size=13, text_color=TEXT):
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=3)
        ctk.CTkLabel(row, text=text, wraplength=580, justify="left", anchor="w",
                     fg_color=color or (USER_BUBBLE if mine else CARD), corner_radius=12, text_color=text_color,
                     font=(FONT, font_size), padx=14, pady=8).pack(side="right" if mine else "left", padx=4)
        self._scroll()
        return row

    def _speak(self, text):
        if self.voice_on.get() and self.speaker.enabled:
            self.orb.set_state("speaking")
            self.speaker.say(text)
            self._watch_speaking()

    def _watch_speaking(self):
        if self.speaker.speaking.is_set():
            self.after(150, self._watch_speaking)
        else:
            self._idle()

    def show_reply(self, text, kind, sources):
        if kind == "help":
            self.open_help()
        color = {"alert": DANGER_BG, "info": None, "warning": WARN_BG}.get(kind)
        self._bubble(text, mine=False, color=color)
        if sources:
            row = ctk.CTkFrame(self.chat, fg_color="transparent")
            row.pack(fill="x", pady=(0, 4))
            SourcesCard(row, sources, self.open_source).pack(side="left", padx=4)
            self._scroll()
        if kind == "alert":
            self.bell()
            self.refresh_security_ui()
        self._speak(text)
        if self.handsfree and text.rstrip().endswith("?"):
            self.handsfree.expect_followup()
        if not self.busy:
            self._idle()

    def show_progress(self, text, speak):
        self.task_label.configure(text="⏳  " + text)
        self._bubble("›  " + text, mine=False, color=BG, font_size=12, text_color=MUTED)
        if speak:
            self._speak(text)

    def show_confirm(self, req, box):
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=4)
        card = ConfirmCard(row, req, lambda yes, via: self.answer_pending(yes, via))
        card.pack(side="left", padx=4)
        self.pending = {"type": "confirm", "box": box, "card": card, "req": req}
        self._scroll()
        self.bell()
        self.orb.set_state("listening")
        self.status.configure(text="Waiting for your OK")
        self._speak(f"Should I {req.summary[0].lower() + req.summary[1:]}?"
                    + (" Please click yes to allow it." if req.mode == "button" else ""))
        if self.handsfree and req.mode == "any":
            self.handsfree.expect_followup(CONFIRM_TIMEOUT)

    def show_question(self, question, box):
        self._bubble("❓  " + question, mine=False, color="#22314A")
        self.pending = {"type": "ask", "box": box}
        self.status.configure(text="Waiting for your answer")
        self.orb.set_state("listening")
        self._speak(question)
        if self.handsfree:
            self.handsfree.expect_followup(ASK_TIMEOUT)
        self.entry.focus()

    def answer_pending(self, value, via="button"):
        p = self.pending
        if not p:
            return
        self.pending = None
        if p["type"] == "confirm":
            p["card"].close(("Allowed" if value else "Declined") + f" ({via})")
            p["box"]["ans"] = ConfirmAnswer(bool(value), via)
        else:
            p["box"]["ans"] = value
        p["box"]["ev"].set()
        self.status.configure(text="Working…")
        self.orb.set_state("thinking")

    def expire_pending(self):
        p, self.pending = self.pending, None
        if p and p["type"] == "confirm":
            p["card"].close("Timed out — nothing was done")

    # ================================================================ requests
    def submit(self, text: str, source: str = "text"):
        text = (text or "").strip()
        if not text:
            return
        if source != "button":
            self.entry.delete(0, "end")
        self._bubble(text, mine=True)
        via = "voice" if source == "voice" else "typed"

        if self.pending:
            if self.pending["type"] == "confirm":
                yn = self.brain.interpret_yes_no(text)
                if yn is not None:
                    return self.answer_pending(yn, via)
                return self.show_reply("Please answer yes or no (or click a button).", "info", [])
            return self.answer_pending(text, via)
        if self.busy:
            if text.lower().strip(" .!") in ("stop", "cancel", "nova stop"):
                return self.stop_task(pause=False)
            return self.show_reply("I'm still working on your last request. Say or click Stop to cancel it.", "info", [])
        self.jobs.put((text, source))

    def _worker(self):
        while True:
            text, source = self.jobs.get()
            self.after(0, self._task_started)
            try:
                if text.startswith("\x00open_source:"):
                    self.brain.open_source_link(text.split(":", 1)[1], self.channel)
                else:
                    self.brain.run(text, self.channel, source=source)
            except Exception as e:      # last-resort safety net: never kill the worker
                self.channel.say(f"Something went wrong ({type(e).__name__}). I'm still running.", "info")
            self.after(0, self._task_finished)

    def _task_started(self):
        self.busy = True
        self.orb.set_state("thinking")
        self.status.configure(text="Working…")
        self.task_label.configure(text="⏳  Working…")
        self.task_bar.pack(fill="x", padx=18, before=self.input_bar)

    def _task_finished(self):
        self.busy = False
        self.task_bar.pack_forget()
        self.expire_pending()
        self.refresh_security_ui()

    def stop_task(self, pause=False):
        self.brain.cancel_current()
        self.speaker.stop_talking()
        if self.pending:
            self.answer_pending(False if self.pending["type"] == "confirm" else None, "button")
        if pause:
            self.toggle_pause()
        self.task_label.configure(text="Stopping…")

    def open_source(self, url):
        self._bubble(f"Open source: {url[:70]}", mine=True)
        if self.busy:
            return self.show_reply("I'm busy - try the link again in a moment.", "info", [])
        self.jobs.put(("\x00open_source:" + url, "button"))

    # ================================================================ voice
    def start_listening(self):
        if self._listening:
            return
        model = voice_models.model_dir(self.brain.data_path)
        offline = voice_models.is_installed(self.brain.data_path)
        if not offline and not self.listener.available:
            return self.show_reply("To talk to me, download the free voice model in Help → Setup.", "info", [])
        self._listening = True
        self.mic_btn.configure(fg_color=ACCENT)
        self.orb.set_state("listening")
        self.status.configure(text="Listening…")

        def work():
            text, err = listen_once(model) if offline else self.listener.listen_once()
            self.after(0, lambda: self._after_listen(text, err))
        threading.Thread(target=work, daemon=True).start()

    def _after_listen(self, text, err):
        self._listening = False
        self.mic_btn.configure(fg_color=CARD)
        if err:
            self.show_reply(err, "info", [])
        else:
            self.submit(text, source="voice")

    def toggle_hands_free(self):
        if self.hands_free_on.get():
            if not voice_models.is_installed(self.brain.data_path):
                self.hands_free_on.set(False)
                self.show_reply("Hands-free needs the free offline voice model first. I opened Help → Setup - "
                                "click 'Download voice model'.", "info", [])
                return self.open_help("Setup")
            self.handsfree = HandsFree(
                voice_models.model_dir(self.brain.data_path),
                on_command=lambda t: self.after(0, lambda: self.submit(t, source="voice")),
                on_wake=lambda: self.after(0, self._on_wake),
                on_stop=lambda: self.after(0, lambda: self.stop_task(pause=False)),
                on_error=lambda m: self.after(0, lambda: self._hands_free_error(m)),
                is_muted=lambda: self.speaker.speaking.is_set(),
                is_busy=lambda: self.busy,
                engine=self.brain.cfg["voice"].get("command_engine", "vosk"))
            self.handsfree.start()
            self.show_reply(f"Hands-free is on. Say \"{self.name}\" followed by what you need, e.g. \"{self.name}, open YouTube\".", "info", [])
        else:
            if self.handsfree:
                self.handsfree.stop()
            self.handsfree = None
            self.show_reply("Hands-free is off.", "info", [])
        self._idle()

    def _on_wake(self):
        self.bell()
        self.orb.set_state("wake")
        self.status.configure(text="Listening for your command…")
        self.after(8000, self._idle)

    def _hands_free_error(self, msg):
        self.hands_free_on.set(False)
        self.handsfree = None
        self.show_reply(msg, "info", [])

    # ================================================================ status
    def _idle(self):
        if self.busy or self.pending:
            return
        if self.brain.guard.paused or self.brain.elevated:
            self.orb.set_state("paused")
            self.status.configure(text="Actions blocked")
        elif self.handsfree:
            self.orb.set_state("idle")
            self.status.configure(text=f"Say \"{self.name}…\"")
        else:
            self.orb.set_state("idle")
            self.status.configure(text="Ready")

    def check_ai(self):
        def work():
            ok, msg = self.brain.ai_status()
            self.after(0, lambda: self.set_ai_status(ok, msg))
        threading.Thread(target=work, daemon=True).start()

    def set_ai_status(self, ok, msg):
        self.ai_ready, self.ai_message = ok, msg
        model = self.brain.cfg["ai"].get("model", "")
        self.ai_label.configure(text=f"🧠  AI brain: {model} ✓" if ok else "🧠  AI brain: not set up (click)",
                                text_color=OK if ok else WARN)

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

    # ================================================================ controls
    def toggle_pause(self):
        paused = not self.brain.guard.paused
        self.brain.set_paused(paused)
        if paused and self.pending:
            self.answer_pending(False if self.pending["type"] == "confirm" else None, "button")
        self.refresh_security_ui()
        self.show_reply("Safety pause is on. I won't do anything until you resume." if paused
                        else "Resumed. Ready when you are.", "info", [])

    def open_help(self, tab="What I can do"):
        if self._help is not None and self._help.winfo_exists():
            self._help.destroy()
        self._help = HelpWindow(self, tab)

    def open_settings(self):
        if hasattr(os, "startfile"):
            os.startfile(config_path())  # type: ignore[attr-defined]
        self.show_reply("I opened config.json. Save it, then press Reload. You'll be asked to approve the changes.",
                        "info", [])

    def reload_settings(self):
        if self.busy:
            return self.show_reply("Please wait until I finish the current task.", "info", [])
        cfg, warnings = load_config()
        self.brain.load(cfg)
        self.after_settings_change("Settings reloaded.")
        for w in warnings + self.brain.folder_warnings:
            self._bubble("⚠  Settings: " + w, mine=False, color=WARN_BG)
        if self.brain.pending_changes:
            ReviewDialog(self)

    def after_settings_change(self, msg):
        self.refresh_security_ui()
        self.check_ai()
        self.show_reply(msg, "info", [])

    def open_log(self):
        ok, msg = self.brain.audit.verify()
        self.show_reply(("✅ " if ok else "🛑 Log tampering detected: ") + msg, "info" if ok else "alert", [])
        if hasattr(os, "startfile") and os.path.exists(self.brain.audit.path):
            os.startfile(self.brain.audit.path)  # type: ignore[attr-defined]

    def _on_close(self):
        self.brain.cancel_current()
        if self.pending:
            self.answer_pending(False if self.pending["type"] == "confirm" else None, "button")
        if self.handsfree:
            self.handsfree.stop()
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
