"""Tool framework.

A Tool does two things, kept strictly apart:
  prepare(args, ctx) -> ActionPlan   checks the input and works out EXACTLY
                                     what would happen (which files, which
                                     URL), without changing anything
  plan.run()         -> ToolResult   does it, only after the security guard
                                     (and you, if needed) approved the plan

This split is what lets Nova show you "Move these 3 files to X - OK?" with
the real details, and lets the guard raise the risk tier (e.g. a move that
would overwrite becomes HIGH).
"""
from __future__ import annotations
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from ..security import policy
from ..security.policy import Tier


class ToolError(Exception):
    """Input refused or action failed. `security=True` counts toward auto-pause."""

    def __init__(self, message: str, security: bool = False):
        super().__init__(message)
        self.security = security


@dataclass
class Source:
    title: str
    url: str
    number: int = 0


@dataclass
class ToolResult:
    text: str                                   # shown to you / given back to the AI
    ok: bool = True
    sources: list[Source] = field(default_factory=list)
    untrusted: bool = False                     # contains web content (prompt-injection risk)
    speak: str | None = None                    # short spoken version


@dataclass
class ActionPlan:
    summary: str                                # "Move 3 files to Documents\\School"
    run: Callable[[], ToolResult]
    tier: Tier | None = None                    # raise above the capability's base tier
    warnings: list[str] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    signature: str = ""                         # for repeat detection
    changes_files: bool = False
    changes_world: bool = False                 # types/submits something outside the PC (web forms, app text)
    read_only: bool = False                     # only looks (page/app snapshots) - not rate limited


@dataclass
class Context:
    cfg: dict
    scope: Any                                  # FileScope
    trust: Any                                  # TrustStore
    journal: Any                                # UndoJournal
    fetcher: Any                                # SafeFetcher
    platform: str
    cancel: threading.Event = field(default_factory=threading.Event)
    sources: list[Source] = field(default_factory=list)
    channel: Any = None
    catalog: Any = None                         # Start menu apps (AppCatalog)
    browser: Any = None                         # Nova's browser (BrowserSession)
    desktop: Any = None                         # app control (DesktopSession)
    task: Any = None
    reminders: Any = None                       # ReminderStore
    memory: Any = None                          # MemoryStore
    save_pref: Any = None                       # save a harmless preference (e.g. weather city)

    def add_source(self, title: str, url: str) -> Source:
        for s in self.sources:
            if s.url == url:
                return s
        s = Source(title.strip()[:120] or url, url, len(self.sources) + 1)
        self.sources.append(s)
        return s


class Tool:
    name: str = ""
    tier: Tier = Tier.LOW
    category: str = "Other"
    title: str = ""                 # friendly name for the Help guide
    description: str = ""           # what the AI is told (and Help shows)
    examples: list[str] = []        # example things to say
    parameters: dict = {"type": "object", "properties": {}, "required": []}
    in_help: bool = True            # listed in the Help guide
    quick: bool = False             # has a simple command that works without the AI brain
    for_agent: bool = True          # offered to the AI (False = only you can trigger it)
    observes: bool = False          # only looks/reads - doesn't count toward a task's step limit

    def prepare(self, args: dict, ctx: Context) -> ActionPlan:
        raise NotImplementedError

    def schema(self) -> dict:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}

    # helpers for argument checking (the AI can send anything)
    @staticmethod
    def arg_str(args: dict, key: str, required: bool = True, max_len: int = 500) -> str | None:
        v = args.get(key)
        if v is None or (isinstance(v, str) and not v.strip()):
            if required:
                raise ToolError(f"Missing '{key}'.")
            return None
        if not isinstance(v, (str, int, float)):
            raise ToolError(f"'{key}' must be text.")
        v = str(v).strip()
        if len(v) > max_len:
            raise ToolError(f"'{key}' is too long.")
        return v

    @staticmethod
    def arg_list(args: dict, key: str, max_items: int = 200) -> list[str]:
        v = args.get(key)
        if isinstance(v, str):
            v = [v]
        if not isinstance(v, list) or not v:
            raise ToolError(f"'{key}' must be a list of paths.")
        if len(v) > max_items:
            raise ToolError(f"That's more than {max_items} items at once - please do it in smaller batches.")
        out = []
        for x in v:
            if not isinstance(x, str) or not x.strip():
                raise ToolError(f"Every item in '{key}' must be a path.")
            out.append(x)
        return out


class ToolBox:
    def __init__(self, tools: list[Tool]):
        self.tools: dict[str, Tool] = {}
        for t in tools:
            if t.name in self.tools:
                raise ValueError(f"duplicate tool {t.name}")
            cap = policy.get(t.name)
            if cap and cap.tier == Tier.FORBIDDEN:
                raise ValueError(f"tool {t.name} uses a forbidden capability name")
            policy.register(t.name, t.tier, t.title or t.name)
            self.tools[t.name] = t

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)

    def schemas(self) -> list[dict]:
        return [t.schema() for t in self.tools.values() if t.for_agent]
