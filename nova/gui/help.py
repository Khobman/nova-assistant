"""The Help guide window.

"What I can do" is generated from the live tool registry, so it always
matches what this version of Nova can really do - add a tool, and it shows
up here automatically with its risk level.
"""
from __future__ import annotations
import threading

import customtkinter as ctk

from .. import chrome_profiles
from ..security.policy import FORBIDDEN
from ..tools import CATEGORY_ORDER
from ..voice import models as voice_models
from .theme import (ACCENT, ACCENT_HOVER, BG, CARD, FONT, MONO, MUTED, OK, PANEL, TEXT, TIER_STYLE, WARN)

HANDS_FREE_TEXT = [
    ("Turn it on", "Flip the 'Hands-free' switch on the left. The first time, Nova downloads a free offline "
                   "speech model (about 40 MB)."),
    ("Wake me up", "Start with \"Nova\", then what you want: \"Nova, open Spotify\". (\"Hey Nova\" works too.) "
                   "You can also say just \"Nova\", wait for the blue orb, then say the command."),
    ("Answering me", "When Nova asks you something, just answer - no need to say \"Nova\" first."),
    ("Stopping", "Say \"Nova stop\" (or just \"stop\" while it's working), press Esc, or click Stop."),
    ("Approvals by voice", "You can say \"yes\" for normal approvals. For safety, a spoken yes doesn't count when "
                           "you asked by voice for something that needs approval, or after Nova read web pages - "
                           "then click Yes or type yes. Deleting or replacing files always needs a click."),
    ("Privacy", "Listening for \"Nova\" happens entirely on your PC. Nothing is recorded or saved. If you set "
                "command_engine to \"google\", only the sentence after \"Nova\" is sent to Google for better accuracy."),
    ("Tips", "Speak normally, about an arm's length from the mic. A headset works best in noisy rooms. "
             "If it mishears \"Nova\" a lot, use the 🎤 button instead."),
]

