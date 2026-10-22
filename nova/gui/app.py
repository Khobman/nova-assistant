"""Nova's main window.

Layout (top to bottom):
  top bar   wordmark, Hands-free and Voice switches, Pause, Settings, Help, menu
  hero      the star; a greeting and a big live clock; what Nova heard; live pills (timers, the song playing)
  chat      the conversation, in one calm centred column
  dock      quick chips, the text box, the mic and Send

Threading model (keeps things simple and race-free):
  * The window (Tk) runs on the main thread and only draws things.
  * ONE worker thread runs requests one at a time (brain.run).
  * When the worker needs you (a yes/no or a question), GuiChannel shows a
    card and the worker waits until you answer or it times out.
  * Voice (push-to-talk, hands-free and the talk shortcut) runs on its own threads and just submits text.
  * A one-second tick on the window thread fires timers/reminders and updates the clock and pills.
"""
from __future__ import annotations
import datetime as dt
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from ..brain import Assistant, ConfirmAnswer, ConfirmRequest
from ..config import config_path, data_dir, load_config
from ..security import SingleInstance
from ..voice import HandsFree, SpeechRecognizer, Transcriber, build_prompt, record_once
from ..voice import models as voice_models
from ..version import __version__ as VERSION
from ..voice.tts import make_speaker
from . import sound
from . import theme as T
from .alert import AlertCard
from .dialogs import ReviewDialog
from .help import HelpWindow
from .star import Star
from .widgets import Chip, ConfirmCard, PictureCard, Pill, SourcesCard
from ..proc import clean_launch

CONFIRM_TIMEOUT = 60
ASK_TIMEOUT = 120
FOLLOW_UP_SECONDS = 7
CHIPS = [
    ("What's on my screen?", "what's on my screen"),
    ("10 minute timer", "set a timer for 10 minutes"),
    ("Weather", "what's the weather"),
    ("Play my liked songs", "play my liked songs"),
    ("Pause", "pause"),
    ("Next song", "next song"),
]
QUICK_INTENTS = {"open_site", "open_app", "search", "youtube_search", "search_in", "media", "settings", "switch",
                 "list_windows", "chat", "undo", "extract_latest_zip", "open_folder", "find_files",
                 "media_site", "spotify_play", "spotify_control", "youtube_play", "stream_play", "pick_on_page",
                 "video_control", "correction", "teach", "set_timer", "set_reminder", "set_alarm", "list_reminders",
                 "cancel_reminder", "remember", "recall", "forget_memory", "look_at_screen", "weather", "now_playing"}
DISMISS = {"stop", "done", "dismiss", "ok", "okay", "thanks", "thank you", "got it", "turn it off", "shut up",
           "stop it", "i'm up", "im up", "cancel", "nova stop", "stop nova", "stop the alarm", "stop the timer"}


