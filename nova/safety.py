"""Safety layer: every action must pass through here before it runs.

Design rules (keep these as the project grows):
  1. Allowlist, not blocklist - Nova can only do things it was explicitly given.
  2. No shell - commands are never passed through cmd/PowerShell, so text can't
     be turned into a command ("open notepad & del C:\\*" is impossible).
  3. Never touch files - this prototype cannot delete, move, edit or download.
  4. Dangerous system tools are banned even if someone adds them to config.json.
  5. Everything is logged, rate-limited, and can be paused with the kill switch.
"""
from __future__ import annotations
import os
import re
import time
import datetime
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlparse

from .parser import Intent

ALLOWED_KINDS = {"open_site", "open_app", "search", "youtube_search", "open_url", "chat"}

# Tools that can damage or reconfigure a PC. Nova will never launch these.
BANNED_EXECUTABLES = {
    "cmd", "powershell", "pwsh", "wscript", "cscript", "mshta", "rundll32", "regsvr32",
    "reg", "regedit", "bcdedit", "diskpart", "format", "del", "erase", "rmdir", "rd",
    "shutdown", "taskkill", "schtasks", "sc", "net", "netsh", "wmic", "cipher", "vssadmin",
    "takeown", "icacls", "attrib", "certutil", "bitsadmin", "msiexec", "bash", "wsl",
}
BANNED_PROTOCOLS = {"file", "javascript", "data", "vbscript", "ms-msdt", "search-ms", "ms-officecmd"}
SHELL_CHARS = re.compile(r"[&|;<>^`$%\"\n\r]")
MAX_QUERY_LEN = 200


@dataclass
class Decision:
    allowed: bool
    reason: str = ""
    needs_confirm: bool = False


class SafetyGuard:
    def __init__(self, cfg: dict, log_dir: str):
        self.cfg = cfg
        self.paused = False
        self._recent: deque[float] = deque()
        os.makedirs(log_dir, exist_ok=True)
        self.log_file = os.path.join(log_dir, "actions.log")

    # ---------- public ----------
    def check(self, intent: Intent) -> Decision:
        if intent.kind == "chat":
            return Decision(True)
        if self.paused:
            return Decision(False, "I'm paused by the safety switch. Press Resume to continue.")
        if intent.kind not in ALLOWED_KINDS:
            return Decision(False, "I don't know how to do that safely yet.")
        if not self._rate_ok():
            return Decision(False, "That's a lot of actions very fast, so I'm slowing down for a moment.")
        if intent.account and intent.account not in self.cfg["accounts"]:
            return Decision(False, f"I don't have an account called '{intent.account}'.")

        if intent.kind == "open_app":
            return self._check_app(intent.target)
        if intent.kind == "open_site":
            site = self.cfg["sites"].get(intent.target)
            if not site:
                return Decision(False, "That site isn't in my list.")
            return self.check_url(site["url"])
        if intent.kind == "open_url":
            d = self.check_url(intent.target)
            if d.allowed:  # unknown sites always need a yes from you
                return Decision(True, "This site isn't in my saved list.", needs_confirm=True)
            return d
        if intent.kind in ("search", "youtube_search"):
            return self._check_query(intent.target)
        return Decision(False, "Blocked.")

    def check_url(self, url: str) -> Decision:
        try:
            p = urlparse(url)
        except ValueError:
            return Decision(False, "That link looks broken.")
        if p.scheme != "https":
            return Decision(False, "I only open secure https links.")
        host = (p.hostname or "").lower()
        if not host or "@" in p.netloc or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host):
            return Decision(False, "That link looks suspicious, so I won't open it.")
        for bad in self.cfg["safety"].get("blocked_domains", []):
            bad = bad.lower()
            if host == bad or host.endswith("." + bad):
                return Decision(False, f"{host} is on your blocked list.")
        return Decision(True)

    def record(self, text: str, intent: Intent, result: str) -> None:
        if result == "ok":  # only real actions count toward the rate limit
            self._recent.append(time.time())
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        line = f"{stamp} | {result:<8} | {intent.kind}:{intent.target} acct={intent.account} | said: {text!r}\n"
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass

    # ---------- internals ----------
    def _rate_ok(self) -> bool:
        now, limit = time.time(), self.cfg["safety"].get("max_actions_per_minute", 12)
        while self._recent and now - self._recent[0] > 60:
            self._recent.popleft()
        return len(self._recent) < limit

    def _check_app(self, name: str) -> Decision:
        app = self.cfg["apps"].get(name)
        if not app:
            return Decision(False, "That app isn't on my allowed list. You can add it in config.json.")
        ok, why = self.launch_target_is_safe(app.get("launch", ""))
        if not ok:
            return Decision(False, why)
        return Decision(True, needs_confirm=self.cfg["safety"].get("confirm_before_opening_apps", False))

    @staticmethod
    def launch_target_is_safe(launch: str) -> tuple[bool, str]:
        if not launch or SHELL_CHARS.search(launch):
            return False, "That app's launch setting has unsafe characters."
        proto = re.fullmatch(r"([a-z][a-z0-9+.-]*):(//)?", launch.lower())
        if proto:
            if proto.group(1) in BANNED_PROTOCOLS:
                return False, "That link type is blocked for safety."
            return True, ""
        exe = os.path.basename(launch.replace("\\", "/")).lower()
        stem, ext = os.path.splitext(exe)
        if ext != ".exe":
            return False, "I can only launch .exe programs (no scripts or shortcuts)."
        if stem in BANNED_EXECUTABLES:
            return False, f"{exe} is a system tool I'm never allowed to run."
        return True, ""

    @staticmethod
    def _check_query(q: str) -> Decision:
        if not q.strip():
            return Decision(False, "What should I search for?")
        if len(q) > MAX_QUERY_LEN:
            return Decision(False, "That search is too long.")
        if any(ord(c) < 32 for c in q):
            return Decision(False, "That search has odd hidden characters.")
        return Decision(True)