SAFETY_TEXT = [
    ("Risk levels", None),
    ("SAFE", "Talking to you, telling the time, showing help."),
    ("LOW", "Opening approved apps and sites, searching, reading web pages, finding files, extracting ZIPs into "
            "a new folder, moving/copying/renaming without replacing anything. Logged and undoable."),
    ("MEDIUM", "Opening websites that aren't in your list, lookalike or shortened links, moving more than 20 items, "
               "ZIPs containing programs, undo. Nova asks first."),
    ("HIGH", "Deleting (to the Recycle Bin) or replacing files. You must CLICK Yes."),
    ("FORBIDDEN", "Running programs or commands, changing system settings, installing software, sending messages, "
                  "buying things, typing passwords, permanent deletes, editing its own safety settings."),
    ("Protections", None),
    ("Only your folders", "Files: only Downloads, Documents, Desktop, Pictures, Music, Videos (plus folders you "
                          "approve). Never Windows, Program Files, app data, or Nova's own settings."),
    ("Nothing is lost", "Deleted and replaced files go to the Recycle Bin. Say \"undo that\" to reverse the last "
                        "move, rename, copy or extract."),
    ("Web pages can't boss Nova around", "Text on websites is treated as information, never as instructions. "
                                          "Once Nova has read a web page during a task, any file change needs your typed or clicked OK."),
    ("Kill switch", "The red Pause button (or Esc) blocks everything instantly. Nova also pauses itself if it "
                    "blocks several risky requests in a row."),
    ("Settings tamper protection", "If something edits Nova's settings file, the changes are put on hold until you "
                                   "approve them in Nova."),
    ("Activity log", "Everything Nova did or refused is in the log (Log button). It detects if lines were edited."),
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
    return text


class HelpWindow(ctk.CTkToplevel):
    def __init__(self, app, tab: str = "What I can do"):
        super().__init__(app)
        self.app = app
        self.title("Nova — Help guide")
        self.geometry("820x640")
        self.minsize(680, 480)
        self.configure(fg_color=BG)
        self.transient(app)
        tabs = ctk.CTkTabview(self, fg_color=PANEL, segmented_button_selected_color=ACCENT,
                              segmented_button_selected_hover_color=ACCENT_HOVER)
        tabs.pack(fill="both", expand=True, padx=12, pady=12)
        for name, build in (("What I can do", self._tab_capabilities), ("Hands-free", self._tab_handsfree),
                            ("Safety", self._tab_safety), ("Setup", self._tab_setup)):
            frame = ctk.CTkScrollableFrame(tabs.add(name), fg_color=PANEL)
            frame.pack(fill="both", expand=True)
            build(frame)
        tabs.set(tab)
        self.after(100, self.lift)

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _h(parent, text, sub=None):
        ctk.CTkLabel(parent, text=text, font=(FONT, 17, "bold"), text_color=TEXT, anchor="w").pack(fill="x", padx=10, pady=(14, 0))
        if sub:
            ctk.CTkLabel(parent, text=sub, font=(FONT, 12), text_color=MUTED, anchor="w", justify="left",
                         wraplength=720).pack(fill="x", padx=10, pady=(2, 4))

    @staticmethod
    def _badge(parent, tier_name):
        label, colour = TIER_STYLE[tier_name]
        return ctk.CTkLabel(parent, text=f"  {label}  ", fg_color=colour, corner_radius=6, text_color="#111",
                            font=(FONT, 10, "bold"))

    # ------------------------------------------------------------ tabs
    def _tab_capabilities(self, f):
        ready, msg = self.app.ai_ready, self.app.ai_message
        self._h(f, "What Nova can do", "Type or say any of the examples. Items marked 'Works without AI' work right "
                "away; the rest - multi-step tasks, research summaries, anything phrased freely - need the free AI "
                "brain (see Setup).")
        status = ctk.CTkLabel(f, text=("✅  " if ready else "⚪  ") + msg, text_color=OK if ready else WARN,
                              anchor="w", font=(FONT, 12))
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
                ctk.CTkLabel(top, text=t.title, font=(FONT, 14, "bold"), text_color=TEXT).pack(side="left")
                self._badge(top, t.tier.name).pack(side="right")
                if t.quick:
                    ctk.CTkLabel(top, text="  Works without AI  ", fg_color="#22314A", corner_radius=6,
                                 text_color="#BFD3FF", font=(FONT, 10)).pack(side="right", padx=6)
                ctk.CTkLabel(card, text=_for_you(t.description), wraplength=700, justify="left", anchor="w",
                             text_color=MUTED, font=(FONT, 12)).pack(fill="x", padx=12)
                if t.examples:
                    ctk.CTkLabel(card, text="Try:  " + "   ·   ".join(f"“{e}”" for e in t.examples[:3]),
                                 wraplength=700, justify="left", anchor="w", text_color="#BFD3FF",
                                 font=(FONT, 12, "italic")).pack(fill="x", padx=12, pady=(2, 8))

        self._h(f, "Multi-step examples (AI brain)", "Nova plans the steps, tells you what it's doing, and asks "
                "before anything risky.")
        for ex in ["Find the ZIP I just downloaded, extract it, and put the contents in Documents/School",
                   "Research how solar panels work and summarize it with sources",
                   "Open Google Classroom on my school account, then switch back to Spotify",
                   "Clean up old installer files in my Downloads (asks before deleting)",
                   "Make a folder called Science Fair on my desktop and move my experiment photos into it"]:
            ctk.CTkLabel(f, text=f"“{ex}”", wraplength=720, justify="left", anchor="w", text_color="#BFD3FF",
                         font=(FONT, 12, "italic")).pack(fill="x", padx=20, pady=1)

        self._h(f, "Things Nova will never do", "These are blocked in the code, no matter who or what asks.")
        for _, desc in FORBIDDEN:
            row = ctk.CTkFrame(f, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=1)
            self._badge(row, "FORBIDDEN").pack(side="left")
            ctk.CTkLabel(row, text="  " + desc, text_color=TEXT, font=(FONT, 12)).pack(side="left")
        self._h(f, "Built-in commands")
        for c, d in [("help", "open this guide"), ("what time is it / what's the date", "quick answers"),
                     ("undo that", "reverse the last file change"), ("stop  (or Esc)", "stop the current task"),
                     ("new conversation", "forget the last few messages")]:
            ctk.CTkLabel(f, text=f"“{c}” — {d}", anchor="w", text_color=MUTED, font=(FONT, 12)).pack(fill="x", padx=20)

    def _tab_handsfree(self, f):
        self._h(f, "Talking to Nova hands-free")
        for title, body in HANDS_FREE_TEXT:
            card = ctk.CTkFrame(f, fg_color=CARD, corner_radius=10)
            card.pack(fill="x", padx=10, pady=4)
            ctk.CTkLabel(card, text=title, font=(FONT, 14, "bold"), text_color=TEXT, anchor="w").pack(fill="x", padx=12, pady=(8, 0))
            ctk.CTkLabel(card, text=body, wraplength=700, justify="left", anchor="w", text_color=MUTED,
                         font=(FONT, 12)).pack(fill="x", padx=12, pady=(0, 8))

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
                ctk.CTkLabel(card, text=title, font=(FONT, 14, "bold"), text_color=TEXT, anchor="w").pack(fill="x", padx=12, pady=(8, 0))
            ctk.CTkLabel(card, text=body, wraplength=700, justify="left", anchor="w", text_color=MUTED,
                         font=(FONT, 12)).pack(fill="x", padx=12, pady=(2, 8))

    def _tab_setup(self, f):
        self._accounts_section(f)
        # ---- AI brain
        self._h(f, "2. The free AI brain (Ollama)", "Lets Nova understand anything you say, do multi-step tasks and "
                "summarize research. It runs on your PC: free, private, works offline. No account, no fees.")
        self.ai_label = ctk.CTkLabel(f, text="", anchor="w", font=(FONT, 12, "bold"))
        self.ai_label.pack(fill="x", padx=10)
        steps = ["Download and install Ollama from  ollama.com  (free).",
                 "Open Command Prompt and run:   ollama pull qwen2.5:7b   (a one-time ~4.7 GB download).",
                 "Make sure Ollama is running (llama icon near the clock), then click 'Check again'."]
        for i, s in enumerate(steps, 1):
            ctk.CTkLabel(f, text=f"{i}.  {s}", anchor="w", justify="left", wraplength=720, text_color=TEXT,
                         font=(FONT, 12)).pack(fill="x", padx=20, pady=1)
        ctk.CTkLabel(f, text="Which model? Pick by your PC's memory (change 'model' under 'ai' in Settings, then approve):",
                     anchor="w", text_color=MUTED, font=(FONT, 12)).pack(fill="x", padx=10, pady=(8, 2))
        for name, ram, note in AI_MODELS:
            ctk.CTkLabel(f, text=f"   {name:<14} {ram:<28} {note}", anchor="w", text_color=TEXT,
                         font=(MONO, 12)).pack(fill="x", padx=20)
        ctk.CTkButton(f, text="Check again", width=120, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      command=self._check_ai).pack(anchor="w", padx=20, pady=8)
        self._check_ai()

        # ---- Voice model
        self._h(f, "3. Hands-free voice model", "A free offline speech model (~40 MB) so you can just say \"Nova, ...\". "
                "Downloaded from alphacephei.com (the Vosk project) and safety-checked before installing.")
        self.voice_label = ctk.CTkLabel(f, text="", anchor="w", font=(FONT, 12, "bold"))
        self.voice_label.pack(fill="x", padx=10)
        self.voice_bar = ctk.CTkProgressBar(f, progress_color=ACCENT)
        self.voice_btn = ctk.CTkButton(f, text="Download voice model", width=180, fg_color=ACCENT,
                                       hover_color=ACCENT_HOVER, command=self._download_voice)
        self.voice_btn.pack(anchor="w", padx=20, pady=8)
        self._refresh_voice()

        # ---- Accounts & folders
        self._h(f, "4. More apps, sites and folders", "Click Settings in the sidebar (opens config.json), edit, "
                "save, then click Reload and Approve. Details are in the README.")
        for s in ["Apps: add the full path of the .exe (right-click a shortcut → Open file location).",
                  "Extra folders for file tasks: add them under files → extra_folders."]:
            ctk.CTkLabel(f, text="•  " + s, anchor="w", justify="left", wraplength=720, text_color=TEXT,
                         font=(FONT, 12)).pack(fill="x", padx=20, pady=1)

    def _accounts_section(self, f):
        self._h(f, "1. Your accounts", "Pick which Chrome profile is which account. Websites like YouTube or "
                "Classroom open in the account set for them, and searches use your personal account.")
        accounts = list(self.app.brain.raw_cfg.get("accounts", {}))
        profiles = chrome_profiles.list_profiles()
        if not profiles:
            ctk.CTkLabel(f, text="⚪  I couldn't read Chrome's profile list (is Chrome installed?). You can still set "
                         "them in Settings: in each profile open chrome://version and copy the last folder of "
                         "'Profile Path'.", text_color=WARN, anchor="w", justify="left", wraplength=720,
                         font=(FONT, 12)).pack(fill="x", padx=10)
            return
        labels = {p.label: p.folder for p in profiles}
        by_folder = {p.folder.lower(): p.label for p in profiles}
        self._acct_vars = {}
        for acct in accounts:
            row = ctk.CTkFrame(f, fg_color="transparent")
            row.pack(fill="x", padx=20, pady=3)
            ctk.CTkLabel(row, text=acct.capitalize(), width=90, anchor="w", text_color=TEXT,
                         font=(FONT, 13, "bold")).pack(side="left")
            current = self.app.brain.raw_cfg["accounts"][acct].get("chrome_profile", "")
            var = ctk.StringVar(value=by_folder.get(current.lower(), f"⚠ '{current}' not found - pick one"))
            ctk.CTkOptionMenu(row, variable=var, values=list(labels), width=480, fg_color=CARD,
                              button_color=ACCENT, button_hover_color=ACCENT_HOVER).pack(side="left")
            self._acct_vars[acct] = var
        self._acct_labels = labels
        self.acct_status = ctk.CTkLabel(f, text="", anchor="w", font=(FONT, 12))
        ctk.CTkButton(f, text="Save accounts", width=140, fg_color=ACCENT, hover_color=ACCENT_HOVER,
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
        if voice_models.is_installed(self.app.brain.data_path):
            self.voice_label.configure(text="✅  Voice model installed. Turn on 'Hands-free' in the sidebar.", text_color=OK)
            self.voice_btn.configure(state="disabled", text="Installed")
        else:
            self.voice_label.configure(text="⚪  Not installed yet.", text_color=WARN)

    def _download_voice(self):
        self.voice_btn.configure(state="disabled", text="Downloading…")
        self.voice_bar.pack(fill="x", padx=20, pady=(0, 6), before=self.voice_btn)
        self.voice_bar.set(0)

        def work():
            try:
                voice_models.download(self.app.brain.data_path,
                                      progress=lambda p: self.app.after(0, lambda: self.voice_bar.set(p)))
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
            self.voice_label.configure(text="⚠  " + err, text_color=WARN)
            self.voice_btn.configure(state="normal", text="Try again")
        else:
            self._refresh_voice()
