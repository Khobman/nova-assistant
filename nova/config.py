"""Loads, validates and saves settings.

Your data lives in %APPDATA%\\Nova (config.json, trust.json, logs), not next to
the .exe, so it survives rebuilding and works if Nova is installed to
Program Files.

Every value is type-checked and range-limited here. Bad entries are dropped
with a warning instead of crashing Nova, and safety numbers have hard limits
the file can't exceed.
"""
from __future__ import annotations
import copy
import json
import os
import re
import sys

APP_NAME = "Nova"
MAX_CONFIG_BYTES = 256_000
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9 ._'-]{0,39}$")

DEFAULT_CONFIG = {
    "assistant_name": "Nova",
    "voice": {
        "speak_replies": True,
        "rate": 185,
        "voice_index": 1,
        "listen_timeout": 6,
        "hands_free": False,            # listen for "Nova, ..." all the time (offline)
        "speech_model": "auto",         # auto = fast + double-check, small.en = accurate, base.en = fast
        "engine": "natural",            # natural = Nova's own neural voice (if downloaded), windows = built-in voice
        "voice": "george",              # natural voice: george, lewis, fable, emma, heart, nova, michael, onyx
        "speed": 100,                   # natural voice speed in percent
        "follow_up": True,              # after answering a spoken request, keep listening a few seconds (no "Nova")
        "barge_in": True,               # "Nova, stop" / "Nova, ..." works while Nova is talking
        "hotkey": "ctrl+alt+space",     # press anywhere in Windows to talk to Nova
        "microphone": "auto",           # auto = your real mic (skips virtual ones like SteelSeries Sonar), or a name
    },
    # The free local AI brain (Ollama). Nothing is sent to any paid service.
    "ai": {
        "enabled": True,
        "ollama_url": "http://127.0.0.1:11434",   # must stay on this PC
        "model": "qwen2.5:7b",
        "vision_model": "qwen3-vl:4b-instruct",            # for "what's on my screen" (also local, in Ollama)
    },
    "ui": {
        "close_to_tray": True,          # the X button hides Nova in the tray, so timers and reminders keep working
        "start_with_windows": False,    # start Nova (in the tray) when you sign in to Windows
        "check_updates": True,          # look for a new version once a day (installing always needs your click)
    },
    "weather": {
        "city": "",                     # asked the first time you ask about the weather
        "units": "celsius",             # celsius | fahrenheit
    },
    # Folders Nova may manage files in, besides Downloads/Documents/Desktop/Pictures/Music/Videos.
    "files": {
        "extra_folders": [],
    },
    "browser": {
        "chrome_path": "C:/Program Files/Google/Chrome/Application/chrome.exe",
        "default_account": "personal",  # used for searches and links when you don't name an account
        "media_in_nova_browser": True,  # open YouTube/Netflix/... in Nova's browser, so it can pick and play videos
    },
    # Find profile names: open Chrome with that account -> chrome://version -> "Profile Path".
    "accounts": {
        "personal": {"chrome_profile": "Default", "aliases": ["personal", "my", "home", "main"]},
        "school": {"chrome_profile": "Profile 1", "aliases": ["school", "student", "class", "edu"]},
    },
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
    # "launch": a full .exe path, a Windows built-in (calc.exe), or an app link like "spotify:".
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
        "confirm_unknown_sites": True,        # cannot be turned off (kept for clarity)
        "max_actions_per_minute": 12,          # hard limit: 30
        "blocked_domains": [],
        "log_command_text": True,              # False = log hides what you typed/said
        "max_steps_per_task": 15,              # hard limit: 25
    },
}

# (min, max) for numeric settings. Values outside are clamped.
LIMITS = {
    ("voice", "rate"): (80, 300),
    ("voice", "voice_index"): (0, 20),
    ("voice", "listen_timeout"): (2, 15),
    ("voice", "speed"): (70, 140),
    ("safety", "max_actions_per_minute"): (1, 30),
    ("safety", "max_steps_per_task"): (3, 25),
}

# Text settings: allowed values or a pattern they must match.
TEXT_RULES = {
    ("voice", "speech_model"): {"auto", "small.en", "base.en"},
    ("voice", "engine"): {"natural", "windows"},
    ("voice", "voice"): {"george", "lewis", "fable", "emma", "heart", "nova", "michael", "onyx"},
    ("voice", "microphone"): re.compile(r"^[\w .()\-+&,'/:#\[\]]{1,80}$"),
    ("voice", "hotkey"): {"ctrl+alt+space", "ctrl+shift+space", "alt+n", "ctrl+alt+n", "win+alt+n", "off"},
    ("ai", "ollama_url"): re.compile(r"^http://(127\.0\.0\.1|localhost|\[::1\]):\d{2,5}$"),
    ("ai", "model"): re.compile(r"^[a-z0-9][a-z0-9._:/-]{0,63}$"),
    ("ai", "vision_model"): re.compile(r"^[a-z0-9][a-z0-9._:/-]{0,63}$"),
    ("weather", "city"): re.compile(r"^[\w .,'-]{0,60}$"),
    ("weather", "units"): {"celsius", "fahrenheit"},
}


def base_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir() -> str:
    override = os.environ.get("NOVA_DATA_DIR")
    if override:
        root = override
    elif sys.platform == "win32":
        root = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
    else:
        root = os.path.join(os.path.expanduser("~"), ".nova")
    os.makedirs(root, exist_ok=True)
    return root


