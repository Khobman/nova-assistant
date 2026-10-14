"""The card that slides up in the corner of the screen when a timer, reminder or alarm goes off.

It floats above other apps (even when Nova's window is closed to the tray) until you click Done or Snooze, or say
"stop" / "snooze". Alarms keep chiming until you answer (up to 10 minutes); timers and reminders chime twice.
"""
from __future__ import annotations
import datetime as dt
import tkinter as tk

import customtkinter as ctk

from . import sound
from . import theme as T

KEY = "#010203"                       # see-through colour for the rounded corners
W, H = 392, 168
TITLES = {"timer": "Time's up", "reminder": "Reminder", "alarm": "Alarm"}


class AlertCard(ctk.CTkToplevel):
    def __init__(self, app, reminder, missed: bool = False, stack: int = 0):
        super().__init__(app)
        self.app, self.r = app, reminder
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        try:
            self.attributes("-transparentcolor", KEY)
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.configure(fg_color=KEY)
        self._chimes = 0
        self._alive = True
        self.closed_by = "button"

        card = ctk.CTkFrame(self, fg_color=T.PANEL, corner_radius=18, border_width=1,
                            border_color=T.GOLD if reminder.kind != "reminder" else T.LINE)
        card.pack(fill="both", expand=True)
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(14, 0))
        ctk.CTkLabel(top, text="✦", text_color=T.GOLD, font=(T.FONT, 16)).pack(side="left")
        heading = TITLES.get(reminder.kind, "Reminder") + (" (missed)" if missed else "")
        ctk.CTkLabel(top, text=heading, text_color=T.GOLD, font=(T.FONT, 13)).pack(side="left", padx=(8, 0))
        when = dt.datetime.fromtimestamp(reminder.due).strftime("%I:%M %p").lstrip("0")
        ctk.CTkLabel(top, text=when, text_color=T.FAINT, font=(T.NUM, 13)).pack(side="right")
        ctk.CTkLabel(card, text=self.message(), text_color=T.TEXT, font=(T.DISPLAY, 19), anchor="w",
                     justify="left", wraplength=W - 44).pack(fill="x", padx=18, pady=(8, 0))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", side="bottom", padx=16, pady=(0, 14))
        ctk.CTkButton(row, text="Done", width=92, height=34, corner_radius=17, fg_color=T.GOLD,
                      hover_color=T.GOLD_HOVER, text_color=T.GOLD_INK, font=(T.FONT, 13, "bold"),
                      command=self.done).pack(side="right")
        ctk.CTkButton(row, text="Snooze 5 min", width=116, height=34, corner_radius=17, fg_color="transparent",
                      border_width=1, border_color=T.LINE, hover_color=T.CARD, text_color=T.TEXT,
                      font=(T.FONT, 13), command=self.snooze).pack(side="right", padx=8)

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self._x = sw - W - 24
        self._y_end = sh - H - 64 - stack * (H + 12)          # above the taskbar; several stack upwards
        self._y = self._y_end + 40
        self.geometry(f"{W}x{H}+{self._x}+{self._y}")
        self._slide(0)
        self._ring()

    def message(self) -> str:
        r = self.r
        if r.kind == "timer":
            return f"{r.text} timer is done." if r.text else "Your timer is done."
        if r.kind == "alarm":
            return r.text or "Time to get up."
        return r.text[:1].upper() + r.text[1:]

    def spoken(self) -> str:
        r = self.r
        if r.kind == "timer":
            return f"Your {r.text} timer is done." if r.text else "Your timer is done."
        if r.kind == "alarm":
            return f"It's {dt.datetime.now().strftime('%I:%M').lstrip('0')}. " + (r.text or "Time to get up.")
        return "Reminder: " + r.text

    # ------------------------------------------------------------ motion + sound
    def _slide(self, step: int):
        if not self._alive:
            return
        n = 12
        f = 1 - (1 - (step + 1) / n) ** 3                       # ease-out
        y = int(self._y_end + 40 * (1 - f))
        try:
            self.geometry(f"{W}x{H}+{self._x}+{y}")
            self.attributes("-alpha", min(1.0, 0.15 + f))
        except tk.TclError:
            return
        if step + 1 < n:
            self.after(16, lambda: self._slide(step + 1))

    def _ring(self):
        if not self._alive:
            return
        limit = 240 if self.r.kind == "alarm" else 2              # alarms: until answered (10 min max)
        if self._chimes >= limit:
            return
        sound.play("alarm" if self.r.kind == "alarm" else "chime")
        self._chimes += 1
        self.after(2500 if self.r.kind == "alarm" else 1800, self._ring)

    # ------------------------------------------------------------ answers
    def done(self):
        self._close()
        self.app.alert_closed(self, snoozed=False)

    def snooze(self):
        self._close()
        self.app.alert_closed(self, snoozed=True)

    def _close(self):
        self._alive = False
        try:
            self.destroy()
        except tk.TclError:
            pass
