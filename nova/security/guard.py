"""The single gate every action passes through.

Order of checks (cheapest and strictest first):
  1. Running as Administrator?          -> refuse everything except chat
  2. Kill switch on?                    -> refuse
  3. Capability registered? Forbidden?  -> refuse unknown / forbidden (fail closed)
  4. Account valid?
  5. Per-type validators (URL, app, query) - may block or raise the tier
  6. Rate / repeat limits
  7. Decide how it must be confirmed, based on tier and where the request came from
"""
from __future__ import annotations
import os
import sys
from dataclasses import dataclass, field

from ..parser import Intent
from . import policy, validators
from .monitor import ActivityMonitor
from .policy import Tier

# How a confirmation may be given.
CONFIRM_ANY = "any"          # click, typed yes, or spoken yes
CONFIRM_NO_VOICE = "no_voice"  # click or typed yes only
CONFIRM_BUTTON = "button"    # only a click on the Yes button


@dataclass
class Decision:
    allowed: bool
    reason: str = ""
    tier: Tier = Tier.LOW
    needs_confirm: bool = False
    confirm_mode: str = CONFIRM_ANY
    warnings: list[str] = field(default_factory=list)
    security_block: bool = False          # counts toward anomaly auto-pause
    pin: tuple[str, str, str] | None = None  # (app, path, sha256) to save once it runs


class SecurityGuard:
    def __init__(self, cfg: dict, trust, elevated: bool = False, platform: str = sys.platform):
        self.cfg = cfg
        self.trust = trust
        self.elevated = elevated
        self.platform = platform
        self.paused = False
        self.monitor = ActivityMonitor(cfg["safety"]["max_actions_per_minute"])
        self._hash_cache: dict[str, tuple[float, int, str]] = {}

    # ------------------------------------------------------------ main entry
    def evaluate(self, intent: Intent) -> Decision:
        cap = policy.get(intent.kind)
        if cap is None:
            return Decision(False, "I don't have a safe way to do that.", security_block=True)
        if cap.tier == Tier.FORBIDDEN:
            return Decision(False, f"'{cap.description}' is permanently off-limits for me.", Tier.FORBIDDEN,
                            security_block=True)
        if cap.tier == Tier.SAFE:
            return Decision(True, tier=Tier.SAFE)
        if self.elevated:
            return Decision(False, "I'm running as Administrator, which would give every app I open full "
                                   "control of your PC. Please close me and open me normally.")
        if self.paused:
            return Decision(False, "Safety pause is on. Press Resume when you're ready.")

        if intent.account is not None:
            acct = self.cfg["accounts"].get(intent.account)
            if not acct:
                return Decision(False, f"I don't have an account called '{intent.account}'.")
            if not validators.validate_profile_name(acct["chrome_profile"]):
                return Decision(False, f"The Chrome profile name for '{intent.account}' looks invalid.",
                                security_block=True)

        d = self._validate(intent, cap.tier)
        if not d.allowed:
            return d

        limit = self.monitor.check(self.signature(intent))
        if limit:
            return Decision(False, limit)

        if self.cfg["safety"].get("confirm_before_opening_apps") and intent.kind == "open_app":
            d.tier = max(d.tier, Tier.MEDIUM)
        if d.tier >= Tier.MEDIUM:
            d.needs_confirm = True
            if d.tier >= Tier.HIGH:
                d.confirm_mode = CONFIRM_BUTTON
            elif intent.source == "voice":
                d.confirm_mode = CONFIRM_NO_VOICE
        return d

    @staticmethod
    def signature(intent: Intent) -> str:
        return f"{intent.kind}|{intent.target}|{intent.account}"

    def known_domains(self) -> set[str]:
        out = set()
        for s in self.cfg["sites"].values():
            host = s["url"].split("//", 1)[-1].split("/", 1)[0].lower()
            out.add(host)
        return out

    # ------------------------------------------------------------ per-capability checks
    def _validate(self, intent: Intent, tier: Tier) -> Decision:
        blocked = self.cfg["safety"].get("blocked_domains", [])
        if intent.kind in ("search", "youtube_search"):
            return self._from_verdict(validators.validate_query(intent.target), tier)
        if intent.kind == "open_site":
            site = self.cfg["sites"].get(intent.target)
            if not site:
                return Decision(False, "That site isn't in my list.")
            return self._from_verdict(validators.validate_url(site["url"], self.known_domains(), blocked), tier)
        if intent.kind == "open_url":
            return self._from_verdict(validators.validate_url(intent.target, self.known_domains(), blocked), tier)
        if intent.kind == "open_app":
            return self._validate_app(intent.target, tier)
        return Decision(False, "I don't have a safe way to do that.", security_block=True)

    def _from_verdict(self, v: validators.Verdict, tier: Tier) -> Decision:
        if not v.allowed:
            return Decision(False, v.reason, tier, security_block=True)
        if v.raise_to is not None:
            tier = max(tier, v.raise_to)
        return Decision(True, tier=tier, warnings=list(v.warnings))

    def _validate_app(self, name: str, tier: Tier) -> Decision:
        app = self.cfg["apps"].get(name)
        if not app:
            return Decision(False, "That app isn't on my approved list.")
        launch = app["launch"]
        d = self._from_verdict(validators.validate_launch_target(launch), tier)
        if not d.allowed:
            return d
        is_path = len(launch) > 2 and launch[1] == ":" and launch[2] in "\\/"
        if not is_path or self.platform != "win32":
            return d

        if not os.path.isfile(launch):
            return Decision(False, f"I can't find {name} at its saved location. Was it uninstalled or moved?")
        sha = self._sha(launch)
        if sha is None:
            return Decision(False, f"I couldn't read {name}'s program file to check it.")
        pinned = self.trust.fingerprint(name)
        if pinned is None or pinned.get("path") != launch:
            d.pin = (name, launch, sha)          # first launch: remember this exact file
        elif pinned.get("sha256") != sha:
            d.tier = max(d.tier, Tier.MEDIUM)
            d.warnings.append(f"{name}'s program file has changed since you last used it. "
                              "That's normal after an update, but could also mean it was replaced.")
            d.pin = (name, launch, sha)
        return d

    def _sha(self, path: str) -> str | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        cached = self._hash_cache.get(path)
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            return cached[2]
        sha = validators.file_sha256(path)
        if sha:
            self._hash_cache[path] = (st.st_mtime, st.st_size, sha)
        return sha
