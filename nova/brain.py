"""The assistant core. Every request - quick command or multi-step AI task -
ends up in execute_tool(), the ONE place actions happen:

    tool.prepare()  ->  guard.review()  ->  ask you (if needed)  ->  plan.run()

The window talks to Nova through a Channel (say / progress / confirm / ask),
so the same brain works with the GUI, hands-free voice, or tests.
"""
from __future__ import annotations
import copy
import datetime
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Protocol

from . import actions
from .catalog import AppCatalog
from .memory import MemoryStore
from .reminders import ReminderStore
from .vocab import Vocabulary
from .config import DEFAULT_CONFIG, base_dir, config_path, data_dir, save_config
from .parser import MAX_INPUT, MEDIA_SITES, Intent, parse
from .security import (CONFIRM_ANY, CONFIRM_BUTTON, CONFIRM_NO_VOICE, AuditLog, FileScope, SafeFetcher,
                       SecurityGuard, Tier, TrustStore, is_elevated, known_folders, policy)
from .security import validators
from .security.files import validate_extra_folder
from .tools import Context, Source, ToolResult, UndoJournal, default_toolbox
from .tools.base import ToolError

YES = {"yes", "y", "yeah", "yep", "sure", "ok", "okay", "do it", "confirm", "go ahead", "yes please"}
NO = {"no", "n", "nope", "cancel", "stop", "don't", "dont", "no thanks", "never mind", "nevermind"}
HISTORY_TURNS = 3
HISTORY_TTL = 600  # seconds


# ------------------------------------------------------------------ channel
@dataclass
class ConfirmRequest:
    summary: str
    tier: Tier
    mode: str
    details: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tool: str = ""


@dataclass
class ConfirmAnswer:
    yes: bool
    via: str = "button"     # button | typed | voice | timeout


class Channel(Protocol):
    def say(self, text: str, kind: str = "reply", sources: list[Source] | None = None) -> None: ...
    def progress(self, text: str, speak: bool = True) -> None: ...
    def confirm(self, req: ConfirmRequest) -> ConfirmAnswer: ...
    def ask(self, question: str) -> str | None: ...


def via_allowed(via: str, mode: str) -> bool:
    if via == "timeout":
        return False
    if mode == CONFIRM_BUTTON:
        return via == "button"
    if mode == CONFIRM_NO_VOICE:
        return via in ("button", "typed")
    return True


@dataclass
class Task:
    source: str = "text"
    tainted: bool = False
    cancel: threading.Event = field(default_factory=threading.Event)
    from_agent: bool = False
    sources: list = field(default_factory=list)


def _original_case(original: str, lowered: str) -> str:
    """The parser works in lowercase; memories and reminders keep the capitals you used ("Aisha", "Mom")."""
    i = original.lower().find(lowered)
    if i >= 0:
        return original[i:i + len(lowered)]
    words = {w.lower(): w for w in re.findall(r"[\w']+", original)}
    return " ".join(words.get(w, w) for w in lowered.split(" "))


