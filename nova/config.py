"""Loads and saves the user's settings (config.json next to the .exe)."""
import json
import os
import sys
import copy

APP_NAME = "Nova"

DEFAULT_CONFIG = {
    "assistant_name": "Nova",
    "voice": {
        "speak_replies": True,
        "rate": 185,          # words per minute
        "voice_index": 1,     # 0 = usually male, 1 = usually female on Windows
        "listen_timeout": 6,
    },
    # Browser used for websites. Chrome profiles let you keep accounts separate.
    "browser": {
        "chrome_path": "C:/Program Files/Google/Chrome/Application/chrome.exe",
    },
    # Each account maps to a Chrome profile folder name.
    # Find yours: open Chrome with that account -> go to chrome://version -> "Profile Path".
    # The last folder in that path ("Default", "Profile 1", ...) goes here.
    "accounts": {
        "personal": {"chrome_profile": "Default", "aliases": ["personal", "my", "home", "main"]},
        "school": {"chrome_profile": "Profile 1", "aliases": ["school", "student", "class", "edu"]},
    },
    # Websites Nova knows by name. Only https links are allowed.
    "sites": {
        "youtube": {"url": "https://www.youtube.com", "default_account": "personal"},
        "google classroom": {"url": "https://classroom.google.com", "default_account": "school",
                              "aliases": ["classroom"]},
        "gmail": {"url": "https://mail.google.com", "default_account": "personal"},
        "google docs": {"url": "https://docs.google.com", "default_account": "school", "aliases": ["docs"]},
        "google drive": {"url": "https://drive.google.com", "default_account": "personal", "aliases": ["drive"]},
        "google": {"url": "https://www.google.com", "default_account": "personal"},
        "spotify web": {"url": "https://open.spotify.com", "default_account": "personal"},
    },
    # Desktop apps Nova is ALLOWED to open. Nothing outside this list can be launched.
    # "launch" can be an exe path, or a protocol like "spotify:" which Windows resolves itself.
    "apps": {
        "spotify": {"launch": "spotify:", "aliases": []},
        "calculator": {"launch": "calc.exe", "aliases": ["calc"]},
        "notepad": {"launch": "notepad.exe", "aliases": []},
        "file explorer": {"launch": "explorer.exe", "aliases": ["explorer", "files"]},
        "settings": {"launch": "ms-settings:", "aliases": []},
        "discord": {"launch": "discord:", "aliases": []},
        "steam": {"launch": "steam:", "aliases": []},
    },
    "safety": {
        "confirm_before_opening_apps": False,
        "max_actions_per_minute": 12,
        "blocked_domains": [],
    },
}


def base_dir() -> str:
    """Folder that holds config.json and logs: next to the .exe when frozen."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def config_path() -> str:
    return os.path.join(base_dir(), "config.json")


def _merge(defaults: dict, user: dict) -> dict:
    out = copy.deepcopy(defaults)
    for k, v in user.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | None = None) -> dict:
    path = path or config_path()
    if not os.path.exists(path):
        save_config(DEFAULT_CONFIG, path)
        return copy.deepcopy(DEFAULT_CONFIG)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return _merge(DEFAULT_CONFIG, json.load(f))
    except (json.JSONDecodeError, OSError):
        # Broken config -> fall back to safe defaults rather than crashing.
        return copy.deepcopy(DEFAULT_CONFIG)


def save_config(cfg: dict, path: str | None = None) -> None:
    path = path or config_path()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
