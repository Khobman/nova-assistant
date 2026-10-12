"""Carries out actions that the SafetyGuard has already approved.

Nothing here ever uses shell=True or builds command strings: arguments are
passed as a list, so user text can't sneak in extra commands.
"""
from __future__ import annotations
import os
import shutil
import subprocess
import sys
import webbrowser
from urllib.parse import quote_plus


def _chrome_path(cfg: dict) -> str | None:
    candidates = [
        cfg["browser"].get("chrome_path", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return shutil.which("chrome") or shutil.which("google-chrome")


def open_url(url: str, cfg: dict, account: str | None) -> str:
    """Open a URL, in the Chrome profile for `account` if one is given."""
    profile = cfg["accounts"].get(account, {}).get("chrome_profile") if account else None
    chrome = _chrome_path(cfg)
    if chrome and profile:
        subprocess.Popen([chrome, f"--profile-directory={profile}", url])
        return f"Opened in your {account} profile."
    if chrome:
        subprocess.Popen([chrome, url])
        return "Opened in Chrome."
    webbrowser.open(url)
    note = " (Chrome wasn't found, so I couldn't pick the account.)" if profile else ""
    return "Opened in your default browser." + note


def open_site(name: str, cfg: dict, account: str | None) -> str:
    site = cfg["sites"][name]
    account = account or site.get("default_account")
    msg = open_url(site["url"], cfg, account)
    return f"Opening {name}. {msg}"


def google_search(query: str, cfg: dict, account: str | None) -> str:
    open_url("https://www.google.com/search?q=" + quote_plus(query), cfg, account)
    return f"Searching Google for {query}."


def youtube_search(query: str, cfg: dict, account: str | None) -> str:
    account = account or cfg["sites"].get("youtube", {}).get("default_account")
    open_url("https://www.youtube.com/results?search_query=" + quote_plus(query), cfg, account)
    return f"Searching YouTube for {query}."


def open_app(name: str, cfg: dict) -> str:
    launch = cfg["apps"][name]["launch"]
    if sys.platform != "win32":
        return f"(Test mode) would open {name} via {launch}."
    try:
        if os.path.isabs(launch):
            subprocess.Popen([launch])
        else:
            # Protocols (spotify:) and PATH programs (calc.exe) resolve through Windows itself.
            os.startfile(launch)  # type: ignore[attr-defined]
        return f"Opening {name}."
    except OSError:
        return f"I couldn't find {name} on this PC. Is it installed?"