# ------------------------------------------------------------------ assistant
class Assistant:
    def __init__(self, cfg: dict, data_path: str | None = None, elevated: bool | None = None,
                 clock=time.monotonic, cfg_path: str | None = None, llm=None, fetcher=None,
                 platform: str = sys.platform, folders: dict[str, str] | None = None, catalog=None):
        self.data_path = data_path or data_dir()
        self.cfg_path = cfg_path or (os.path.join(self.data_path, "config.json") if data_path else config_path())
        self.clock = clock
        self.platform = platform
        self.elevated = is_elevated() if elevated is None else elevated
        self.trust = TrustStore(self.data_path, DEFAULT_CONFIG)
        self.audit = AuditLog(os.path.join(self.data_path, "logs"))
        self.journal = UndoJournal(os.path.join(self.data_path, "undo.json"))
        self.toolbox = default_toolbox()
        self.catalog = catalog if catalog is not None else AppCatalog()
        self.vocab = Vocabulary(os.path.join(self.data_path, "vocab.json"))
        self.reminders = ReminderStore(os.path.join(self.data_path, "reminders.json"))
        self.memory = MemoryStore(os.path.join(self.data_path, "memory.json"))
        self.last_voice: str | None = None          # what Nova last heard (for "I meant ...")
        self.browser = None             # Nova's own browser, started on first use
        self.desktop = None             # app control session
        self._llm_override, self._fetcher_override, self._folders = llm, fetcher, folders
        self.guard: SecurityGuard | None = None
        self.history: list[dict] = []
        self.lock = threading.RLock()
        self.current: Task | None = None
        self.load(cfg)

    # ------------------------------------------------------------ config / trust
    def load(self, raw_cfg: dict) -> None:
        self.raw_cfg = raw_cfg
        self.cfg, self.pending_changes = self.trust.effective_config(raw_cfg)
        paused = self.guard.paused if self.guard else False
        self.guard = SecurityGuard(self.cfg, elevated=self.elevated, platform=self.platform, clock=self.clock)
        self.guard.paused = paused
        self.audit.log_text = self.cfg["safety"].get("log_command_text", True)
        protected = [self.data_path, base_dir()]
        roots = dict(self._folders or known_folders())
        self.folder_warnings = []
        for extra in self.cfg.get("files", {}).get("extra_folders", []):
            err = validate_extra_folder(extra, protected=protected)
            if err:
                self.folder_warnings.append(f"Extra folder '{extra}' ignored: {err}")
            else:
                roots[os.path.basename(os.path.normpath(extra)).lower() or extra] = extra
        # File paths are always real paths on THIS computer, so the sandbox follows the real OS
        # (self.platform can be overridden in tests to simulate app launching on another OS).
        self.scope = FileScope(roots, protected=protected, platform=sys.platform)
        self.fetcher = self._fetcher_override or SafeFetcher(self.cfg["safety"]["blocked_domains"])
        self.llm = self._llm_override
        if self.llm is None and self.cfg["ai"].get("enabled"):
            from .agent.llm import LLMError, OllamaLLM
            try:
                self.llm = OllamaLLM(self.cfg["ai"]["ollama_url"], self.cfg["ai"]["model"])
            except LLMError:
                self.llm = None
        if self.pending_changes:
            self.audit.write("config_quarantined", changes=[c.describe() for c in self.pending_changes])

    def approve_changes(self) -> str:
        self.audit.write("config_approved", changes=[c.describe() for c in self.pending_changes])
        self.trust.approve(self.raw_cfg)
        self.load(self.raw_cfg)
        return "Changes approved and active."

    def account_problems(self) -> list[str]:
        """Accounts pointing at a Chrome profile that doesn't exist on this PC."""
        from .chrome_profiles import profile_exists
        return [a for a, v in self.cfg.get("accounts", {}).items()
                if profile_exists(v.get("chrome_profile", "")) is False]

    def set_account_profiles(self, mapping: dict[str, str]) -> str:
        """Called by the account picker (Help -> Setup). You chose these inside Nova, so they're approved.

        Refuses while other settings changes are waiting for review, so this can never be used
        to approve something you haven't seen.
        """
        if self.pending_changes:
            raise ValueError("Please review the waiting settings changes first (click Reload).")
        new = copy.deepcopy(self.raw_cfg)
        for account, folder in mapping.items():
            if account not in new.get("accounts", {}):
                raise ValueError(f"Unknown account '{account}'.")
            if not validators.validate_profile_name(folder):
                raise ValueError(f"'{folder}' isn't a valid Chrome profile name.")
            new["accounts"][account]["chrome_profile"] = folder
        save_config(new, self.cfg_path)
        self.audit.write("accounts_set", accounts=dict(mapping))
        self.trust.approve(new)
        self.load(new)
        return "Saved. " + ", ".join(f"{a.capitalize()} → {f}" for a, f in mapping.items()) + "."

    def reject_changes(self) -> str:
        self.audit.write("config_rejected", changes=[c.describe() for c in self.pending_changes])
        reverted = self.trust.reverted(self.raw_cfg)
        save_config(reverted, self.cfg_path)
        self.load(reverted)
        return "Changes rejected. config.json was put back to your approved version."

    @property
    def quarantined_names(self) -> set[str]:
        return {c.name for c in self.pending_changes if c.section in ("apps", "sites")}

    def set_paused(self, paused: bool, reason: str = "user") -> None:
        self.guard.paused = paused
        if paused and self.current:
            self.current.cancel.set()
        self.audit.write("paused" if paused else "resumed", reason=reason)

    @property
    def browser_session(self):
        """Nova's own browser window (created on first use; the window opens only when a page is opened)."""
        if self.browser is None:
            from .browser import BrowserSession
            self.browser = BrowserSession(os.path.join(self.data_path, "browser"),
                                          lambda: self.cfg["safety"].get("blocked_domains", []))
        return self.browser

    @property
    def desktop_session(self):
        if self.desktop is None:
            from .desktop import DesktopSession
            self.desktop = DesktopSession()
        return self.desktop

    def shutdown(self) -> None:
        self.cancel_current()
        if self.browser is not None:
            self.browser.close()

    def cancel_current(self) -> None:
        if self.current:
            self.current.cancel.set()

    def ai_status(self) -> tuple[bool, str]:
        if self.llm is None:
            if not self.cfg["ai"].get("enabled"):
                return False, "AI brain is turned off in settings."
            return False, "AI brain isn't set up."
        return self.llm.status()

    @staticmethod
    def interpret_yes_no(text: str) -> bool | None:
        t = text.strip().lower().rstrip(".!")
        return True if t in YES else False if t in NO else None

    # ------------------------------------------------------------ requests
    def run(self, text: str, channel: Channel, source: str = "text", task: Task | None = None) -> None:
        """Handle one request end to end. Blocking - call from a worker thread."""
        if not isinstance(text, str) or not text.strip():
            return channel.say("I didn't catch anything.")
        if len(text) > MAX_INPUT:
            return channel.say("That's too long for one command. Try something shorter.")
        task = task or Task(source=source)
        task.source = source
        with self.lock:
            self.current = task
            try:
                self._run(text, channel, task)
            finally:
                self.current = None

    def _run(self, text: str, channel: Channel, task: Task) -> None:
        if task.source == "voice":
            fixed = self.vocab.apply(text)
            if fixed != text:
                channel.progress(f"Heard “{text}” → using “{fixed}”", speak=False)
            heard, text = text, fixed
        intent = parse(text, self.cfg, task.source, self.catalog)
        if intent.kind == "correction":
            return self._correction(intent.target, channel, task)
        if intent.kind == "teach":
            why = self.vocab.add_correction(intent.target, intent.extra.get("meant", ""))
            return channel.say(why or f"Got it. When I hear “{intent.target}”, I'll take it as "
                                      f"“{intent.extra.get('meant')}”.")
        if intent.kind == "forget_correction":
            return channel.say("Forgotten." if self.vocab.forget(intent.target) else
                               f"I didn't have a correction for “{intent.target}”.")
        if task.source == "voice":
            self.last_voice = heard
        if intent.kind == "chat":
            return channel.say(self._chat(intent.target), kind=intent.target if intent.target in ("help", "updates")
                               else "reply")

        if intent.kind == "recall" and intent.target == "name":
            name = self.memory.user_name
            return channel.say(f"You're {name}." if name else "You haven't told me your name yet. Say “call me …”.")
        if intent.kind == "weather":
            intent.extra["question"] = text
        if intent.kind in ("remember", "set_reminder") and intent.target:
            intent.target = _original_case(text, intent.target)
        if not self._fill_missing(intent, channel):
            return channel.say("Okay, never mind.", kind="info")
        if intent.kind == "question":
            hit = self.memory.answer(intent.target)
            if hit:
                return channel.say(f"You told me on {hit.when()}: “{hit.text}”.")
        if self._quick_files(intent, task, channel):
            return
        quick = self._quick_tool(intent)
        if quick:
            name, args = quick
            res = self.execute_tool(name, args, task, channel)
            if res.ok:
                self._learn_names(name, res.text)
                if name == "spotify_play" and intent.extra.get("shuffle"):
                    more = self.execute_tool("spotify_control", {"action": "shuffle_on"}, task, channel)
                    res.text = res.text.rstrip() + (" Shuffle is on." if more.ok else f" ({more.text})")
            return channel.say(res.text, kind="reply" if res.ok else "info")

        if intent.kind == "unknown" and intent.target in self.quarantined_names:
            return channel.say(f"'{intent.target}' was added to your settings outside of me, so it's on hold until "
                               "you approve it. Click the yellow Review button on the left.")

        ready, why = self.ai_status() if self.llm else (False, "")
        if ready:
            from .agent.agent import Agent
            return Agent(self).run(text, task, channel)

        self.audit.write("unknown", text=text, source=task.source)
        if intent.kind == "question":
            return self._research_without_ai(intent.target, task, channel)
        hint = f" ({why})" if why else ""
        if intent.extra.get("reason") == "not_in_list":
            return channel.say(f"I don't know '{intent.target}' yet. Add it in Settings, or set up the free AI brain "
                               f"so I can handle more{hint}. Say 'help' to see what I can do.")
        return channel.say("Sorry, I didn't get that. Try 'open youtube on my personal account', or say 'help'. "
                           f"For bigger tasks I need the free AI brain{hint}.")

    def _fill_missing(self, intent: Intent, channel: Channel) -> bool:
        """'Set a timer' -> 'For how long?'. Returns False if you didn't answer."""
        from . import reminders as R
        k = intent.kind
        if k == "set_timer" and not intent.target:
            ans = channel.ask("For how long?")
            if not ans or not R.parse_duration(ans.lower()):
                return False
            intent.target = ans
        elif k == "set_reminder":
            if not intent.target:
                ans = channel.ask("What should I remind you about?")
                if not ans:
                    return False
                intent.target = ans.strip()
            if not intent.extra.get("when"):
                ans = channel.ask("When should I remind you?")
                if not ans or not R.parse_when(ans):
                    return False
                intent.extra["when"] = ans
        elif k == "set_alarm" and not intent.target:
            ans = channel.ask("What time should the alarm go off?")
            if not ans:
                return False
            intent.target = ans
        return True

    def save_pref(self, section: str, key: str, value) -> None:
        """Remember a harmless preference you gave (like your weather city) in config.json."""
        if (section, key) not in (("weather", "city"), ("weather", "units"), ("voice", "voice"), ("voice", "speed"),
                                  ("voice", "engine"), ("voice", "follow_up"), ("voice", "barge_in"),
                                  ("voice", "hotkey"), ("voice", "speech_model"), ("voice", "speak_replies"),
                                  ("voice", "hands_free"), ("voice", "microphone"), ("ui", "start_with_windows"), ("ui", "close_to_tray"), ("ui", "check_updates"),
                                  ("ai", "vision_model")):
            raise ValueError(f"{section}.{key} can't be changed this way.")
        self.cfg.setdefault(section, {})[key] = value
        self.raw_cfg.setdefault(section, {})[key] = value
        save_config(self.raw_cfg, self.cfg_path)

    def _correction(self, meant: str, channel: Channel, task: Task) -> None:
        """'I meant Spotify' - redo the last voice command with the right words and remember the fix."""
        if not self.last_voice:
            return self._run(meant, channel, task)
        learned = self.vocab.learn_from_retry(self.last_voice, meant)
        if learned:
            channel.progress("Learned: " + ", ".join(f"“{h}” means “{m}”" for h, m in learned), speak=False)
        retry = meant
        if len(meant.split()) <= 3 and learned:      # "I meant Spotify" -> redo the whole command with the fix
            retry = self.vocab.apply(self.last_voice)
        self.last_voice = None
        return self._run(retry, channel, task)

    def _learn_names(self, tool: str, text: str) -> None:
        """After playing/opening something, remember its name so speech recognition spells it right."""
        if tool not in ("spotify_play", "youtube_play", "stream_play", "pick_on_page", "open_app"):
            return
        m = re.search(r"Playing “?(.+?)”?(?: by (.+?))? (?:on|from) ", text) or re.search(r"Opening (.+?)\.", text)
        if m:
            names = [g for g in m.groups() if g]
            if tool == "youtube_play":
                names = names[1:] if len(names) > 1 else []          # channel names, not long video titles
            self.vocab.add_names(*names)

    def _quick_tool(self, intent: Intent) -> tuple[str, dict] | None:
        k, t, a = intent.kind, intent.target, intent.account
        return {
            "open_site": ("open_website", {"name": t, "account": a}),
            "open_app": ("open_app", {"name": t}),
            "search": ("google_search", {"query": t, "account": a}),
            "youtube_search": ("youtube_search", {"query": t, "account": a}),
            "open_url": ("open_url", {"url": t, "account": a}),
            "switch": ("switch_to_app", {"name": t}),
            "list_windows": ("list_open_windows", {}),
            "search_in": ("search_in", {"service": intent.extra.get("service", ""), "query": t, "account": a}),
            "media": ("media_control", {"action": t, "steps": intent.extra.get("steps", 5)}),
            "settings": ("open_settings_page", {"page": t}),
            "spotify_play": ("spotify_play", {"request": t}),
            "spotify_control": ("spotify_control", {"action": t}),
            "youtube_play": ("youtube_play", {"request": t}),
            "stream_play": ("stream_play", {"service": intent.extra.get("service", ""), "title": t}),
            "pick_on_page": ("pick_on_page", {"request": t}),
            "video_control": ("video_control", {"action": t}),
            "media_site": ("browser_open", {"url": MEDIA_SITES.get(t, "")}),
            "undo": ("undo_last_change", {}),
            "open_folder": ("open_folder", {"path": t}),
            "set_timer": ("set_timer", {"duration": t, "label": intent.extra.get("label", "")}),
            "set_reminder": ("set_reminder", {"when": intent.extra.get("when", ""), "text": t}),
            "set_alarm": ("set_alarm", {"time": t}),
            "list_reminders": ("list_reminders", {"kind": t}),
            "cancel_reminder": ("cancel_reminder", {"which": t, "kind": intent.extra.get("kind", "")}),
            "remember": ("remember", {"fact": t, "_kind": intent.extra.get("kind", "fact")}),
            "recall": ("recall", {"query": t}),
            "forget_memory": ("forget_memory", {"what": t}),
            "look_at_screen": ("look_at_screen", {"question": t, "target": intent.extra.get("target", "window")}),
            "weather": ("weather", {"place": t, "day": intent.extra.get("day", "today"),
                                    "_question": intent.extra.get("question", "")}),
            "now_playing": ("now_playing", {}),
        }.get(k)

    def _quick_files(self, intent: Intent, task: Task, channel: Channel) -> bool:
        """Simple file commands that work without the AI. Returns True if handled."""
        if intent.kind == "find_files":
            words = intent.target.lower()
            kind = next((k for k in ("zip", "pdf", "image", "video", "audio", "document", "spreadsheet",
                                     "presentation") if k in words), None)
            name = re.sub(r"\b(zip|pdf|image|video|audio|document|spreadsheet|presentation|files?|i|just|"
                          r"downloaded|latest|newest|recent|my|the|that|a|s)\b", " ", words)
            name = " ".join(name.split())
            args = {"kind": kind} if kind else {}
            if name:
                args["name"] = name
            if "download" in words:
                args["folder"] = "Downloads"
            res = self.execute_tool("find_files", args, task, channel)
            channel.say(res.text, kind="reply" if res.ok else "info")
            return True
        if intent.kind == "extract_latest_zip":
            zips = []
            for root in [self.scope.roots.get("downloads")] if self.scope.roots.get("downloads") else []:
                for fn in os.listdir(root) if os.path.isdir(root) else []:
                    p = os.path.join(root, fn)
                    if fn.lower().endswith(".zip") and os.path.isfile(p):
                        zips.append((os.path.getmtime(p), p))
            if not zips:
                channel.say("I couldn't find any ZIP files in your Downloads folder.")
                return True
            newest = max(zips)[1]
            channel.progress(f"Newest ZIP in Downloads: {os.path.basename(newest)}", speak=False)
            res = self.execute_tool("extract_zip", {"zip_path": newest}, task, channel)
            channel.say(res.text, kind="reply" if res.ok else "info")
            return True
        return False

    def _research_without_ai(self, question: str, task: Task, channel: Channel) -> None:
        res = self.execute_tool("web_search", {"query": question}, task, channel)
        if not res.ok:
            return channel.say(res.text)
        lines = []
        for block in res.text.split("\n[")[1:4]:
            title, _, rest = block.partition("\n")
            snippet = rest.strip().split("\n")[-1].strip()
            lines.append(f"[{title.split(']')[0]}] {title.split('] ', 1)[-1]}: {snippet}")
        channel.say("Here's what I found:\n" + "\n".join(lines) +
                    "\n\n(Set up the free AI brain in Help → Setup and I'll read the pages and summarize them for you.)",
                    sources=res.sources[:3])

    def open_source_link(self, url: str, channel: Channel) -> None:
        """You clicked a source link Nova showed you."""
        task = Task(source="button")
        res = self.execute_tool("open_source_link", {"url": url}, task, channel)
        if not res.ok:
            channel.say(res.text)

    # ------------------------------------------------------------ THE action path
    def execute_tool(self, name: str, args: dict, task: Task, channel: Channel) -> ToolResult:
        tool = self.toolbox.get(name)
        if tool is None or (task.from_agent and not tool.for_agent):
            cap = policy.get(name)
            if cap and cap.tier == Tier.FORBIDDEN:
                return self._blocked(name, args, task, channel, f"'{cap.description}' is permanently off-limits.",
                                     security=True)
            return ToolResult(f"There's no tool called '{name}'.", ok=False)
        if not isinstance(args, dict):
            args = {}

        pre = self.guard.preflight(name)
        if not pre.allowed:
            return self._blocked(name, args, task, channel, pre.reason, pre.security_block)
        ctx = self._context(task, channel)
        try:
            plan = tool.prepare(args, ctx)
        except ToolError as e:
            return self._blocked(name, args, task, channel, str(e), e.security)

        decision = self.guard.review(name, plan, task.source, task.tainted)
        if not decision.allowed:
            return self._blocked(name, args, task, channel, decision.reason, decision.security_block)

        if decision.needs_confirm:
            req = ConfirmRequest(plan.summary, decision.tier, decision.confirm_mode, plan.details,
                                 decision.warnings, name)
            self.audit.write("confirm_asked", tool=name, summary=plan.summary, tier=decision.tier.name,
                             source=task.source, tainted=task.tainted)
            ans = self._confirm(channel, req)
            self.audit.write("confirm_answer", tool=name, yes=ans.yes, via=ans.via)
            if not ans.yes:
                return ToolResult("The user said no (or didn't answer in time), so I didn't do it." if task.from_agent
                                  else ("That question timed out, so I didn't do it." if ans.via == "timeout"
                                        else "Okay, I won't."), ok=False)
            again = self.guard.preflight(name)          # paused while we waited?
            if not again.allowed:
                return ToolResult(again.reason, ok=False)

        if task.cancel.is_set():
            return ToolResult("Stopped.", ok=False)
        if task.from_agent and tool.tier != Tier.SAFE:
            channel.progress(plan.summary, speak=False)
        try:
            result = plan.run()
        except ToolError as e:
            result = ToolResult(str(e), ok=False)
        except actions.ActionError as e:
            result = ToolResult(f"I stopped because {e}.", ok=False)
        except Exception as e:  # never crash because one action failed
            self.audit.write("action_error", tool=name, error=type(e).__name__)
            result = ToolResult(f"Something went wrong: {type(e).__name__}.", ok=False)
        self.guard.record(plan, name)
        if result.untrusted:
            task.tainted = True
        if tool.tier != Tier.SAFE:
            self.audit.write("action", tool=name, summary=plan.summary, ok=result.ok, tier=decision.tier.name,
                             source=task.source, agent=task.from_agent, tainted=task.tainted)
        return result

    def _context(self, task: Task, channel: Channel) -> Context:
        ctx = Context(self.cfg, self.scope, self.trust, self.journal, self.fetcher, self.platform,
                      cancel=task.cancel, channel=channel, catalog=self.catalog, task=task)
        ctx.browser = self.browser_session
        ctx.desktop = self.desktop_session
        ctx.reminders, ctx.memory, ctx.save_pref = self.reminders, self.memory, self.save_pref
        ctx.sources = task.sources      # source numbers stay consistent across a whole task
        return ctx

    def _confirm(self, channel: Channel, req: ConfirmRequest) -> ConfirmAnswer:
        ans = channel.confirm(req)
        if ans.yes and not via_allowed(ans.via, req.mode):
            channel.say("For safety, this one needs " + ("a click on the Yes button."
                        if req.mode == CONFIRM_BUTTON else "you to click Yes or type yes (not say it)."))
            ans = channel.confirm(req)
            if ans.yes and not via_allowed(ans.via, req.mode):
                return ConfirmAnswer(False, ans.via)
        return ans

    def _blocked(self, name, args, task: Task, channel: Channel, reason: str, security: bool) -> ToolResult:
        self.audit.write("blocked", tool=name, args=str(args)[:200], reason=reason, source=task.source,
                         agent=task.from_agent, tainted=task.tainted)
        if security and self.guard.monitor.record_block():
            self.set_paused(True, reason="auto: repeated blocked requests")
            task.cancel.set()
            channel.say("I blocked several risky requests in a row, so I've paused myself to be safe. Check the "
                        "activity log, then press Resume if everything looks fine.", kind="alert")
        return ToolResult(reason, ok=False)

    # ------------------------------------------------------------ memory for follow-ups
    def remember(self, user: str, answer: str, tainted: bool) -> None:
        now = self.clock()
        self.history = [h for h in self.history if now - h["t"] < HISTORY_TTL][-(HISTORY_TURNS - 1):]
        self.history.append({"user": user[:500], "answer": answer[:1500], "tainted": tainted, "t": now})

    def recent_history(self) -> tuple[list[dict], bool]:
        now = self.clock()
        hist = [h for h in self.history if now - h["t"] < HISTORY_TTL]
        return hist, any(h["tainted"] for h in hist)

    def forget(self) -> None:
        self.history.clear()

    # ------------------------------------------------------------ chat
    def _chat(self, topic: str) -> str:
        name = self.cfg.get("assistant_name", "Nova")
        if topic == "greeting":
            who = self.memory.user_name
            return f"Hey{' ' + who if who else ''}! What can I do for you?"
        if topic == "time":
            return "It's " + datetime.datetime.now().strftime("%I:%M %p").lstrip("0") + "."
        if topic == "date":
            return "Today is " + datetime.datetime.now().strftime("%A, %B %d") + "."
        if topic == "reset":
            self.forget()
            return "Okay, fresh start - I've forgotten our last few messages."
        if topic == "thanks":
            return "Anytime!"
        if topic == "help":
            return "Opening the Help guide - it lists everything I can do, with examples."
        if topic == "updates":
            from .version import __version__
            return f"You have Nova {__version__}. I opened Settings → Updates - installing an update needs your click."
        return "Hi!"
