"""Carries out actions that the SecurityGuard has already approved.

Defence in depth: even though the guard checked everything, this file
re-checks the final URL, browser path and profile name right before use, and
never uses a shell (arguments are passed as a list).
"""
from __future__ import annotations
import os
import subprocess
import sys
import webbrowser
from urllib.parse import quote_plus

from .security import validators


class ActionError(Exception):
    pass


def _browser(cfg: dict) -> str | None:
    """Return a validated browser path, or None to fall back to the default browser."""
    candidates = [
        cfg["browser"].get("chrome_path", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if c and os.path.isfile(c) and validators.validate_browser_path(c).allowed:
            return c
    return None


def _no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def open_url(url: str, cfg: dict, account: str | None) -> str:
    # Re-check right before use. Lookalike warnings were already confirmed by you.
    if not validators.validate_url(url, set(), cfg["safety"].get("blocked_domains", [])).allowed:
        raise ActionError("the link failed a final safety check")

    profile = cfg["accounts"].get(account, {}).get("chrome_profile") if account else None
    if profile is not None and not validators.validate_profile_name(profile):
        raise ActionError("the Chrome profile name is invalid")

    browser = _browser(cfg)
    if browser:
        args = [browser]
        if profile:
            args.append(f"--profile-directory={profile}")
        args += ["--", url]  # "--" means: nothing after this is a browser option
        subprocess.Popen(args, close_fds=True, creationflags=_no_window_flags())
        return f"Opened in your {account} profile." if profile else "Opened in Chrome."
    webbrowser.open(url, new=2)
    return "Opened in your default browser." + (" (Chrome wasn't found, so I couldn't pick the account.)" if profile else "")


def open_site(name: str, cfg: dict, account: str | None) -> str:
    site = cfg["sites"][name]
    account = account or site.get("default_account")
    return f"Opening {name}. " + open_url(site["url"], cfg, account)


def google_search(query: str, cfg: dict, account: str | None) -> str:
    open_url("https://www.google.com/search?q=" + quote_plus(query), cfg, account)
    return f"Searching Google for {query}."


def youtube_search(query: str, cfg: dict, account: str | None) -> str:
    account = account or cfg["sites"].get("youtube", {}).get("default_account")
    open_url("https://www.youtube.com/results?search_query=" + quote_plus(query), cfg, account)
    return f"Searching YouTube for {query}."


def open_app(name: str, cfg: dict) -> str:
    launch = cfg["apps"][name]["launch"]
    if not validators.validate_launch_target(launch).allowed:
        raise ActionError("the app failed a final safety check")
    if sys.platform != "win32":
        return f"(Test mode) would open {name} via {launch}."
    try:
        if len(launch) > 2 and launch[1] == ":" and launch[2] in "\\/":
            # Start in the program's own folder, with no extra arguments.
            subprocess.Popen([launch], cwd=os.path.dirname(launch), close_fds=True)
        elif launch.lower().endswith(".exe"):
            # Windows built-in: only ever run the copy in the Windows folder,
            # never a same-named file that happens to sit somewhere else.
            windir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
            for folder in (os.path.join(windir, "System32"), windir):
                real = os.path.join(folder, launch)
                if os.path.isfile(real):
                    subprocess.Popen([real], cwd=folder, close_fds=True)
                    break
            else:
                os.startfile(launch, cwd=windir)  # type: ignore[attr-defined]  # Store-app aliases
        else:
            os.startfile(launch)  # type: ignore[attr-defined]  # app links like spotify:
        return f"Opening {name}."
    except OSError:
        return f"I couldn't start {name}. Is it installed?"
