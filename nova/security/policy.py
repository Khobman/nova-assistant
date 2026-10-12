"""Risk tiers and the capability registry.

Every thing Nova can do is a *capability* with a risk tier. When you add a new
feature later, you register it here - if a capability isn't registered, the
guard refuses it (fail closed). This is what lets us add lots of features
without each one needing its own ad-hoc safety code.

Tier rules (enforced in guard.py):
  SAFE       runs immediately (chit-chat, time, help)
  LOW        runs immediately, but logged and rate limited
  MEDIUM     needs your "yes" first; if the request came by voice, the yes
             must be a click or typed (so a video or another person talking
             can't approve it)
  HIGH       needs a click on Yes - voice and typed "yes" don't count.
             (Nothing uses HIGH yet; reserved for future file/system features.)
  FORBIDDEN  never runs, whatever the config says
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import IntEnum


class Tier(IntEnum):
    SAFE = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    FORBIDDEN = 9


@dataclass(frozen=True)
class Capability:
    name: str
    tier: Tier
    description: str


_REGISTRY: dict[str, Capability] = {}


def register(name: str, tier: Tier, description: str) -> Capability:
    if name in _REGISTRY:
        raise ValueError(f"capability {name!r} already registered")
    cap = Capability(name, tier, description)
    _REGISTRY[name] = cap
    return cap


def get(name: str) -> Capability | None:
    return _REGISTRY.get(name)


def all_capabilities() -> list[Capability]:
    return list(_REGISTRY.values())


# ---- built-in capabilities (v0.2) ----
register("chat", Tier.SAFE, "Small talk, time, date, help")
register("search", Tier.LOW, "Google search in the browser")
register("youtube_search", Tier.LOW, "YouTube search in the browser")
register("open_site", Tier.LOW, "Open a website from your approved list")
register("open_app", Tier.LOW, "Open an app from your approved list")
register("open_url", Tier.MEDIUM, "Open a website that isn't in your list")

# Reserved names so nobody accidentally wires them in as LOW later.
for _name, _desc in [
    ("delete_file", "Delete files"),
    ("run_command", "Run shell / terminal commands"),
    ("change_system_settings", "Change Windows/security settings"),
    ("install_software", "Install or download programs"),
    ("send_message", "Send email/messages as you"),
    ("make_payment", "Buy things or move money"),
    ("enter_password", "Type passwords into websites"),
]:
    register(_name, Tier.FORBIDDEN, _desc)