def config_path() -> str:
    return os.path.join(data_dir(), "config.json")


# ------------------------------------------------------------------ validation
def _aliases(v, warn, where) -> list[str]:
    if not isinstance(v, list):
        return []
    out = []
    for a in v:
        if isinstance(a, str) and NAME_RE.fullmatch(a.strip().lower()):
            out.append(a.strip().lower())
        else:
            warn.append(f"Ignored a bad alias in {where}.")
    return out


def sanitize(raw: dict) -> tuple[dict, list[str]]:
    """Return (clean_config, warnings). Never raises."""
    warn: list[str] = []
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        return cfg, ["config.json isn't a settings object; using defaults."]

    name = raw.get("assistant_name")
    if isinstance(name, str) and 0 < len(name.strip()) <= 24 and name.strip().isprintable():
        cfg["assistant_name"] = name.strip()

    for section in ("voice", "safety", "ai", "files", "weather", "ui"):
        src = raw.get(section, {})
        if not isinstance(src, dict):
            warn.append(f"'{section}' settings were invalid; using defaults.")
            continue
        for key, default in DEFAULT_CONFIG[section].items():
            if key not in src:
                continue
            val = src[key]
            if isinstance(default, bool):
                if isinstance(val, bool):
                    cfg[section][key] = val
                else:
                    warn.append(f"{section}.{key} must be true/false.")
            elif isinstance(default, int):
                if isinstance(val, int) and not isinstance(val, bool):
                    lo, hi = LIMITS.get((section, key), (val, val))
                    if not lo <= val <= hi:
                        warn.append(f"{section}.{key}={val} is outside {lo}-{hi}; limited to the nearest allowed value.")
                    cfg[section][key] = max(lo, min(hi, val))
                else:
                    warn.append(f"{section}.{key} must be a whole number.")
            elif isinstance(default, list):
                if isinstance(val, list) and all(isinstance(x, str) for x in val):
                    items = [x.strip() for x in val if x.strip()][:500]
                    cfg[section][key] = [x.lower() for x in items] if key == "blocked_domains" else items
                else:
                    warn.append(f"{section}.{key} must be a list of text.")
            elif isinstance(default, str):
                rule = TEXT_RULES.get((section, key))
                ok = isinstance(val, str) and (
                    rule is None or (val in rule if isinstance(rule, set) else bool(rule.fullmatch(val))))
                if ok:
                    cfg[section][key] = val
                else:
                    warn.append(f"{section}.{key} has an invalid value; using {default!r}.")
    cfg["safety"]["confirm_unknown_sites"] = True  # not optional

    b = raw.get("browser", {})
    if isinstance(b, dict) and isinstance(b.get("chrome_path"), str):
        cfg["browser"]["chrome_path"] = b["chrome_path"].strip()
    if isinstance(b, dict) and isinstance(b.get("media_in_nova_browser"), bool):
        cfg["browser"]["media_in_nova_browser"] = b["media_in_nova_browser"]
    if isinstance(b, dict) and "default_account" in b:
        da = b["default_account"]
        cfg["browser"]["default_account"] = da.strip().lower() if isinstance(da, str) and da.strip() else None

    for section, required in (("accounts", "chrome_profile"), ("sites", "url"), ("apps", "launch")):
        src = raw.get(section)
        if src is None:
            continue
        if not isinstance(src, dict):
            warn.append(f"'{section}' was invalid; using defaults.")
            continue
        cfg[section] = {}
        for key, entry in list(src.items())[:200]:
            k = key.strip().lower() if isinstance(key, str) else ""
            if not NAME_RE.fullmatch(k) or not isinstance(entry, dict) or not isinstance(entry.get(required), str):
                warn.append(f"Skipped an invalid entry in {section}: {str(key)[:40]!r}.")
                continue
            clean = {required: entry[required].strip(), "aliases": _aliases(entry.get("aliases"), warn, f"{section}.{k}")}
            if section == "sites":
                da = entry.get("default_account")
                clean["default_account"] = da if isinstance(da, str) else None
            cfg[section][k] = clean

    if cfg["browser"].get("default_account") and cfg["browser"]["default_account"] not in cfg["accounts"]:
        warn.append(f"browser.default_account '{cfg['browser']['default_account']}' isn't one of your accounts.")
        cfg["browser"]["default_account"] = None
    for site, entry in cfg["sites"].items():
        if entry.get("default_account") and entry["default_account"] not in cfg["accounts"]:
            warn.append(f"Site '{site}' uses an unknown account '{entry['default_account']}'.")
            entry["default_account"] = None
    return cfg, warn


def load_config(path: str | None = None) -> tuple[dict, list[str]]:
    path = path or config_path()
    if not os.path.exists(path):
        save_config(DEFAULT_CONFIG, path)
        return copy.deepcopy(DEFAULT_CONFIG), []
    try:
        if os.path.getsize(path) > MAX_CONFIG_BYTES:
            return copy.deepcopy(DEFAULT_CONFIG), ["config.json is unusually large, so I ignored it."]
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError, UnicodeDecodeError):
        return copy.deepcopy(DEFAULT_CONFIG), ["config.json couldn't be read (typo?), so I'm using defaults."]
    return sanitize(raw)


def save_config(cfg: dict, path: str | None = None) -> None:
    path = path or config_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, path)
