"""Config tamper protection ("trust store").

config.json is a plain text file, so anything on your PC could edit it - e.g.
add an "app" pointing at a malicious program, or switch off a safety setting.
Nova therefore keeps its own record of what YOU approved (trust.json). On
start-up it compares the two:

  * entries that match what you approved  -> usable
  * new or changed entries                -> quarantined (not usable) until
                                             you approve them inside Nova
  * changed safety settings               -> old approved values stay in force

It also stores a fingerprint (SHA-256) of each approved app's .exe. If the
program file changes (an update, or something swapping it), Nova asks you
before launching it again.

Limitations (see SECURITY.md): this stops accidental edits, simple scripts
and anyone editing the file by hand. Malware already running as you could
edit trust.json too - that's what antivirus is for.
"""
from __future__ import annotations
import copy
import json
import os
from dataclasses import dataclass

TRUST_VERSION = 1


@dataclass(frozen=True)
class Change:
    section: str      # apps | sites | accounts | browser | safety
    name: str
    old: object
    new: object

    def describe(self) -> str:
        if self.section in ("safety", "ai", "files"):
            label = {"safety": "Safety setting", "ai": "AI setting", "files": "File access"}[self.section]
            return f"{label} '{self.name}': {self.old!r} -> {self.new!r}"
        if self.old is None:
            return f"New {self.section[:-1] if self.section != 'browser' else 'browser'} '{self.name}': {self.new}"
        if self.new is None:
            return f"Removed {self.section[:-1]} '{self.name}'"
        return f"Changed {self.section[:-1] if self.section != 'browser' else 'browser'} '{self.name}': {self.old} -> {self.new}"


def _snapshot(cfg: dict) -> dict:
    return {
        "apps": {k: v.get("launch") for k, v in cfg.get("apps", {}).items()},
        "sites": {k: v.get("url") for k, v in cfg.get("sites", {}).items()},
        "accounts": {k: v.get("chrome_profile") for k, v in cfg.get("accounts", {}).items()},
        "browser": {"chrome_path": cfg.get("browser", {}).get("chrome_path")},
        # Where the AI runs and which folders it may touch are security-relevant too.
        "ai": {k: cfg.get("ai", {}).get(k) for k in ("enabled", "ollama_url", "model")},
        "files": {"extra_folders": list(cfg.get("files", {}).get("extra_folders", []))},
        "safety": copy.deepcopy(cfg.get("safety", {})),
    }


class TrustStore:
    def __init__(self, data_dir: str, baseline_cfg: dict):
        self.path = os.path.join(data_dir, "trust.json")
        self.data = self._load()
        if self.data is None:
            # First run: only the defaults that ship inside Nova are trusted.
            self.data = {"version": TRUST_VERSION, "approved": _snapshot(baseline_cfg), "fingerprints": {}}
            self.save()
        else:
            # Upgrading from an older Nova: sections it didn't know about start
            # at the built-in defaults (never at whatever config.json says).
            baseline, approved = _snapshot(baseline_cfg), self.data["approved"]
            missing = [k for k in baseline if not isinstance(approved.get(k), dict)]
            for k in missing:
                approved[k] = baseline[k]
            if missing:
                self.save()

    # ---------- persistence ----------
    def _load(self) -> dict | None:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("version") == TRUST_VERSION and isinstance(d.get("approved"), dict):
                d.setdefault("fingerprints", {})
                return d
        except (OSError, ValueError):
            pass
        return None

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)  # atomic: never leaves a half-written file

    # ---------- comparing ----------
    def pending_changes(self, cfg: dict) -> list[Change]:
        cur, ok = _snapshot(cfg), self.data["approved"]
        changes: list[Change] = []
        for section in ("apps", "sites", "accounts", "browser", "ai", "files"):
            a, c = ok.get(section, {}), cur[section]
            for name in sorted(set(a) | set(c)):
                if name in c and a.get(name) != c[name]:
                    changes.append(Change(section, name, a.get(name), c[name]))
        a, c = ok.get("safety", {}), cur["safety"]
        for key in sorted(set(a) | set(c)):
            if a.get(key) != c.get(key):
                changes.append(Change("safety", key, a.get(key), c.get(key)))
        return changes

    def effective_config(self, cfg: dict) -> tuple[dict, list[Change]]:
        """Config with every unapproved change undone. Removals are allowed (safe)."""
        eff = copy.deepcopy(cfg)
        changes = self.pending_changes(cfg)
        ok = self.data["approved"]
        for ch in changes:
            if ch.section in ("apps", "sites", "accounts"):
                field = {"apps": "launch", "sites": "url", "accounts": "chrome_profile"}[ch.section]
                if ch.old is None:
                    eff[ch.section].pop(ch.name, None)
                else:
                    eff[ch.section][ch.name][field] = ch.old
            elif ch.section in ("browser", "ai", "files"):
                approved = ok.get(ch.section, {})
                if ch.name in approved:
                    eff.setdefault(ch.section, {})[ch.name] = copy.deepcopy(approved[ch.name])
        eff["safety"] = copy.deepcopy(ok.get("safety", eff.get("safety", {})))
        return eff, changes

    # ---------- approving ----------
    def approve(self, cfg: dict) -> None:
        """Trust the config exactly as it is now."""
        self.data["approved"] = _snapshot(cfg)
        live = set(self.data["approved"]["apps"])
        self.data["fingerprints"] = {k: v for k, v in self.data["fingerprints"].items() if k in live}
        self.save()

    def reverted(self, cfg: dict) -> dict:
        """Config with all unapproved changes rolled back (for 'Reject')."""
        eff, _ = self.effective_config(cfg)
        return eff

    # ---------- fingerprints ----------
    def fingerprint(self, app: str) -> dict | None:
        return self.data["fingerprints"].get(app)

    def pin(self, app: str, path: str, sha256: str) -> None:
        self.data["fingerprints"][app] = {"path": path, "sha256": sha256}
        self.save()
