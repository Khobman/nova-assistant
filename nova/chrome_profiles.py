"""Reads the list of Chrome profiles on this PC (read-only).

Chrome keeps a file called "Local State" in its User Data folder listing every
profile: its folder name ("Default", "Profile 2"...), the name you gave it, and
the Google account signed in. Nova only READS it, to:
  * let you pick your School / Personal account from a list (Help -> Setup), and
  * refuse to open a profile that doesn't exist (Chrome would otherwise quietly
    create a brand-new empty profile, which looks like "the wrong account").
"""
from __future__ import annotations
import json
import os
from dataclasses import dataclass

from .security import validators

MAX_LOCAL_STATE = 5 * 1024 * 1024


@dataclass
class ChromeProfile:
    folder: str        # "Default", "Profile 2" - what Nova passes to Chrome
    name: str          # the name shown in Chrome's profile menu
    email: str         # signed-in Google account, if any

    @property
    def label(self) -> str:
        bits = [self.name or self.folder]
        if self.email:
            bits.append(self.email)
        return f"{' — '.join(bits)}  ({self.folder})"


def user_data_dir() -> str | None:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    return os.path.join(local, "Google", "Chrome", "User Data")


def list_profiles(data_dir: str | None = None) -> list[ChromeProfile] | None:
    """All Chrome profiles, or None if Chrome's profile list can't be read."""
    data_dir = data_dir or user_data_dir()
    if not data_dir:
        return None
    path = os.path.join(data_dir, "Local State")
    try:
        if os.path.getsize(path) > MAX_LOCAL_STATE:
            return None
        with open(path, encoding="utf-8") as f:
            info = json.load(f).get("profile", {}).get("info_cache", {})
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(info, dict):
        return None
    out = []
    for folder, meta in info.items():
        if not isinstance(folder, str) or not validators.validate_profile_name(folder):
            continue
        meta = meta if isinstance(meta, dict) else {}
        name = str(meta.get("name") or meta.get("gaia_name") or "")[:60]
        email = str(meta.get("user_name") or "")[:80]
        out.append(ChromeProfile(folder, name, email))
    out.sort(key=lambda p: (p.folder != "Default", p.folder))
    return out


def profile_exists(folder: str, data_dir: str | None = None) -> bool | None:
    """True/False if we can tell, None if Chrome's profile list can't be read."""
    profiles = list_profiles(data_dir)
    if profiles is None:
        return None
    return any(p.folder.lower() == folder.lower() for p in profiles)
