"""The assistant core: text in -> safety check -> action -> reply out.

The GUI only talks to `Assistant.handle()` and `Assistant.confirm()`,
so the brain can be upgraded (LLM, memory, plugins) without touching the UI.
"""
from __future__ import annotations
import datetime
import os
from dataclasses import dataclass

from . import actions
from .config import base_dir
from .parser import Intent, parse
from .safety import SafetyGuard


@dataclass
class Reply:
    text: str
    awaiting_confirm: bool = False


class Assistant:
    def __init__(self, cfg: dict, log_dir: str | None = None):
        self.cfg = cfg
        self.guard = SafetyGuard(cfg, log_dir or os.path.join(base_dir(), "logs"))
        self._pending: tuple[str, Intent] | None = None

    def handle(self, text: str) -> Reply:
        intent = parse(text, self.cfg)
        if intent.kind == "chat":
            return Reply(self._chat(intent.target))
        if intent.kind == "unknown":
            self.guard.record(text, intent, "unknown")
            if intent.extra.get("reason") == "not_in_list":
                return Reply(f"I don't know '{intent.target}' yet. Add it to the apps or sites in Settings.")
            return Reply("Sorry, I didn't get that. Try 'open youtube on my personal account' or say 'help'.")

        decision = self.guard.check(intent)
        if not decision.allowed:
            self.guard.record(text, intent, "BLOCKED")
            return Reply(decision.reason)
        if decision.needs_confirm:
            self._pending = (text, intent)
            what = intent.target
            return Reply(f"{decision.reason} Do you want me to open {what}? Say yes or no.".strip(),
                         awaiting_confirm=True)
        return Reply(self._run(text, intent))

    def confirm(self, yes: bool) -> Reply:
        if not self._pending:
            return Reply("There's nothing waiting for a yes or no.")
        text, intent = self._pending
        self._pending = None
        if not yes:
            self.guard.record(text, intent, "declined")
            return Reply("Okay, I won't.")
        return Reply(self._run(text, intent))

    @property
    def awaiting_confirm(self) -> bool:
        return self._pending is not None

    # ---------- internals ----------
    def _run(self, text: str, intent: Intent) -> str:
        try:
            if intent.kind == "open_site":
                msg = actions.open_site(intent.target, self.cfg, intent.account)
            elif intent.kind == "open_url":
                msg = actions.open_url(intent.target, self.cfg, intent.account)
            elif intent.kind == "search":
                msg = actions.google_search(intent.target, self.cfg, intent.account)
            elif intent.kind == "youtube_search":
                msg = actions.youtube_search(intent.target, self.cfg, intent.account)
            elif intent.kind == "open_app":
                msg = actions.open_app(intent.target, self.cfg)
            else:
                msg = "I can't do that."
            self.guard.record(text, intent, "ok")
            return msg
        except Exception as e:  # never crash the app because one action failed
            self.guard.record(text, intent, "error")
            return f"Something went wrong: {e}"

    def _chat(self, topic: str) -> str:
        name = self.cfg.get("assistant_name", "Nova")
        if topic == "greeting":
            return f"Hey! I'm {name}. What do you want to open?"
        if topic == "time":
            return "It's " + datetime.datetime.now().strftime("%I:%M %p").lstrip("0") + "."
        if topic == "date":
            return "Today is " + datetime.datetime.now().strftime("%A, %B %d") + "."
        if topic == "help":
            apps = ", ".join(self.cfg["apps"])
            sites = ", ".join(self.cfg["sites"])
            return ("Try things like: 'open youtube on my personal account', "
                    "'open google classroom on my school account', 'open spotify', "
                    "'search for pizza places near me', 'play lofi on youtube'.\n"
                    f"Apps I can open: {apps}.\nSites I know: {sites}.")
        return "Hi!"
