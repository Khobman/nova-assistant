"""The Help guide window.

"What I can do" is generated from the live tool registry, so it always
matches what this version of Nova can really do - add a tool, and it shows
up here automatically with its risk level.
"""
from __future__ import annotations
import re

import customtkinter as ctk

from ..security.policy import FORBIDDEN
from ..tools import CATEGORY_ORDER
from . import theme as T
from .theme import (ACCENT, ACCENT_HOVER, BG, CARD, FONT, MONO, MUTED, OK, PANEL, TEXT, TIER_STYLE, WARN)

HANDS_FREE_TEXT = [
    ("Turn it on", "Download the speech models once (Settings → Listening), then flip Hands-free at the top. "
                   "The star turns cyan while Nova listens."),
    ("The talk shortcut", "Press Ctrl+Alt+Space in any app (change it in Settings → Listening) and just talk - no "
                          "need to say \"Nova\". Works even when Nova's window is closed to the tray."),
    ("Keep talking", "After Nova answers something you said, it keeps listening for a few seconds, so you can follow "
                     "up (\"and tomorrow?\") without saying \"Nova\" again. Room chatter that isn't a request is "
                     "ignored."),
    ("Interrupt", "While Nova is talking, say \"Nova, stop\" to cut it off, or \"Nova, ...\" to ask something "
                  "else. With loud speakers, a headset works best."),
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
        for name, build in (("What I can do", self._tab_capabilities), ("Talking to Nova", self._tab_handsfree),
                            ("Safety", self._tab_safety)):
            frame = ctk.CTkScrollableFrame(tabs.add(name), fg_color=T.PANEL)
            frame.pack(fill="both", expand=True)
            build(frame)
        tabs.set(tab if tab in ("What I can do", "Talking to Nova", "Safety") else "What I can do")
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
                "brain (see Settings → AI brain).")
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
                     ("new conversation", "forget the last few messages"),
                     ("stop / snooze", "while a timer, reminder or alarm is ringing")]:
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
