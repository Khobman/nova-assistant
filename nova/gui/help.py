"""The Help guide window.

"What I can do" is generated from the live tool registry, so it always
matches what this version of Nova can really do - add a tool, and it shows
up here automatically with its risk level.
"""
from __future__ import annotations
import re
import threading

import customtkinter as ctk

from .. import chrome_profiles
from ..security.policy import FORBIDDEN
from ..tools import CATEGORY_ORDER
from ..voice import models as voice_models
from . import theme as T
from .theme import (ACCENT, ACCENT_HOVER, BG, CARD, FONT, MONO, MUTED, OK, PANEL, TEXT, TIER_STYLE, WARN)

HANDS_FREE_TEXT = [
    ("Turn it on", "Download the speech models once (Setup → Voice), then flip Hands-free at the top. "
                   "The star turns cyan while Nova listens."),
    ("Talk to Nova", "Start with \"Nova\", then say what you want, in one breath: \"Nova, open Spotify\". "
                     "\"Hey Nova\" works too. Or say just \"Nova\", wait for the star to flare, then speak."),
    ("See what it heard", "What Nova heard appears under the star, so you can tell if it misheard you."),
    ("Answering questions", "When Nova asks you something, just answer. No need to say \"Nova\" first."),
    ("Fixing mistakes", "If Nova mishears, say \"I meant ...\" with the right words, like \"I meant Spotify\". It "
                        "redoes the command and remembers the fix. You can also teach it: \"when I say Mia I mean "
                        "Maya\". Names of songs, artists and shows you play are learned automatically, so it spells "
                        "them right next time."),
    ("Stopping", "Say \"Nova, stop\" (or just \"stop\" while it's working), press Esc, or click Stop."),
    ("Approving by voice", "You can say \"yes\" to normal questions. A spoken yes doesn't count when you asked by "
                           "voice for something risky, or after Nova read web pages: then click Allow or type yes. "
                           "Deleting, sending and buying always need a click."),
    ("Push to talk", "Not using hands-free? Press the mic button or Ctrl+Space and speak. No need to say \"Nova\"."),
    ("Privacy", "All listening happens on your PC with offline models. Nothing is recorded, saved or sent anywhere."),
    ("Tips", "Speak normally, about an arm's length from the mic. A headset works best in noisy rooms. If Nova "
             "keeps mishearing, check the right mic is selected in Windows sound settings."),
]

SAFETY_TEXT = [
    ("Risk levels", None),
    ("SAFE", "Talking to you, telling the time, showing help."),
    ("LOW", "Opening your apps and saved sites, searching, music controls, reading and navigating web pages, "
            "pressing ordinary buttons in apps, typing into search boxes, finding files, extracting ZIPs, moving or "
            "copying without replacing. Logged and undoable."),
    ("MEDIUM", "Sites you haven't used, lookalike or shortened links, submitting forms, buttons like Confirm, "
               "Share or Sign out, moving more than 20 items, ZIPs containing programs. Nova asks first."),
    ("HIGH", "Send, Post, Buy, Pay, Delete, Upload or Install buttons; pressing Enter in a chat or email app; "
             "deleting (to the Recycle Bin) or replacing files. Only a click on Allow counts."),
    ("FORBIDDEN", "Running commands or scripts, changing system settings, installing software, typing passwords "
                  "or card numbers, permanent deletes, editing its own safety settings."),
    ("Protections", None),
    ("Only your folders", "Files: only Downloads, Documents, Desktop, Pictures, Music, Videos (plus folders you "
                          "approve). Never Windows, Program Files, app data, or Nova's own settings."),
    ("Apps Nova never controls", "Terminals, PowerShell, File Explorer, the Run box, Start menu, code editors, "
                                 "Task Manager, Windows Settings, password managers and sign-in windows."),
    ("Nothing is lost", "Deleted and replaced files go to the Recycle Bin. Say \"undo that\" to reverse the last "
                        "move, rename, copy or extract."),
    ("Web pages can't boss Nova around", "Text on websites and in apps is treated as information, never as "
                                          "instructions. After reading a page, anything Nova types or changes needs "
                                          "your typed or clicked OK."),
    ("Nova's own browser", "Website tasks run in a separate Nova window with its own profile. Downloads are off, "
                           "local-network addresses are blocked, and it never types into password boxes."),
    ("Pause", "Pause (or Esc) blocks everything instantly. Nova also pauses itself if it blocks several risky "
              "requests in a row."),
    ("Settings tamper protection", "If something edits Nova's settings file, the changes are put on hold until you "
                                   "approve them in Nova."),
    ("Activity log", "Everything Nova did or refused is in the activity log (⋯ menu). It detects edited lines."),
    ("Admin lock", "If Nova is run as Administrator it refuses to act. Open it normally."),
]

