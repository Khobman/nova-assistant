"""Risk tiers and the capability registry.

Every tool registers a capability here with a risk tier. If a capability
isn't registered, the guard refuses it (fail closed).

Tier rules (enforced in guard.py):
  SAFE       runs immediately (talking to you, time, help)
  LOW        runs immediately, logged and rate limited (open apps, read web
             pages, find files, move files without overwriting - undoable)
  MEDIUM     needs your yes. If the request came by voice, or the task has
             read web content, the yes must be typed or clicked.
  HIGH       needs a CLICK on Yes (delete, overwrite). Voice/typed don't count.
  FORBIDDEN  never runs, whatever anyone says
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
    existing = _REGISTRY.get(name)
    if existing:
        if existing.tier != tier:
            raise ValueError(f"capability {name!r} already registered with a different tier")
        return existing
    cap = Capability(name, tier, description)
    _REGISTRY[name] = cap
    return cap


def get(name: str) -> Capability | None:
    return _REGISTRY.get(name)


def all_capabilities() -> list[Capability]:
    return list(_REGISTRY.values())


register("chat", Tier.SAFE, "Small talk, time, date, help")

# Permanently off-limits. Registered so nothing can be added later under these names.
FORBIDDEN = [
    ("run_command", "Run terminal/PowerShell commands or scripts"),
    ("run_program_file", "Run .exe/.bat/script files it found or downloaded"),
    ("change_system_settings", "Change Windows, security or antivirus settings"),
    ("install_software", "Install or download programs"),
    ("send_message", "Send emails, chats or posts on its own (Send always needs your click)"),
    ("make_payment", "Buy things or move money on its own (Buy/Pay always needs your click)"),
    ("enter_password", "Type passwords or sign in for you"),
    ("permanent_delete", "Delete files permanently (Nova only uses the Recycle Bin)"),
    ("edit_nova_settings", "Change its own safety settings"),
]
for _name, _desc in FORBIDDEN:
    register(_name, Tier.FORBIDDEN, _desc)
