"""The single gate every action passes through.

  preflight(tool)                 before planning: admin mode, kill switch,
                                  capability registered / forbidden
  review(tool, plan, source, tainted)
                                  after planning: final tier, rate limits,
                                  and how you must confirm

Confirmation rules:
  LOW     no question
  MEDIUM  any yes - but typed/click only if the request came by voice OR the
          task has read web content (so a video, another person, or text on a
          web page can't approve it)
  HIGH    click only
Extra rule: once a task has read web content, every file change - and anything
typed or submitted into a website or app - is at least MEDIUM (a web page could
be trying to trick the AI). Read-only steps (looking at a page) aren't rate
limited, since they can't change anything.
"""
from __future__ import annotations
import sys
from dataclasses import dataclass, field

from . import policy
from .monitor import ActivityMonitor
from .policy import Tier

CONFIRM_ANY = "any"
CONFIRM_NO_VOICE = "no_voice"
CONFIRM_BUTTON = "button"


@dataclass
class Decision:
    allowed: bool
    reason: str = ""
    tier: Tier = Tier.LOW
    needs_confirm: bool = False
    confirm_mode: str = CONFIRM_ANY
    warnings: list[str] = field(default_factory=list)
    security_block: bool = False


class SecurityGuard:
    def __init__(self, cfg: dict, elevated: bool = False, platform: str = sys.platform, clock=None):
        self.cfg = cfg
        self.elevated = elevated
        self.platform = platform
        self.paused = False
        self.monitor = ActivityMonitor(cfg["safety"]["max_actions_per_minute"], **({"clock": clock} if clock else {}))

    def preflight(self, name: str) -> Decision:
        cap = policy.get(name)
        if cap is None:
            return Decision(False, "I don't have a safe way to do that.", security_block=True)
        if cap.tier == Tier.FORBIDDEN:
            return Decision(False, f"'{cap.description}' is permanently off-limits for me.", Tier.FORBIDDEN,
                            security_block=True)
        if cap.tier == Tier.SAFE:
            return Decision(True, tier=Tier.SAFE)
        if self.elevated:
            return Decision(False, "I'm running as Administrator, which would give everything I do full control "
                                   "of your PC. Please close me and open me normally.")
        if self.paused:
            return Decision(False, "Safety pause is on. Press Resume when you're ready.")
        return Decision(True, tier=cap.tier)

    def review(self, name: str, plan, source: str = "text", tainted: bool = False) -> Decision:
        d = self.preflight(name)
        if not d.allowed or d.tier == Tier.SAFE:
            return d
        tier = max(d.tier, plan.tier or Tier.SAFE)
        if tainted and (plan.changes_files or getattr(plan, "changes_world", False)):
            tier = max(tier, Tier.MEDIUM)
        if not getattr(plan, "read_only", False):
            limit = self.monitor.check(plan.signature or name)
            if limit:
                return Decision(False, limit, tier)
        d = Decision(True, tier=tier, warnings=list(plan.warnings))
        if tier >= Tier.MEDIUM:
            d.needs_confirm = True
            if tier >= Tier.HIGH:
                d.confirm_mode = CONFIRM_BUTTON
            elif source == "voice" or tainted:
                d.confirm_mode = CONFIRM_NO_VOICE
        return d

    def record(self, plan, name: str) -> None:
        cap = policy.get(name)
        if cap and cap.tier != Tier.SAFE and not getattr(plan, "read_only", False):
            self.monitor.record_action(plan.signature or name)