AI_MODELS = [
    ("qwen2.5:3b", "8 GB RAM", "Fastest, simplest"),
    ("qwen2.5:7b", "16 GB RAM", "Recommended (default)"),
    ("qwen2.5:14b", "32 GB RAM or a gaming GPU", "Smartest, slower"),
]


def _for_you(text: str) -> str:
    """Tool descriptions are written for the AI; reword them for you."""
    for a, b in (("the user's", "your"), ("The user's", "Your"), ("the user", "you"), ("ask the user", "ask you")):
        text = text.replace(a, b)
    return re.sub(r"\b([a-z]+)_([a-z]+)\b", r"\1 \2", text)


class HelpWindow(ctk.CTkToplevel):
    def __init__(self, app, tab: str = "What I can do"):
        super().__init__(app)
        self.app = app
        self.title("Nova help")
        self.geometry("860x680")
        self.minsize(680, 480)
        self.configure(fg_color=T.NIGHT)
        self.transient(app)
        tabs = ctk.CTkTabview(self, fg_color=T.PANEL, segmented_button_fg_color=T.NIGHT,
                              segmented_button_selected_color=T.CARD_HOVER,
                              segmented_button_selected_hover_color=T.CARD_HOVER,
                              segmented_button_unselected_color=T.NIGHT,
                              segmented_button_unselected_hover_color=T.CARD, text_color=T.TEXT)
        tabs.pack(fill="both", expand=True, padx=12, pady=12)
        for name, build in (("What I can do", self._tab_capabilities), ("Hands-free", self._tab_handsfree),
                            ("Safety", self._tab_safety), ("Setup", self._tab_setup)):
            frame = ctk.CTkScrollableFrame(tabs.add(name), fg_color=T.PANEL)
            frame.pack(fill="both", expand=True)
            build(frame)
        tabs.set(tab)
        self.after(100, self.lift)

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _h(parent, text, sub=None):
        ctk.CTkLabel(parent, text=text, font=(T.FONT, 17, "bold"), text_color=TEXT, anchor="w").pack(fill="x", padx=10, pady=(14, 0))
        if sub:
            ctk.CTkLabel(parent, text=sub, font=(T.FONT, 12), text_color=MUTED, anchor="w", justify="left",
                         wraplength=720).pack(fill="x", padx=10, pady=(2, 4))

    @staticmethod
    def _badge(parent, tier_name):
        label, colour = TIER_STYLE[tier_name]
        return ctk.CTkLabel(parent, text=f"  {label}  ", fg_color=colour, corner_radius=6, text_color="#111",
                            font=(T.FONT, 10, "bold"))

    # ------------------------------------------------------------ tabs
    def _tab_capabilities(self, f):
        ready, msg = self.app.ai_ready, self.app.ai_message
        self._h(f, "What Nova can do", "Type or say any of the examples. Items marked 'Works without AI' work right "
                "away; the rest - multi-step tasks, research summaries, anything phrased freely - need the free AI "
                "brain (see Setup).")
        status = ctk.CTkLabel(f, text=("✅  " if ready else "⚪  ") + msg, text_color=OK if ready else WARN,
                              anchor="w", font=(T.FONT, 12))
        status.pack(fill="x", padx=10)

        tools = [t for t in self.app.brain.toolbox.tools.values() if t.in_help]
        for cat in CATEGORY_ORDER:
            group = [t for t in tools if t.category == cat]
            if not group:
                continue
            self._h(f, cat)
            for t in group:
                card = ctk.CTkFrame(f, fg_color=CARD, corner_radius=10)
                card.pack(fill="x", padx=10, pady=4)
                top = ctk.CTkFrame(card, fg_color="transparent")
                top.pack(fill="x", padx=12, pady=(8, 0))
                ctk.CTkLabel(top, text=t.title, font=(T.FONT, 14, "bold"), text_color=TEXT).pack(side="left")
                self._badge(top, t.tier.name).pack(side="right")
                if t.quick:
                    ctk.CTkLabel(top, text="  Works without AI  ", fg_color=T.CARD_HOVER, corner_radius=6,
                                 text_color=T.CYAN, font=(T.FONT, 10)).pack(side="right", padx=6)
                ctk.CTkLabel(card, text=_for_you(t.description), wraplength=700, justify="left", anchor="w",
                             text_color=MUTED, font=(T.FONT, 12)).pack(fill="x", padx=12)
                if t.examples:
                    ctk.CTkLabel(card, text="Try:  " + "   ·   ".join(f"“{e}”" for e in t.examples[:3]),
                                 wraplength=700, justify="left", anchor="w", text_color=T.LINK,
                                 font=(T.FONT, 12, "italic")).pack(fill="x", padx=12, pady=(2, 8))

        self._h(f, "Multi-step examples (AI brain)", "Nova plans the steps, tells you what it's doing, and asks "
                "before anything risky.")
        for ex in ["Go to YouTube, find a video about how black holes form and play it",
                   "On Wikipedia, look up the French Revolution and summarize the causes",
                   "Search Amazon for a USB-C hub under 40 dollars and tell me the best rated one",
                   "Open Spotify and search for lofi study music",
                   "Find the ZIP I just downloaded, extract it, and put the contents in Documents/School",
                   "Research how solar panels work and summarize it with sources",
                   "Make a folder called Science Fair on my desktop and move my experiment photos into it"]:
            ctk.CTkLabel(f, text=f"“{ex}”", wraplength=720, justify="left", anchor="w", text_color=T.LINK,
                         font=(T.FONT, 12, "italic")).pack(fill="x", padx=20, pady=1)

        self._h(f, "Things Nova will never do", "These are blocked in the code, no matter who or what asks.")
        for _, desc in FORBIDDEN:
            row = ctk.CTkFrame(f, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=1)
            self._badge(row, "FORBIDDEN").pack(side="left")
            ctk.CTkLabel(row, text="  " + desc, text_color=TEXT, font=(T.FONT, 12)).pack(side="left")
        self._h(f, "Built-in commands")
        for c, d in [("help", "open this guide"), ("what time is it / what's the date", "quick answers"),
                     ("undo that", "reverse the last file change"), ("stop  (or Esc)", "stop the current task"), ("pause / next song / volume up", "music controls"),
                     ("new conversation", "forget the last few messages")]:
            ctk.CTkLabel(f, text=f"“{c}” — {d}", anchor="w", text_color=MUTED, font=(T.FONT, 12)).pack(fill="x", padx=20)

    def _tab_handsfree(self, f):
        self._h(f, "Talking to Nova hands-free")
        for title, body in HANDS_FREE_TEXT:
            card = ctk.CTkFrame(f, fg_color=CARD, corner_radius=10)
            card.pack(fill="x", padx=10, pady=4)
            ctk.CTkLabel(card, text=title, font=(T.FONT, 14, "bold"), text_color=TEXT, anchor="w").pack(fill="x", padx=12, pady=(8, 0))
            ctk.CTkLabel(card, text=body, wraplength=700, justify="left", anchor="w", text_color=MUTED,
                         font=(T.FONT, 12)).pack(fill="x", padx=12, pady=(0, 8))

    def _tab_safety(self, f):
        for title, body in SAFETY_TEXT:
            if body is None:
                self._h(f, title)
                continue
            card = ctk.CTkFrame(f, fg_color=CARD, corner_radius=10)
            card.pack(fill="x", padx=10, pady=3)
            if title in TIER_STYLE:
                self._badge(card, title).pack(anchor="w", padx=12, pady=(8, 0))
            else:
                ctk.CTkLabel(card, text=title, font=(T.FONT, 14, "bold"), text_color=TEXT, anchor="w").pack(fill="x", padx=12, pady=(8, 0))
            ctk.CTkLabel(card, text=body, wraplength=700, justify="left", anchor="w", text_color=MUTED,
                         font=(T.FONT, 12)).pack(fill="x", padx=12, pady=(2, 8))

    def _tab_setup(self, f):
        self._accounts_section(f)
        # ---- AI brain
        self._h(f, "2. The free AI brain (Ollama)", "Lets Nova understand anything you say, do multi-step tasks and "
                "summarize research. It runs on your PC: free, private, works offline. No account, no fees.")
        self.ai_label = ctk.CTkLabel(f, text="", anchor="w", font=(T.FONT, 12, "bold"))
        self.ai_label.pack(fill="x", padx=10)
        steps = ["Download and install Ollama from  ollama.com  (free).",
                 "Open Command Prompt and run:   ollama pull qwen2.5:7b   (a one-time ~4.7 GB download).",
                 "Make sure Ollama is running (llama icon near the clock), then click 'Check again'."]
        for i, s in enumerate(steps, 1):
            ctk.CTkLabel(f, text=f"{i}.  {s}", anchor="w", justify="left", wraplength=720, text_color=TEXT,
                         font=(T.FONT, 12)).pack(fill="x", padx=20, pady=1)
        ctk.CTkLabel(f, text="Which model? Pick by your PC's memory (change 'model' under 'ai' in Settings, then approve):",
                     anchor="w", text_color=MUTED, font=(T.FONT, 12)).pack(fill="x", padx=10, pady=(8, 2))
        for name, ram, note in AI_MODELS:
            ctk.CTkLabel(f, text=f"   {name:<14} {ram:<28} {note}", anchor="w", text_color=TEXT,
                         font=(T.MONO, 12)).pack(fill="x", padx=20)
        ctk.CTkButton(f, text="Check again", width=120, fg_color=T.GOLD, hover_color=T.GOLD_HOVER, text_color=T.GOLD_INK,
                      command=self._check_ai).pack(anchor="w", padx=20, pady=8)
        self._check_ai()

        # ---- Voice
        self._h(f, "3. Voice", "Two free offline models: a tiny one that listens for \"Nova\", and Whisper, which "
                "understands what you say. Everything stays on your PC. Downloaded from the official sites and "
                "checked against built-in fingerprints before use.")
        self.voice_status = ctk.CTkLabel(f, text="", anchor="w", font=(T.FONT, 12, "bold"))
        self.voice_status.pack(fill="x", padx=10)
        self.model_var = ctk.StringVar(value=self.app.speech_model)
        row = ctk.CTkFrame(f, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(6, 0))
        for key, label in voice_models.SPEECH_MODES.items():
            ctk.CTkRadioButton(row, text=label, variable=self.model_var, value=key, fg_color=T.GOLD,
                               hover_color=T.GOLD_HOVER, text_color=T.TEXT, font=(T.FONT, 12),
                               command=self._refresh_voice).pack(anchor="w", pady=2)
        self.voice_bar = ctk.CTkProgressBar(f, progress_color=T.GOLD, fg_color=T.CARD)
        self.voice_btn = ctk.CTkButton(f, text="Download voice", width=170, fg_color=T.GOLD, hover_color=T.GOLD_HOVER,
                                       text_color=T.GOLD_INK, font=(T.FONT, 12, "bold"), command=self._download_voice)
        self.voice_btn.pack(anchor="w", padx=20, pady=8)
        self._refresh_voice()

        self._h(f, "4. Nova's browser (YouTube, Netflix ...)", "Video sites open in Nova's own browser window so it can "
                "pick and play things for you. Sign in to YouTube, Netflix, Disney+ or Prime Video there once - Nova "
                "never types passwords. Your normal Chrome isn't touched.")
        row2 = ctk.CTkFrame(f, fg_color="transparent")
        row2.pack(fill="x", padx=20, pady=(4, 6))
        for label, url in (("Sign in to YouTube", "https://accounts.google.com/ServiceLogin?service=youtube"),
                           ("Sign in to Netflix", "https://www.netflix.com/login")):
            ctk.CTkButton(row2, text=label, width=150, fg_color="transparent", border_width=1, border_color=T.LINE,
                          hover_color=T.CARD, text_color=T.TEXT, font=(T.FONT, 12),
                          command=lambda u=url: self._open_in_nova_browser(u)).pack(side="left", padx=(0, 8))

        self._h(f, "5. More apps, sites and folders", "Nova can already open anything in your Start menu. To add "
                "websites or extra folders, choose Edit settings file from the ⋯ menu, save, then Reload settings "
                "and approve. Details are in the README.")
        for s in ["Apps: add the full path of the .exe (right-click a shortcut → Open file location).",
                  "Extra folders for file tasks: add them under files → extra_folders."]:
            ctk.CTkLabel(f, text="•  " + s, anchor="w", justify="left", wraplength=720, text_color=TEXT,
                         font=(T.FONT, 12)).pack(fill="x", padx=20, pady=1)

    def _open_in_nova_browser(self, url):
        def work():
            try:
                self.app.brain.browser_session.goto(url)
            except Exception as e:
                self.app.after(0, lambda: self.app.show_reply(f"I couldn't open my browser ({e}).", "info", [],
                                                              speak=False))
        threading.Thread(target=work, daemon=True).start()

    def _accounts_section(self, f):
        self._h(f, "1. Your accounts", "Pick which Chrome profile is which account. Websites like YouTube or "
                "Classroom open in the account set for them, and searches use your personal account.")
        accounts = list(self.app.brain.raw_cfg.get("accounts", {}))
        profiles = chrome_profiles.list_profiles()
        if not profiles:
            ctk.CTkLabel(f, text="⚪  I couldn't read Chrome's profile list (is Chrome installed?). You can still set "
                         "them in Settings: in each profile open chrome://version and copy the last folder of "
                         "'Profile Path'.", text_color=WARN, anchor="w", justify="left", wraplength=720,
                         font=(T.FONT, 12)).pack(fill="x", padx=10)
            return
        labels = {p.label: p.folder for p in profiles}
        by_folder = {p.folder.lower(): p.label for p in profiles}
        self._acct_vars = {}
        for acct in accounts:
            row = ctk.CTkFrame(f, fg_color="transparent")
            row.pack(fill="x", padx=20, pady=3)
            ctk.CTkLabel(row, text=acct.capitalize(), width=90, anchor="w", text_color=TEXT,
                         font=(T.FONT, 13, "bold")).pack(side="left")
            current = self.app.brain.raw_cfg["accounts"][acct].get("chrome_profile", "")
            var = ctk.StringVar(value=by_folder.get(current.lower(), f"⚠ '{current}' not found - pick one"))
            ctk.CTkOptionMenu(row, variable=var, values=list(labels), width=480, fg_color=CARD,
                              button_color=ACCENT, button_hover_color=ACCENT_HOVER).pack(side="left")
            self._acct_vars[acct] = var
        self._acct_labels = labels
        self.acct_status = ctk.CTkLabel(f, text="", anchor="w", font=(T.FONT, 12))
        ctk.CTkButton(f, text="Save accounts", width=140, fg_color=T.GOLD, hover_color=T.GOLD_HOVER, text_color=T.GOLD_INK,
                      command=self._save_accounts).pack(anchor="w", padx=20, pady=(6, 2))
        self.acct_status.pack(fill="x", padx=20)

    def _save_accounts(self):
        mapping = {}
        for acct, var in self._acct_vars.items():
            folder = self._acct_labels.get(var.get())
            if not folder:
                return self.acct_status.configure(text=f"⚠  Pick a profile for {acct}.", text_color=WARN)
            mapping[acct] = folder
        if self.app.busy:
            return self.acct_status.configure(text="⚠  Wait until I finish the current task.", text_color=WARN)
        try:
            msg = self.app.brain.set_account_profiles(mapping)
        except ValueError as e:
            return self.acct_status.configure(text="⚠  " + str(e), text_color=WARN)
        self.acct_status.configure(text="✅  " + msg, text_color=OK)
        self.app.after_settings_change("Accounts updated. " + msg)

    # ------------------------------------------------------------ setup actions
    def _check_ai(self):
        self.ai_label.configure(text="Checking…", text_color=MUTED)

        def work():
            ok, msg = self.app.brain.ai_status()
            self.app.after(0, lambda: self._ai_done(ok, msg))
        threading.Thread(target=work, daemon=True).start()

    def _ai_done(self, ok, msg):
        if not self.winfo_exists():
            return
        self.ai_label.configure(text=("✅  " if ok else "⚪  ") + msg, text_color=OK if ok else WARN)
        self.app.set_ai_status(ok, msg)

    def _refresh_voice(self):
        data, name = self.app.brain.data_path, self.model_var.get()
        missing = voice_models.missing_models(data, name)
        names = {"wake": "\"Nova\" listener (40 MB)", "base.en": "fast model (150 MB)", "small.en": "accurate model (490 MB)"}
        if not missing:
            self.voice_status.configure(text="✅  Voice is ready. Switch on Hands-free at the top, or press the mic.",
                                        text_color=T.OK)
            self.voice_btn.configure(state="disabled", text="Installed")
        else:
            ready = voice_models.voice_ready(data, name)
            self.voice_status.configure(
                text=("✅  Voice works now. Optional: " if ready else "⚪  Still needed: ")
                + ", ".join(names.get(m, m) for m in missing) + ".", text_color=T.OK if ready else T.WARN)
            self.voice_btn.configure(state="normal", text="Download voice")
        self._save_model_choice()

    def _save_model_choice(self):
        name = self.model_var.get()
        if name != self.app.brain.cfg["voice"].get("speech_model"):
            # A voice preference isn't security-sensitive; it's applied in memory and saved with your settings.
            self.app.brain.cfg["voice"]["speech_model"] = name
            self.app.brain.raw_cfg.setdefault("voice", {})["speech_model"] = name
            try:
                from ..config import save_config
                save_config(self.app.brain.raw_cfg, self.app.brain.cfg_path)
            except Exception:
                pass

    def _download_voice(self):
        self.voice_btn.configure(state="disabled", text="Downloading…")
        self.voice_bar.pack(fill="x", padx=20, pady=(0, 6), before=self.voice_btn)
        self.voice_bar.set(0)
        name = self.model_var.get()

        def progress(frac, label):
            self.app.after(0, lambda: (self.voice_bar.set(frac),
                                       self.voice_btn.configure(text=f"{label}… {int(frac * 100)}%")))

        def work():
            try:
                voice_models.download_all(self.app.brain.data_path, name, progress)
                msg = None
            except RuntimeError as e:
                msg = str(e)
            self.app.after(0, lambda: self._voice_done(msg))
        threading.Thread(target=work, daemon=True).start()

    def _voice_done(self, err):
        if not self.winfo_exists():
            return
        self.voice_bar.pack_forget()
        if err:
            self.voice_status.configure(text="⚠  " + err, text_color=T.WARN)
            self.voice_btn.configure(state="normal", text="Try again")
        else:
            self._refresh_voice()
            self.app.set_ai_status(self.app.ai_ready, self.app.ai_message)
            self.app._preload_speech()
