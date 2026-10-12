"""The assistant core: text in -> security check -> action -> reply out.

The GUI only talks to Assistant, so the brain can be upgraded (LLM, memory,
plugins) without touching the window code.
"""
from __future__ import annotations
import copy
import datetime
import itertools
import os
import time
from dataclasses import dataclass, field

from . import actions
from .config import DEFAULT_CONFIG, data_dir, save_config, config_path
from .parser import Intent, parse, MAX_INPUT
from .security import (AuditLog, SecurityGuard, TrustStore, Tier, CONFIRM_ANY, CONFIRM_NO_VOICE,
                       CONFIRM_BUTTON, is_elevated)

CONFIRM_TIMEOUT = 45  # seconds a yes/no question stays valid
YES = {"yes", "y", "yeah", "yep", "sure", "ok", "okay", "do it", "confirm"}
NO = {"no", "n", "nope", "cancel", "stop", "don't", "dont"}


@dataclass
class Reply:
    text: str
    awaiting_confirm: bool = False
    action_id: int | None = None
    confirm_mode: str = CONFIRM_ANY
    alert: str | None = None            # something the GUI should flag loudly
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Pending:
    action_id: int
    text: str
    intent: Intent
    decision: object
    expires: float


class Assistant:
    def __init__(self, cfg: dict, data_path: str | None = None, elevated: bool | None = None,
                 clock=time.monotonic, cfg_path: str | None = None):
        self.data_path = data_path or data_dir()
        self.cfg_path = cfg_path or (os.path.join(self.data_path, "config.json") if data_path else config_path())
        self.clock = clock
        self.elevated = is_elevated() if elevated is None else elevated
        self.trust = TrustStore(self.data_path, DEFAULT_CONFIG)
        self.audit = AuditLog(os.path.join(self.data_path, "logs"))
        self._ids = itertools.count(1)
        self._pending: _Pending | None = None
        self.guard: SecurityGuard | None = None
        self.load(cfg)

    # ------------------------------------------------------------ config / trust
    def load(self, raw_cfg: dict) -> None:
        """(Re)load config. Unapproved changes are quarantined, not used."""
        self.raw_cfg = raw_cfg
        self.cfg, self.pending_changes = self.trust.effective_config(raw_cfg)
        paused = self.guard.paused if self.guard else False
        self.guard = SecurityGuard(self.cfg, self.trust, elevated=self.elevated)
        self.guard.paused = paused
        self.audit.log_text = self.cfg["safety"].get("log_command_text", True)
        self._pending = None
        if self.pending_changes:
            self.audit.write("config_quarantined", changes=[c.describe() for c in self.pending_changes])

    def approve_changes(self) -> str:
        self.audit.write("config_approved", changes=[c.describe() for c in self.pending_changes])
        self.trust.approve(self.raw_cfg)
        self.load(self.raw_cfg)
        return "Changes approved and active."

    def reject_changes(self) -> str:
        self.audit.write("config_rejected", changes=[c.describe() for c in self.pending_changes])
        reverted = self.trust.reverted(self.raw_cfg)
        save_config(reverted, self.cfg_path)
        self.load(reverted)
        return "Changes rejected. config.json was put back to your approved version."

    @property
    def quarantined_names(self) -> set[str]:
        return {c.name for c in self.pending_changes if c.section in ("apps", "sites")}

    # ------------------------------------------------------------ requests
    def handle(self, text: str, source: str = "text") -> Reply:
        if not isinstance(text, str) or not text.strip():
            return Reply("I didn't catch anything.")
        if len(text) > MAX_INPUT:
            return Reply("That's too long for one command. Try something shorter.")
        self._pending = None  # a new request cancels any unanswered question

        intent = parse(text, self.cfg, source)
        if intent.kind == "chat":
            return Reply(self._chat(intent.target))
        if intent.kind == "unknown":
            self.audit.write("unknown", text=text, source=source)
            name = intent.target
            if name in self.quarantined_names:
                return Reply(f"'{name}' was added to your settings outside of me, so it's on hold until you "
                             "approve it. Click the yellow Review button on the left.")
            if intent.extra.get("reason") == "not_in_list":
                return Reply(f"I don't know '{name}' yet. Add it in Settings, then approve it.")
            return Reply("Sorry, I didn't get that. Try 'open youtube on my personal account' or say 'help'.")

        decision = self.guard.evaluate(intent)
        if not decision.allowed:
            return self._blocked(text, intent, decision)

        if decision.needs_confirm:
            aid = next(self._ids)
            self._pending = _Pending(aid, text, intent, decision, self.clock() + CONFIRM_TIMEOUT)
            self.audit.write("confirm_asked", kind=intent.kind, target=intent.target, account=intent.account,
                             tier=decision.tier.name, source=source, text=text)
            how = {CONFIRM_ANY: "Say or type yes / no, or use the buttons.",
                   CONFIRM_NO_VOICE: "Since this came by voice, please click Yes or type yes to confirm.",
                   CONFIRM_BUTTON: "Please click the Yes button to confirm."}[decision.confirm_mode]
            warn = " ".join(decision.warnings)
            return Reply(f"{warn} Should I {self._describe(intent)}? {how}".strip(),
                         awaiting_confirm=True, action_id=aid, confirm_mode=decision.confirm_mode,
                         warnings=decision.warnings)
        return Reply(self._run(text, intent, decision))

    def confirm(self, yes: bool, via: str = "button", action_id: int | None = None) -> Reply:
        """via: 'button' (clicked), 'typed', or 'voice' (spoken)."""
        p = self._pending
        if p is None:
            return Reply("There's nothing waiting for a yes or no.")
        if action_id is not None and action_id != p.action_id:
            return Reply("That confirmation was for a different request, so I ignored it.")
        if self.clock() > p.expires:
            self._pending = None
            self.audit.write("confirm_expired", kind=p.intent.kind, target=p.intent.target)
            return Reply("That question timed out, so I didn't do it. Ask again if you still want it.")
        if not yes:
            self._pending = None
            self.audit.write("declined", kind=p.intent.kind, target=p.intent.target, via=via)
            return Reply("Okay, I won't.")
        mode = p.decision.confirm_mode
        if (mode == CONFIRM_BUTTON and via != "button") or (mode == CONFIRM_NO_VOICE and via == "voice"):
            return Reply("For safety, this one needs a click on the Yes button.",
                         awaiting_confirm=True, action_id=p.action_id, confirm_mode=mode)
        self._pending = None
        # Re-check: settings, pause or limits may have changed while we waited.
        fresh = self.guard.evaluate(p.intent)
        if not fresh.allowed:
            return self._blocked(p.text, p.intent, fresh)
        if fresh.tier > p.decision.tier:
            return Reply("Something changed since I asked, so I'm not doing it. Please ask again.")
        return Reply(self._run(p.text, p.intent, fresh, confirmed_via=via))

    def interpret_yes_no(self, text: str) -> bool | None:
        t = text.strip().lower().rstrip(".!")
        return True if t in YES else False if t in NO else None

    @property
    def awaiting_confirm(self) -> bool:
        return self._pending is not None and self.clock() <= self._pending.expires

    def set_paused(self, paused: bool, reason: str = "user") -> None:
        self.guard.paused = paused
        self._pending = None
        self.audit.write("paused" if paused else "resumed", reason=reason)

    # ------------------------------------------------------------ internals
    def _blocked(self, text: str, intent: Intent, decision) -> Reply:
        self.audit.write("blocked", kind=intent.kind, target=intent.target, account=intent.account,
                         source=intent.source, reason=decision.reason, text=text)
        alert = None
        if decision.security_block and self.guard.monitor.record_block():
            self.set_paused(True, reason="auto: repeated blocked requests")
            alert = ("I blocked several risky requests in a row, so I've paused myself to be safe. "
                     "Check the activity log, then press Resume if everything looks fine.")
        return Reply(decision.reason, alert=alert)

    def _run(self, text: str, intent: Intent, decision, confirmed_via: str | None = None) -> str:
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
                return "I can't do that."
            if decision.pin:
                self.trust.pin(*decision.pin)
            self.guard.monitor.record_action(self.guard.signature(intent))
            self.audit.write("action", kind=intent.kind, target=intent.target, account=intent.account,
                             tier=decision.tier.name, source=intent.source, confirmed_via=confirmed_via, text=text)
            return msg
        except actions.ActionError as e:
            self.audit.write("action_refused", kind=intent.kind, target=intent.target, reason=str(e))
            return f"I stopped because {e}."
        except Exception as e:  # never crash the app because one action failed
            self.audit.write("action_error", kind=intent.kind, target=intent.target, error=type(e).__name__)
            return "Something went wrong opening that."

    @staticmethod
    def _describe(intent: Intent) -> str:
        acct = f" on your {intent.account} account" if intent.account else ""
        return {
            "open_url": f"open {intent.target}{acct}",
            "open_app": f"open {intent.target}",
            "open_site": f"open {intent.target}{acct}",
            "search": f"search Google for '{intent.target}'",
            "youtube_search": f"search YouTube for '{intent.target}'",
        }.get(intent.kind, f"do '{intent.kind}'")

    def _chat(self, topic: str) -> str:
        name = self.cfg.get("assistant_name", "Nova")
        if topic == "greeting":
            return f"Hey! I'm {name}. What do you want to open?"
        if topic == "time":
            return "It's " + datetime.datetime.now().strftime("%I:%M %p").lstrip("0") + "."
        if topic == "date":
            return "Today is " + datetime.datetime.now().strftime("%A, %B %d") + "."
        if topic == "help":
            return ("Try: 'open youtube on my personal account', 'open google classroom on my school account', "
                    "'open spotify', 'search for pizza near me', 'play lofi on youtube'.\n"
                    f"Apps I can open: {', '.join(self.cfg['apps'])}.\nSites I know: {', '.join(self.cfg['sites'])}.")
        return "Hi!"