class GuiChannel:
    """How the worker thread talks to you. Every method is safe to call from the worker."""

    def __init__(self, app: "NovaApp"):
        self.app = app

    def say(self, text, kind="reply", sources=None):
        self.app.after(0, lambda: self.app.show_reply(text, kind, sources or []))

    def progress(self, text, speak=True):
        self.app.after(0, lambda: self.app.show_progress(text, speak))

    def picture(self, png: bytes, caption: str):
        self.app.after(0, lambda: self.app.show_picture(png, caption))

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
    def __init__(self, cfg: dict, warnings: list[str], brain: Assistant | None = None, start_hidden: bool = False):
        super().__init__()
        T.init_fonts()
        ctk.set_appearance_mode("dark")
        self.brain = brain or Assistant(cfg)
        self.name = self.brain.cfg.get("assistant_name", "Nova")
        vcfg = self.brain.cfg["voice"]
        self.speaker = make_speaker(vcfg, self.brain.data_path)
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
        self._settings = None
        self._wrap = 600
        self._last_source = "text"
        self._followup_after_speech = False
        self.alerts: list[AlertCard] = []
        self._pills: dict[str, Pill] = {}
        self._pill_sig = None
        self._now_playing: tuple[str, str] | None = None
        self._tick_n = 0
        self.hotkey = None
        self._hotkey_error: str | None = None
        self.tray = None
        self._told_tray = False
        self._hidden = False

        self._install_error_log()
        self.title(self.name)
        self.geometry("1100x780")
        self.minsize(780, 580)
        self.configure(fg_color=T.NIGHT)
        root = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(__file__), "..", ".."))
        self._icon_ico = os.path.join(root, "assets", "nova.ico")
        self._icon_png = os.path.join(root, "assets", "nova.png")
        if os.path.exists(self._icon_ico):
            try:
                self.iconbitmap(self._icon_ico)
            except tk.TclError:
                pass

        self._build_topbar()
        self._build_hero()
        self._build_dock()
        self._build_chat()
        self.bind("<Escape>", lambda e: self.stop_task(pause=False) if self.busy else self.toggle_pause())
        self.bind("<F1>", lambda e: self.open_help())
        self.bind("<Control-comma>", lambda e: self.open_settings())
        self.bind("<Control-space>", lambda e: self.start_listening())
        self.bind("<Configure>", self._on_resize)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._worker, daemon=True, name="nova-worker").start()
        self.refresh_security_ui()
        self.check_ai()
        self.apply_hotkey()
        self._start_tray()
        self.after(300, lambda: self._startup(warnings + self.brain.folder_warnings))
        self.after(1000, self._tick)
        self.pending_update: object | None = None              # a newer signed release, once found
        self._update_busy = False
        self.after(20_000, self._auto_check_updates)
        if vcfg.get("hands_free") and self.voice_ready:
            self.after(800, lambda: (self.hands_free_on.set(True), self.toggle_hands_free()))
        elif self.voice_ready:
            self.after(1500, self._preload_speech)
        if start_hidden and self.tray and self.tray.ok:
            self.withdraw()
            self._hidden = True

    def _install_error_log(self):
        """The packaged app has no console, so unexpected errors go to logs\\errors.log (never shown as pop-ups)."""
        import traceback
        path = os.path.join(self.brain.data_path, "logs", "errors.log")

        def write(kind, exc_type, exc, tb):
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                if os.path.exists(path) and os.path.getsize(path) > 512_000:
                    os.replace(path, path + ".old")
                with open(path, "a", encoding="utf-8") as f:
                    f.write(f"--- {dt.datetime.now():%Y-%m-%d %H:%M:%S} {kind} (v{VERSION})\n")
                    f.write("".join(traceback.format_exception(exc_type, exc, tb)))
            except OSError:
                pass
        self.report_callback_exception = lambda et, e, tb: write("window", et, e, tb)
        threading.excepthook = lambda a: write(f"thread {getattr(a.thread, 'name', '')}", a.exc_type, a.exc_value,
                                               a.exc_traceback)

    # ================================================================ layout
    def _build_topbar(self):
        bar = ctk.CTkFrame(self, fg_color=T.NIGHT, corner_radius=0, height=52)
        bar.pack(fill="x", padx=22, pady=(12, 0))
        ctk.CTkLabel(bar, text=self.name, font=(T.DISPLAY, 22, "bold"), text_color=T.TEXT).pack(side="left")
        ctk.CTkLabel(bar, text=f"  {VERSION}", font=(T.NUM, 12), text_color=T.FAINT).pack(side="left", pady=(6, 0))

        self.menu_btn = ctk.CTkButton(bar, text="⋯", width=38, height=32, corner_radius=16, fg_color="transparent",
                                      hover_color=T.CARD, text_color=T.MUTED, font=(T.FONT, 18),
                                      command=self._open_menu)
        self.menu_btn.pack(side="right")
        ctk.CTkButton(bar, text="Help", width=60, height=32, corner_radius=16, fg_color="transparent",
                      hover_color=T.CARD, text_color=T.MUTED, font=(T.FONT, 12), command=self.open_help
                      ).pack(side="right", padx=2)
        ctk.CTkButton(bar, text="Settings", width=78, height=32, corner_radius=16, fg_color="transparent",
                      border_width=1, border_color=T.LINE, hover_color=T.CARD, text_color=T.TEXT,
                      font=(T.FONT, 12), command=self.open_settings).pack(side="right", padx=6)
        self.pause_btn = ctk.CTkButton(bar, text="", width=96, height=32, corner_radius=16, font=(T.FONT, 12),
                                       command=self.toggle_pause)
        self.pause_btn.pack(side="right", padx=6)
        self.review_btn = ctk.CTkButton(bar, text="", height=32, corner_radius=16, fg_color=T.WARN,
                                        hover_color="#E8A23A", text_color=T.GOLD_INK, font=(T.FONT, 12, "bold"),
                                        command=lambda: ReviewDialog(self))
        ctk.CTkSwitch(bar, text="Speak replies", variable=self.voice_on, progress_color=T.GOLD, button_color=T.TEXT,
                      text_color=T.MUTED, font=(T.FONT, 12),
                      command=lambda: self._save_pref("voice", "speak_replies", self.voice_on.get())
                      ).pack(side="right", padx=10)
        ctk.CTkSwitch(bar, text="Hands-free", variable=self.hands_free_on, progress_color=T.CYAN, button_color=T.TEXT,
                      text_color=T.MUTED, font=(T.FONT, 12), command=self.toggle_hands_free).pack(side="right", padx=4)

        self.menu = tk.Menu(self, tearoff=0, bg=T.CARD, fg=T.TEXT, activebackground=T.CARD_HOVER,
                            activeforeground=T.TEXT, bd=0, font=(T.FONT, 11))
        self.menu.add_command(label="Settings", command=self.open_settings)
        self.menu.add_command(label="Edit settings file", command=self.open_settings_file)
        self.menu.add_command(label="Reload settings", command=self.reload_settings)
        self.menu.add_command(label="Activity log", command=self.open_log)
        self.menu.add_separator()
        self.menu.add_command(label="Start a new conversation", command=lambda: self.submit("new conversation", "button"))
        self.menu.add_command(label="Quit Nova", command=self.quit_app)

    def _build_hero(self):
        hero = ctk.CTkFrame(self, fg_color=T.NIGHT, corner_radius=0)
        hero.pack(fill="x", padx=22, pady=(2, 0))
        self.star = Star(hero, size=128, bg=T.NIGHT)
        self.star.pack(side="left")
        right = ctk.CTkFrame(hero, fg_color="transparent")
        right.pack(side="right", anchor="n", pady=(22, 0))
        self.clock = ctk.CTkLabel(right, text="", font=(T.NUM, 40), text_color=T.TEXT, anchor="e")
        self.clock.pack(anchor="e")
        self.date = ctk.CTkLabel(right, text="", font=(T.FONT, 13), text_color=T.MUTED, anchor="e")
        self.date.pack(anchor="e")

        col = ctk.CTkFrame(hero, fg_color="transparent")
        col.pack(side="left", fill="both", expand=True, padx=(8, 12))
        self.greeting = ctk.CTkLabel(col, text="", font=(T.DISPLAY, 15), text_color=T.MUTED, anchor="w")
        self.greeting.pack(fill="x", pady=(20, 0))
        self.status = ctk.CTkLabel(col, text="Ready", font=(T.FONT, 13), text_color=T.MUTED, anchor="w")
        self.heard = ctk.CTkLabel(col, text="", font=(T.DISPLAY, 21), text_color=T.TEXT, anchor="w", justify="left",
                                  wraplength=600)
        self.status.pack(fill="x", pady=(2, 0))
        self.pill_row = ctk.CTkFrame(col, fg_color="transparent", height=30)
        self.pill_row.pack(fill="x", pady=(8, 0))
        facts = ctk.CTkFrame(col, fg_color="transparent")
        facts.pack(fill="x", pady=(8, 0))
        self.ai_label = ctk.CTkLabel(facts, text="", font=(T.FONT, 12), cursor="hand2", anchor="w")
        self.ai_label.pack(side="left")
        self.ai_label.bind("<Button-1>", lambda e: self.open_settings("AI brain"))
        self.voice_label = ctk.CTkLabel(facts, text="", font=(T.FONT, 12), cursor="hand2", anchor="w")
        self.voice_label.pack(side="left", padx=(18, 0))
        self.voice_label.bind("<Button-1>", lambda e: self.open_settings("Voice"))
        self.shield = ctk.CTkLabel(facts, text="", font=(T.FONT, 12), anchor="w")
        self.shield.pack(side="left", padx=(18, 0))
        if self.brain.elevated:
            ctk.CTkLabel(self, text="Nova is running as Administrator, so every action is switched off. "
                                    "Close it and open it normally.", fg_color=T.DANGER_BG, corner_radius=10,
                         text_color=T.DANGER, font=(T.FONT, 13)).pack(fill="x", padx=22, pady=(8, 0), ipady=8)
        self.update_bar = ctk.CTkFrame(self, fg_color=T.GOLD_SOFT, corner_radius=12)
        self.update_label = ctk.CTkLabel(self.update_bar, text="", text_color=T.TEXT, font=(T.FONT, 13), anchor="w")
        self.update_label.pack(side="left", padx=14, pady=8, fill="x", expand=True)
        self.update_btn = ctk.CTkButton(self.update_bar, text="Install", width=96, height=30, corner_radius=15,
                                        fg_color=T.GOLD, hover_color=T.GOLD_HOVER, text_color=T.GOLD_INK,
                                        font=(T.FONT, 12, "bold"), command=self.install_update)
        self.update_btn.pack(side="right", padx=(4, 10), pady=8)
        ctk.CTkButton(self.update_bar, text="What's new", width=96, height=30, corner_radius=15, fg_color="transparent",
                      border_width=1, border_color=T.LINE, hover_color=T.CARD, text_color=T.TEXT, font=(T.FONT, 12),
                      command=lambda: self.open_settings("Updates")).pack(side="right", padx=4, pady=8)
        self.hero_line = ctk.CTkFrame(self, height=1, fg_color=T.LINE)
        self.hero_line.pack(fill="x", padx=22, pady=(12, 0))
        self._update_clock()

    def _build_chat(self):
        self.chat = ctk.CTkScrollableFrame(self, fg_color=T.NIGHT, scrollbar_button_color=T.CARD,
                                           scrollbar_button_hover_color=T.CARD_HOVER)
        self.chat.pack(fill="both", expand=True, padx=22, pady=(4, 0), before=self.dock)

    def _build_dock(self):
        self.dock = ctk.CTkFrame(self, fg_color=T.NIGHT, corner_radius=0)
        self.dock.pack(side="bottom", fill="x", padx=22, pady=(0, 16))
        self.task_bar = ctk.CTkFrame(self.dock, fg_color=T.CARD, corner_radius=12)
        self.task_label = ctk.CTkLabel(self.task_bar, text="", text_color=T.TEXT, anchor="w", font=(T.FONT, 13))
        self.task_label.pack(side="left", padx=14, pady=8, fill="x", expand=True)
        ctk.CTkButton(self.task_bar, text="Stop", width=72, height=30, corner_radius=15, fg_color=T.DANGER,
                      hover_color=T.DANGER_HOVER, text_color="#2A0C10", font=(T.FONT, 12, "bold"),
                      command=lambda: self.stop_task(pause=False)).pack(side="right", padx=10, pady=8)

        self.chips = ctk.CTkFrame(self.dock, fg_color="transparent")
        self.chips.pack(fill="x", pady=(8, 8))
        for label, cmd in CHIPS:
            Chip(self.chips, label, lambda c=cmd: self.submit(c, source="button")).pack(side="left", padx=(0, 8))

        bar = ctk.CTkFrame(self.dock, fg_color=T.PANEL, corner_radius=26, border_width=1, border_color=T.LINE)
        bar.pack(fill="x")
        self.input_bar = bar
        self.mic_btn = ctk.CTkButton(bar, text="🎙", width=44, height=44, corner_radius=22, fg_color=T.CARD,
                                     hover_color=T.CARD_HOVER, text_color=T.TEXT, font=(T.FONT, 18),
                                     command=self.start_listening)
        self.mic_btn.pack(side="left", padx=(6, 4), pady=6)
        self.entry = ctk.CTkEntry(bar, placeholder_text="Ask or tell me anything. “Remind me to stretch in an hour”, "
                                                        "“what does this error mean?”",
                                  height=44, border_width=0, fg_color=T.PANEL, text_color=T.TEXT,
                                  placeholder_text_color=T.FAINT, font=(T.FONT, 14))
        self.entry.pack(side="left", fill="x", expand=True, padx=(4, 6))
        self.entry.bind("<Return>", lambda e: self.submit(self.entry.get()))
        ctk.CTkButton(bar, text="Send", width=84, height=40, corner_radius=20, fg_color=T.GOLD,
                      hover_color=T.GOLD_HOVER, text_color=T.GOLD_INK, font=(T.FONT, 13, "bold"),
                      command=lambda: self.submit(self.entry.get())).pack(side="left", padx=(4, 8))
        self.entry.focus()

    def _open_menu(self):
        x = self.menu_btn.winfo_rootx()
        y = self.menu_btn.winfo_rooty() + self.menu_btn.winfo_height()
        self.menu.tk_popup(x - 180, y)

    def _on_resize(self, event):
        if event.widget is self:
            self._wrap = max(360, min(720, int(self.winfo_width() * 0.62)))
            self.heard.configure(wraplength=max(300, self.winfo_width() - 470))

    def _greeting_text(self) -> str:
        h = dt.datetime.now().hour
        part = "Good morning" if 5 <= h < 12 else "Good afternoon" if 12 <= h < 17 else "Good evening" if h < 22 \
            else "Up late"
        who = self.brain.memory.user_name
        return f"{part}, {who}" if who else part

    def _update_clock(self):
        now = dt.datetime.now()
        self.clock.configure(text=now.strftime("%I:%M").lstrip("0") + now.strftime(" %p").lower())
        self.date.configure(text=now.strftime("%A, %B ") + str(now.day))
        self.greeting.configure(text=self._greeting_text())

    def _startup(self, warnings):
        who = self.brain.memory.user_name
        self.show_reply(f"Hi{' ' + who if who else ''}. Type below, press the mic, or press "
                        f"{self.hotkey_label()} in any app and talk. Switch on Hands-free to just say “{self.name}, …”. "
                        "Settings has voices, screen reading and more.", "info", [], speak=False)
        for w in warnings:
            self._bubble("Settings: " + w, kind="warning")
        bad = self.brain.account_problems()
        if bad:
            self._bubble(f"Your {' and '.join(bad)} account isn't linked to a Chrome profile yet, so links could open "
                         "in the wrong account. Pick the right ones in Settings → Accounts.", kind="warning")
        if not self.voice_ready:
            self._bubble("Voice isn't set up yet. Open Settings → Listening to download the free offline speech "
                         "models (about 530 MB, one time).", kind="info")
        elif not voice_models.kokoro_installed(self.brain.data_path):
            self._bubble("New: a natural, human-sounding voice. Download it in Settings → Voice (197 MB, offline).",
                         kind="info")
        if self.brain.pending_changes:
            ReviewDialog(self)
        missed = [r for r in self.brain.reminders.due_now() if time.time() - r.due > 60]
        for r in missed[:5]:
            self._fire(r, missed=True)

    # ================================================================ chat drawing
    def _scroll(self):
        def go():
            canvas = self.chat._parent_canvas
            canvas.update_idletasks()
            box = canvas.bbox("all")
            if box:
                canvas.configure(scrollregion=box)
            canvas.yview_moveto(1.0)
        self.after(80, go)

    def _bubble(self, text, kind="reply"):
        """kind: mine | reply | info | progress | warning | alert | question"""
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=(12 if kind in ("mine", "reply", "question") else 3, 0))
        w = self._wrap
        if kind == "mine":
            ctk.CTkLabel(row, text=text, wraplength=w - 80, justify="left", anchor="e", fg_color=T.CARD,
                         corner_radius=16, text_color=T.TEXT, font=(T.FONT, 14), padx=14, pady=9
                         ).pack(side="right", padx=(80, 4))
        elif kind in ("reply", "question"):
            ctk.CTkLabel(row, text="✦", text_color=T.CYAN if kind == "question" else T.GOLD,
                         font=(T.FONT, 15)).pack(side="left", anchor="n", padx=(2, 10), pady=(3, 0))
            ctk.CTkLabel(row, text=text, wraplength=w, justify="left", anchor="w", text_color=T.TEXT,
                         font=(T.FONT, 14)).pack(side="left", anchor="w")
        elif kind == "progress":
            ctk.CTkLabel(row, text=text, wraplength=w, justify="left", anchor="w", text_color=T.FAINT,
                         font=(T.FONT, 12)).pack(side="left", padx=(30, 0))
        else:
            fg, colour = {"warning": (T.WARN_BG, T.WARN), "alert": (T.DANGER_BG, T.DANGER),
                          "info": ("transparent", T.MUTED)}.get(kind, ("transparent", T.MUTED))
            ctk.CTkLabel(row, text=text, wraplength=w, justify="left", anchor="w", fg_color=fg, corner_radius=12,
                         text_color=colour, font=(T.FONT, 13), padx=12 if fg != "transparent" else 0, pady=7
                         ).pack(side="left", padx=(30, 0) if fg == "transparent" else (0, 0))
        self._scroll()
        return row

    def show_picture(self, png: bytes, caption: str):
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=(6, 0))
        try:
            PictureCard(row, png, caption).pack(side="left", padx=(30, 0))
        except Exception:
            ctk.CTkLabel(row, text=caption, text_color=T.FAINT, font=(T.FONT, 12)).pack(side="left", padx=(30, 0))
        self.status.configure(text=caption + "…", text_color=T.GOLD)
        self._scroll()

    def _speak(self, text):
        if self.voice_on.get() and self.speaker.enabled:
            self.star.set_state("speaking")
            self.speaker.say(text)
            self.after(120, self._watch_speaking)

    def _watch_speaking(self):
        if self.speaker.speaking.is_set():
            self.after(150, self._watch_speaking)
        else:
            if self._followup_after_speech:
                self._followup_after_speech = False
                self._open_followup()
            self._idle()

    def show_reply(self, text, kind, sources, speak=True):
        if kind == "help":
            self.open_help()
        if kind == "updates":
            self.open_settings("Updates")
            kind = "reply"
        self._bubble(text, kind={"alert": "alert", "info": "info", "warning": "warning"}.get(kind, "reply"))
        if sources:
            row = ctk.CTkFrame(self.chat, fg_color="transparent")
            row.pack(fill="x", pady=(4, 0))
            SourcesCard(row, sources, self.open_source, wrap=self._wrap).pack(side="left", padx=(30, 0))
            self._scroll()
        if kind == "alert":
            self.bell()
            self.refresh_security_ui()
        will_speak = speak and self.voice_on.get() and self.speaker.enabled
        conversational = (self._last_source == "voice" and kind in ("reply", "info") and speak and
                          not text.rstrip().endswith("?"))
        if will_speak:
            self._followup_after_speech = conversational
            self._speak(text)
        elif conversational:
            self._open_followup()
        if self.handsfree and text.rstrip().endswith("?"):
            self.handsfree.expect_followup()
        if self._hidden and kind in ("reply", "alert") and self.tray and not will_speak:
            self.tray.notify(self.name, text[:200])
        if not self.busy:
            self._idle()

    def show_progress(self, text, speak):
        self.task_label.configure(text=text)
        self.status.configure(text=text[:90], text_color=T.GOLD)
        self._bubble(text, kind="progress")
        if speak:
            self._speak(text)

    def show_confirm(self, req, box):
        row = ctk.CTkFrame(self.chat, fg_color="transparent")
        row.pack(fill="x", pady=(10, 0))
        card = ConfirmCard(row, req, lambda yes, via: self.answer_pending(yes, via), wrap=self._wrap - 60)
        card.pack(side="left", padx=(30, 0))
        self.pending = {"type": "confirm", "box": box, "card": card, "req": req}
        self._scroll()
        self.bell()
        if self._hidden:
            self.show_window()
        self.star.set_state("listening")
        self.status.configure(text="Waiting for your OK", text_color=T.CYAN)
        self._speak(f"Should I {req.summary[0].lower() + req.summary[1:]}?"
                    + (" Click allow if that's okay." if req.mode == "button" else ""))
        if self.handsfree and req.mode == "any":
            self.handsfree.expect_followup(CONFIRM_TIMEOUT)

    def show_question(self, question, box):
        self._bubble(question, kind="question")
        self.pending = {"type": "ask", "box": box}
        self.status.configure(text="Waiting for your answer", text_color=T.CYAN)
        self.star.set_state("listening")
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
            p["card"].close(("Allowed" if value else "Cancelled") + {"button": "", "typed": " (typed)",
                                                                      "voice": " (spoken)"}.get(via, ""))
            p["box"]["ans"] = ConfirmAnswer(bool(value), via)
        else:
            p["box"]["ans"] = value
        p["box"]["ev"].set()
        self.status.configure(text="Working…", text_color=T.GOLD)
        self.star.set_state("thinking")

    def expire_pending(self):
        p, self.pending = self.pending, None
        if p and p["type"] == "confirm":
            p["card"].close("Timed out, so nothing was done")

    # ================================================================ requests
    def submit(self, text: str, source: str = "text"):
        text = (text or "").strip()
        if not text:
            return
        if source != "button":
            self.entry.delete(0, "end")
        if self.alerts and self._answer_alert(text):
            return
        self._bubble(text, kind="mine")
        via = "voice" if source == "voice" else "typed"
        self._last_source = source

        if self.pending:
            if self.pending["type"] == "confirm":
                yn = self.brain.interpret_yes_no(text)
                if yn is not None:
                    return self.answer_pending(yn, via)
                return self.show_reply("Please answer yes or no, or click a button.", "info", [], speak=False)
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
        self.star.set_state("thinking")
        self.status.configure(text="Working…", text_color=T.GOLD)
        self.task_label.configure(text="Working…")
        self.task_bar.pack(fill="x", pady=(8, 0), before=self.chips)

    def _task_finished(self):
        self.busy = False
        self.task_bar.pack_forget()
        self.expire_pending()
        self.refresh_security_ui()
        self.refresh_pills()

    def stop_task(self, pause=False):
        self.brain.cancel_current()
        self.speaker.stop_talking()
        self._followup_after_speech = False
        for a in list(self.alerts):
            a.closed_by = "stop"
            a.done()
        if self.pending:
            self.answer_pending(False if self.pending["type"] == "confirm" else None, "button")
        if pause:
            self.toggle_pause()
        self.task_label.configure(text="Stopping…")

    def open_source(self, url):
        self._bubble(f"Open source: {url[:70]}", kind="mine")
        if self.busy:
            return self.show_reply("I'm busy. Try the link again in a moment.", "info", [])
        self.jobs.put(("\x00open_source:" + url, "button"))

    # ================================================================ timers, reminders, pills
    def _tick(self):
        try:
            self._tick_n += 1
            if self._tick_n % 5 == 0 or dt.datetime.now().second == 0:
                self._update_clock()
            for r in self.brain.reminders.due_now():
                self._fire(r)
            if self._tick_n % 3 == 0:
                self._poll_now_playing()
            if self._tick_n in (3, 8, 20):              # the natural voice finishes loading a few seconds in
                self.set_voice_label()
            flag = os.path.join(self.brain.data_path, "show.request")
            if os.path.exists(flag):                  # someone opened Nova.exe again
                try:
                    os.remove(flag)
                except OSError:
                    pass
                self.show_window()
            self.refresh_pills()
        finally:
            self.after(1000, self._tick)

    def _fire(self, r, missed: bool = False):
        """A timer/reminder/alarm went off: chime, show the card, say it."""
        self.brain.reminders.fired(r.id)
        self.brain.audit.write("alert_shown", kind=r.kind, text=r.text, missed=missed)
        card = AlertCard(self, r, missed=missed, stack=len(self.alerts))
        self.alerts.append(card)
        from .alert import TITLES
        self._bubble(f"{TITLES.get(r.kind, 'Reminder')}{' (missed)' if missed else ''}: {card.message()}", kind="warning")
        if self.voice_on.get() and not missed:
            self.after(900, lambda: self._speak(card.spoken()))
        if self.handsfree:
            self.handsfree.expect_followup(90, conversational=True)   # only "stop" / "snooze" count (see below)
        self.refresh_pills()

    def alert_closed(self, card, snoozed: bool):
        if card in self.alerts:
            self.alerts.remove(card)
        r = card.r
        self.brain.audit.write("alert_closed", kind=r.kind, snoozed=snoozed, via=getattr(card, "closed_by", "button"))
        if snoozed:
            self.brain.reminders.add(r.kind, time.time() + 300, r.text, duration=r.duration)
            self._bubble(f"Snoozed for 5 minutes: {card.message()}", kind="info")
        self.speaker.stop_talking()
        if self.handsfree and not self.alerts:
            self.handsfree.end_followup()
        self.refresh_pills()

    def _answer_alert(self, text: str) -> bool:
        t = text.lower().strip(" .!,")
        t = t.removeprefix("nova ").removeprefix("hey nova ").strip(" ,")
        if "snooze" in t or t in ("five more minutes", "5 more minutes"):
            self.alerts[-1].closed_by = f"said “{text}”"
            self.alerts[-1].snooze()
            return True
        if t in DISMISS:
            self.alerts[-1].closed_by = f"said “{text}”"
            self.alerts[-1].done()
            self._bubble(f"Done (you said “{text}”).", kind="info")
            return True
        return False

    def refresh_pills(self):
        store = self.brain.reminders
        items = store.active()
        timers = [r for r in items if r.kind == "timer"][:3]
        nxt = next((r for r in items if r.kind != "timer"), None)
        want = [("t:" + r.id) for r in timers]
        if nxt and nxt.due - time.time() < 12 * 3600:
            want.append("r:" + nxt.id)
        if self._now_playing:
            want.append("music")
        sig = tuple(want)
        if sig != self._pill_sig:
            for p in self._pills.values():
                p.destroy()
            self._pills = {}
            for key in want:
                if key.startswith("t:"):
                    r = store.get(key[2:])
                    self._pills[key] = Pill(self.pill_row, "⏱", r.label if r and r.text else "Timer", "timer",
                                            on_click=lambda: self.submit("how much time is left", "button"))
                elif key.startswith("r:"):
                    r = store.get(key[2:])
                    self._pills[key] = Pill(self.pill_row, "⏰" if r and r.kind == "alarm" else "🔔",
                                            (r.label if r else "")[:28], "reminder",
                                            on_click=lambda: self.open_settings("Reminders"))
                else:
                    self._pills[key] = Pill(self.pill_row, "♪", "", "music",
                                            on_click=lambda: self.submit("open spotify", "button"))
                self._pills[key].pack(side="left", padx=(0, 8))
            self._pill_sig = sig
        from .. import reminders as R
        now = time.time()
        for key, pill in self._pills.items():
            if key.startswith("t:"):
                r = store.get(key[2:])
                if r:
                    pill.set(value=R.countdown(r.due - now))
            elif key.startswith("r:"):
                r = store.get(key[2:])
                if r:
                    pill.set(value=dt.datetime.fromtimestamp(r.due).strftime("%I:%M %p").lstrip("0").lower())
            elif key == "music" and self._now_playing:
                title, artist = self._now_playing
                pill.set(text=title[:34], value=artist[:24])

    def _poll_now_playing(self):
        from ..tools.info import now_playing
        try:
            got = now_playing()
        except Exception:
            got = None
        if got != self._now_playing:
            self._now_playing = got

    # ================================================================ voice
    @property
    def speech_model(self) -> str:
        return self.brain.cfg["voice"].get("speech_model", "auto")

    @property
    def voice_ready(self) -> bool:
        return voice_models.voice_ready(self.brain.data_path, self.speech_model)

    def rebuild_speaker(self, announce: bool = False):
        old = self.speaker
        try:
            old.stop()
        except Exception:
            pass
        self.speaker = make_speaker(self.brain.cfg["voice"], self.brain.data_path)
        if announce:
            self.after(400, lambda: self._speak(f"Hi, I'm {self.name}. This is my new voice."))
        self.set_ai_status(self.ai_ready, self.ai_message)

    def transcriber(self) -> SpeechRecognizer:
        """Fast + accurate Whisper models per the chosen mode (only the installed ones are used)."""
        data = self.brain.data_path

        def get(name):
            return Transcriber.shared(voice_models.whisper_dir(data, name)) \
                if voice_models.whisper_installed(data, name) else None

        def is_simple(text):
            from ..parser import parse
            from ..voice import split_wake
            found, rest = split_wake(text)
            return parse(rest if found else text, self.brain.cfg, catalog=self.brain.catalog).kind in QUICK_INTENTS
        return SpeechRecognizer(get("base.en"), get("small.en"), self.speech_model, is_simple)

    def mic(self):
        """The microphone to listen to (see voice/mic.py) - looked up once, again after Settings changes."""
        if getattr(self, "_mic_cache", None) is None:
            try:
                from ..voice import mic
                self._mic_cache = mic.choose(self.brain.cfg["voice"].get("microphone", "auto")) or False
            except Exception:
                self._mic_cache = False
        return self._mic_cache or None

    def mic_changed(self):
        self._mic_cache = None
        if self.handsfree:                       # restart listening on the new mic
            self.handsfree.stop()
            self.handsfree = None
            self.after(600, self.toggle_hands_free)

    def _silent_mic(self):
        m = self.mic()
        name = m.name if m else "your microphone"
        self.show_reply(f"I'm not hearing anything from {name} - it's sending complete silence (muted, or a virtual "
                        "mic with nothing behind it). Pick your real mic in Settings → Listening.", "warning", [],
                        speak=False)

    def _preload_speech(self):
        threading.Thread(target=lambda: self.transcriber().load(), daemon=True).start()

    def speech_prompt(self) -> str:
        cfg = self.brain.cfg
        names = list(self.brain.vocab.names[:45])            # songs, artists, shows you've used - newest first
        who = self.brain.memory.user_name
        if who:
            names.insert(0, who)
        names += list(cfg["sites"]) + [a for s in cfg["sites"].values() for a in s.get("aliases", [])]
        names += list(cfg["apps"])
        try:
            names += [a.name for a in self.brain.catalog.apps()][:60]
        except Exception:
            pass
        return build_prompt(names, self.name)

    def _show_heard(self, text, accepted=True):
        self.heard.configure(text=f"“{text}”", text_color=T.TEXT if accepted else T.FAINT)
        if not self.heard.winfo_ismapped():
            self.heard.pack(fill="x", pady=(2, 0), before=self.status)

    def _level(self, level, speaking):
        self.star.set_level(level if speaking else level * 0.4)

    def start_listening(self):
        if self._listening:
            return
        if not self.voice_ready:
            self.show_reply("To talk to me, download the free speech models in Settings → Listening.", "info", [],
                            speak=False)
            return self.open_settings("Listening")
        sound.play("listen")
        if self.handsfree:
            self.handsfree.expect_followup(8)
            self.status.configure(text="Listening… go ahead", text_color=T.CYAN)
            self.star.set_state("listening")
            return
        self._listening = True
        self.mic_btn.configure(fg_color=T.CYAN, text_color=T.NIGHT)
        self.star.set_state("listening")
        self.status.configure(text="Listening… go ahead", text_color=T.CYAN)
        self.heard.configure(text="")

        def work():
            text, err = None, None
            try:
                m = self.mic()
                pcm = record_once(8, is_muted=lambda: self.speaker.speaking.is_set(),
                                  on_level=lambda l, s: self.after(0, lambda: self._level(l, s)),
                                  device=m.index if m else None)
                if not pcm:
                    err = "I didn't hear anything."
                else:
                    self.after(0, lambda: (self.status.configure(text="Understanding…", text_color=T.CYAN),
                                           self.star.set_state("transcribing")))
                    t = self.transcriber()
                    text = t.transcribe(pcm, self.speech_prompt())
                    if not text:
                        err = t.error or "I didn't catch that. Try again a little closer to the mic."
            except Exception as e:
                err = f"I couldn't use the microphone ({type(e).__name__}). Check Windows Settings → Privacy → Microphone."
            self.after(0, lambda: self._after_listen(text, err))
        threading.Thread(target=work, daemon=True).start()

    def _after_listen(self, text, err):
        self._listening = False
        self.mic_btn.configure(fg_color=T.CARD, text_color=T.TEXT)
        self.star.set_level(0)
        if err:
            self.show_reply(err, "info", [], speak=False)
            self._idle()
        else:
            self._show_heard(text)
            self.submit(text, source="voice")

    def _open_followup(self):
        """After answering something you said: keep listening a few seconds, no "Nova" needed."""
        if not (self.handsfree and self.brain.cfg["voice"].get("follow_up", True)) or self.pending or self.alerts:
            return
        self.handsfree.expect_followup(FOLLOW_UP_SECONDS, conversational=True)
        self.status.configure(text="Still listening… just keep talking", text_color=T.CYAN)
        self.star.set_state("listening")
        self.after(FOLLOW_UP_SECONDS * 1000 + 300, self._idle)

    def _accept_followup(self, text: str) -> bool:
        """In the follow-up window, only real requests count - not chatter in the room."""
        from ..parser import parse
        if self.alerts:                  # while something is ringing, only "stop" / "snooze" and friends count
            t = text.lower().strip(" .!,").removeprefix("nova ").strip(" ,")
            return t in DISMISS or "snooze" in t
        words = text.split()
        if len(words) < 2 and text.lower().strip(" .!") not in ("stop", "pause", "next", "thanks", "louder", "quieter"):
            return False
        kind = parse(text, self.brain.cfg, catalog=self.brain.catalog).kind
        return kind != "unknown" or (self.ai_ready and len(words) >= 3)

    def _barge(self, cmd):
        """You cut in while Nova was talking."""
        self.speaker.stop_talking()
        self._followup_after_speech = False
        if cmd:
            self._show_heard(cmd)
            self.submit(cmd, source="voice")
        else:
            if self.busy:
                self.stop_task(pause=False)
            if self.handsfree:
                self.handsfree.expect_followup(6)
            self.status.configure(text="Okay. Listening…", text_color=T.CYAN)
            self.star.set_state("listening")
            self.after(6300, self._idle)

    def toggle_hands_free(self):
        if self.hands_free_on.get():
            if not self.voice_ready:
                self.hands_free_on.set(False)
                self.show_reply("Hands-free needs the free speech models first. I opened Settings → Listening.", "info",
                                [], speak=False)
                return self.open_settings("Listening")
            vcfg = self.brain.cfg["voice"]
            self.handsfree = HandsFree(
                None,
                on_command=lambda t: self.after(0, lambda: self.submit(t, source="voice")),
                on_wake=lambda: self.after(0, self._on_wake),
                on_stop=lambda: self.after(0, lambda: self.stop_task(pause=False)),
                on_error=lambda m: self.after(0, lambda: self._hands_free_error(m)),
                on_heard=lambda t, ok: self.after(0, lambda: self._show_heard(t, ok)),
                on_level=lambda l, s: self.after(0, lambda: self._level(l, s)),
                on_state=lambda st: self.after(0, lambda: self._hf_state(st)),
                is_muted=lambda: self.speaker.speaking.is_set(),
                is_busy=lambda: self.busy,
                transcriber=self.transcriber(), prompt=self.speech_prompt,
                barge_in=vcfg.get("barge_in", True), spoken=lambda: self.speaker.current_text,
                on_barge=lambda cmd: self.after(0, lambda: self._barge(cmd)),
                accept_followup=self._accept_followup,
                device=(self.mic().index if self.mic() else None),
                on_silent_mic=lambda: self.after(0, self._silent_mic))
            self.handsfree.start()
            self.status.configure(text="Starting hands-free…", text_color=T.CYAN)
        else:
            if self.handsfree:
                self.handsfree.stop()
            self.handsfree = None
            self.show_reply("Hands-free is off.", "info", [], speak=False)
        self._idle()

    def _hf_state(self, st):
        if not self.handsfree:
            return
        if st == "ready" and not self.busy and not self.pending:
            if self.status.cget("text").startswith("Starting"):
                self.show_reply(f"Hands-free is on. Start with “{self.name}”, like “{self.name}, what's the weather?”",
                                "info", [], speak=False)
            if not self.status.cget("text").startswith("Still listening"):
                self._idle()
        elif st == "transcribing" and not self.busy:
            self.star.set_state("transcribing")
            self.status.configure(text="Understanding…", text_color=T.CYAN)

    def _on_wake(self):
        sound.play("listen")
        self.star.set_state("wake")
        self.status.configure(text="Yes? Listening for your command…", text_color=T.CYAN)
        self.after(8000, self._idle)

    def _hands_free_error(self, msg):
        self.hands_free_on.set(False)
        self.handsfree = None
        self.show_reply(msg, "info", [], speak=False)
        self._idle()

    # ================================================================ updates
    def _auto_check_updates(self):
        if self.brain.cfg.get("ui", {}).get("check_updates", True):
            self.check_updates()
        self.after(24 * 3600 * 1000, self._auto_check_updates)

    def check_updates(self, on_done=None):
        """Look for a newer signed release (in the background). on_done(update_or_None, error_or_None)."""
        from .. import updater

        def work():
            try:
                up, err = updater.check(), None
            except updater.UpdateError as e:
                up, err = None, str(e)
            except Exception as e:
                up, err = None, f"Couldn't check ({type(e).__name__})."
            self.after(0, lambda: self._update_checked(up, err, on_done))
        threading.Thread(target=work, daemon=True, name="nova-update-check").start()

    def _update_checked(self, up, err, on_done):
        if up is not None:
            self.pending_update = up
            self.update_label.configure(text=f"Nova {up.version} is ready to install.")
            self.update_btn.configure(state="normal", text="Install")
            if not self.update_bar.winfo_ismapped():
                self.update_bar.pack(fill="x", padx=22, pady=(10, 0), before=self.hero_line)
        if on_done:
            on_done(up, err)

    def install_update(self):
        """Your click: download the signed installer, check it, close Nova, update, reopen."""
        from .. import updater
        up = self.pending_update
        if up is None or self._update_busy:
            return
        if self.busy:
            return self.show_reply("Let me finish the current task first, then click Install again.", "info", [],
                                   speak=False)
        if not messagebox.askyesno("Update Nova", f"Install Nova {up.version}?\n\nNova will close, update (about a "
                                   "minute) and open again. Your settings, memories and reminders are kept.",
                                   parent=self):
            return
        self._update_busy = True
        self.update_btn.configure(state="disabled", text="Downloading…")

        def progress(frac):
            self.after(0, lambda: self.update_label.configure(text=f"Downloading Nova {up.version}… {int(frac * 100)}%"))

        def work():
            try:
                path = updater.download(up, progress)
                err = None
            except updater.UpdateError as e:
                path, err = None, str(e)
            self.after(0, lambda: self._update_downloaded(path, err))
        threading.Thread(target=work, daemon=True, name="nova-update-download").start()

    def _update_downloaded(self, path, err):
        from .. import updater
        self._update_busy = False
        if err:
            self.update_label.configure(text=err)
            self.update_btn.configure(state="normal", text="Try again")
            return
        self.update_label.configure(text=f"Installing Nova {self.pending_update.version}… Nova will reopen by itself.")
        try:
            updater.install(path, self.pending_update)
        except (updater.UpdateError, OSError) as e:
            self.update_label.configure(text=str(e))
            self.update_btn.configure(state="normal", text="Try again")
            return
        self.brain.audit.write("update_started", version=self.pending_update.version)
        self.after(800, self.quit_app)

    # ================================================================ talk shortcut + tray
    def hotkey_label(self) -> str:
        from ..hotkey import LABELS
        return LABELS.get(self.brain.cfg["voice"].get("hotkey", "ctrl+alt+space"), "Ctrl+Alt+Space")

    def hotkey_message(self) -> str:
        if self._hotkey_error:
            return self._hotkey_error + " Pick another one."
        if self.brain.cfg["voice"].get("hotkey") == "off":
            return "The talk shortcut is off."
        return f"Press {self.hotkey_label()} anywhere to talk to Nova."

    def apply_hotkey(self):
        from ..hotkey import GlobalHotkey
        if self.hotkey:
            self.hotkey.stop()
            self.hotkey = None
        self._hotkey_error = None
        combo = self.brain.cfg["voice"].get("hotkey", "ctrl+alt+space")
        if combo == "off" or sys.platform != "win32":
            return
        hk = GlobalHotkey(combo, lambda: self.after(0, self.hotkey_pressed))
        if hk.start():
            self.hotkey = hk
        else:
            self._hotkey_error = hk.error

    def hotkey_pressed(self):
        if self.alerts:
            self.alerts[-1].closed_by = "shortcut"
            return self.alerts[-1].done()
        if self.speaker.speaking.is_set():
            self.speaker.stop_talking()
        self.start_listening()

    def _start_tray(self):
        from .tray import Tray
        self.tray = Tray(self, self._icon_png)
        self.tray.start()

    def show_window(self):
        self._hidden = False
        self.deiconify()
        self.lift()
        try:
            self.focus_force()
        except tk.TclError:
            pass

    def _on_close(self):
        if self.brain.cfg.get("ui", {}).get("close_to_tray", True) and self.tray and self.tray.ok:
            self.withdraw()
            self._hidden = True
            if not self._told_tray:
                self._told_tray = True
                self.tray.notify(self.name, "I'm still here, by the clock - your timers and the talk shortcut keep "
                                            "working. Right-click the star icon to quit.")
            return
        self.quit_app()

    def quit_app(self):
        if self.pending:
            self.answer_pending(False if self.pending["type"] == "confirm" else None, "button")
        if self.handsfree:
            self.handsfree.stop()
        if self.hotkey:
            self.hotkey.stop()
        try:
            self.speaker.stop()
        except Exception:
            pass
        if self.tray:
            self.tray.stop()
        try:
            self.brain.shutdown()
        except Exception:
            pass
        self.destroy()

    # ================================================================ status
    def _idle(self):
        if self.busy or self.pending or self._listening:
            return
        if self.handsfree and self.handsfree.listening_for_anything() and \
                self.status.cget("text").startswith(("Still listening", "Okay. Listening", "Listening… go ahead")):
            return
        self.star.set_level(0)
        if self.brain.guard.paused or self.brain.elevated:
            self.star.set_state("paused")
            self.status.configure(text="Actions are paused", text_color=T.DANGER)
        elif self.handsfree:
            self.star.set_state("idle")
            self.status.configure(text=f"Listening for “{self.name}…”", text_color=T.CYAN)
        else:
            self.star.set_state("idle")
            self.status.configure(text="Ready", text_color=T.MUTED)

    def check_ai(self):
        if getattr(self, "_ai_checking", False):
            return
        self._ai_checking = True
        if not getattr(self, "ai_ready", False):
            self.ai_label.configure(text="AI brain: starting…", text_color=T.MUTED)

        def work():
            try:
                ok, msg = self.brain.ai_status()     # starts Ollama if it's installed but not running
            finally:
                self._ai_checking = False
            self.after(0, lambda: self.set_ai_status(ok, msg))
        threading.Thread(target=work, daemon=True).start()

    def set_ai_status(self, ok, msg):
        self.ai_ready, self.ai_message = ok, msg
        model = self.brain.cfg["ai"].get("model", "")
        if ok:
            label = f"AI brain: {model}"
        elif "turned off" in msg:
            label = "AI brain: off"
        elif "isn't downloaded" in msg:
            label = "AI brain: model missing"
        elif "installed but" in msg:
            label = "AI brain: Ollama not running"
        else:
            label = "AI brain: not set up"
        self.ai_label.configure(text=label, text_color=T.OK if ok else T.WARN)
        # Keep an eye on it: Ollama may still be starting with Windows, or get quit/reopened later.
        if getattr(self, "_ai_recheck", None):
            self.after_cancel(self._ai_recheck)
        self._ai_recheck = self.after(30_000 if not ok else 300_000, self.check_ai)
        self.set_voice_label()

    def set_voice_label(self):
        if not self.voice_ready:
            self.voice_label.configure(text="Voice: not set up", text_color=T.WARN)
        else:
            from ..voice.tts import VOICES
            neural = getattr(self.speaker, "neural", False)
            v = self.brain.cfg["voice"].get("voice", "george")
            self.voice_label.configure(text=f"Voice: {VOICES[v][1]}" if neural and v in VOICES else "Voice: ready",
                                       text_color=T.OK)

    def refresh_security_ui(self):
        g = self.brain.guard
        if g.paused:
            self.pause_btn.configure(text="Resume", fg_color=T.OK, hover_color=T.OK_HOVER, text_color="#0B2418",
                                     border_width=0)
        else:
            self.pause_btn.configure(text="Pause (Esc)", fg_color="transparent", hover_color=T.DANGER_BG,
                                     text_color=T.DANGER, border_width=1, border_color=T.DANGER)
        n = len(self.brain.pending_changes)
        if n:
            self.review_btn.configure(text=f"Review {n} settings change{'s' if n > 1 else ''}")
            self.review_btn.pack(side="right", padx=6, before=self.pause_btn)
        else:
            self.review_btn.pack_forget()
        if self.brain.elevated:
            self.shield.configure(text="Locked: running as admin", text_color=T.DANGER)
        elif g.paused:
            self.shield.configure(text="Safety: paused", text_color=T.DANGER)
        elif n:
            self.shield.configure(text="Safety: changes on hold", text_color=T.WARN)
        else:
            self.shield.configure(text="Safety: on", text_color=T.OK)
        self._idle()

    # ================================================================ controls
    def toggle_pause(self):
        paused = not self.brain.guard.paused
        self.brain.set_paused(paused)
        if paused and self.pending:
            self.answer_pending(False if self.pending["type"] == "confirm" else None, "button")
        self.refresh_security_ui()
        self.show_reply("Paused. I won't do anything until you press Resume." if paused
                        else "Resumed. Ready when you are.", "info", [], speak=False)

    def open_help(self, tab="What I can do"):
        if tab == "Setup":
            return self.open_settings()
        if self._help is not None and self._help.winfo_exists():
            self._help.destroy()
        self._help = HelpWindow(self, tab)

    def open_settings(self, section: str = "Voice"):
        from .settings import SettingsWindow
        if self._settings is not None and self._settings.winfo_exists():
            self._settings.show(section)
            self._settings.lift()
            return
        self._settings = SettingsWindow(self, section)

    def open_settings_file(self):
        if hasattr(os, "startfile"):
            with clean_launch():
                os.startfile(config_path())  # type: ignore[attr-defined]
        self.show_reply("I opened the settings file. Save it, then choose Reload settings from the ⋯ menu. "
                        "You'll be asked to approve the changes.", "info", [], speak=False)

    def open_link(self, url: str):
        import webbrowser
        with clean_launch():
            webbrowser.open(url)

    def sign_in(self, url, report=lambda msg, ok: None):
        """Settings → Nova's browser: a normal Chrome window on Nova's profile, so sites (Google!) allow sign-in."""
        if self.busy:
            return report("Wait until I finish the current task, then try again.", False)

        def work():
            try:
                proc = self.brain.browser_session.sign_in(url)
            except Exception as e:
                return report(f"I couldn't open the sign-in window ({e}).", False)
            report("Sign in in the Chrome window that opened, then close it. Nova's browser will be signed in.", None)
            proc.wait()
            report("Done - Nova's browser has your sign-in now.", True)
            self.after(0, lambda: self.show_reply("Signed in. Nova's browser will use it from now on.", "info", [],
                                                  speak=False))
        threading.Thread(target=work, daemon=True, name="nova-signin").start()

    def open_in_nova_browser(self, url):
        def work():
            try:
                self.brain.browser_session.goto(url)
            except Exception as e:
                msg = f"I couldn't open my browser ({e})."
                self.after(0, lambda: self.show_reply(msg, "info", [], speak=False))
        threading.Thread(target=work, daemon=True).start()

    def _save_pref(self, section, key, value):
        try:
            self.brain.save_pref(section, key, value)
        except Exception:
            pass

    def reload_settings(self):
        if self.busy:
            return self.show_reply("Please wait until I finish the current task.", "info", [])
        cfg, warnings = load_config()
        self.brain.load(cfg)
        self.after_settings_change("Settings reloaded.")
        for w in warnings + self.brain.folder_warnings:
            self._bubble("Settings: " + w, kind="warning")
        if self.brain.pending_changes:
            ReviewDialog(self)

    def after_settings_change(self, msg):
        self.refresh_security_ui()
        self.check_ai()
        self.show_reply(msg, "info", [], speak=False)

    def open_log(self):
        ok, msg = self.brain.audit.verify()
        self.show_reply(("Activity log checked: " if ok else "Log tampering detected: ") + msg,
                        "info" if ok else "alert", [], speak=False)
        if hasattr(os, "startfile") and os.path.exists(self.brain.audit.path):
            with clean_launch():
                os.startfile(self.brain.audit.path)  # type: ignore[attr-defined]


def run(start_hidden: bool = False):
    lock = SingleInstance(data_dir())
    if not lock.acquire():
        # Nova is already running (maybe in the tray): ask it to show its window.
        flag = os.path.join(data_dir(), "show.request")
        try:
            with open(flag, "w") as f:
                f.write(str(time.time()))
        except OSError:
            pass
        time.sleep(2.5)
        if os.path.exists(flag):                 # the running copy didn't answer
            tk.Tk().withdraw()
            messagebox.showinfo("Nova", "Nova is already running - look for the star by the clock.")
        return
    try:
        cfg, warnings = load_config()
        NovaApp(cfg, warnings, start_hidden=start_hidden).mainloop()
    finally:
        lock.release()
