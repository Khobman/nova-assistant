"""Low-level launchers: open a URL in the right browser profile, start an app.

Only called by tools AFTER the security guard approved the plan. Defence in
depth: inputs are re-checked here, and nothing ever goes through a shell.
"""
from __future__ import annotations
import os
import subprocess
import sys
import webbrowser

from .security import validators
from .proc import clean_launch


class ActionError(Exception):
    pass


def _browser(cfg: dict) -> str | None:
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


def open_url(url: str, cfg: dict, account: str | None) -> str:
    if not validators.validate_url(url, set(), cfg["safety"].get("blocked_domains", [])).allowed:
        raise ActionError("the link failed a final safety check")
    account = account or cfg["browser"].get("default_account")     # e.g. searches -> your personal account
    if account not in cfg["accounts"]:
        account = None
    profile = cfg["accounts"].get(account, {}).get("chrome_profile") if account else None
    if profile is not None and not validators.validate_profile_name(profile):
        raise ActionError("the Chrome profile name is invalid")
    browser = _browser(cfg)
    if browser and profile:
        from .chrome_profiles import profile_exists
        if profile_exists(profile) is False:
            # Chrome would silently create a new, empty profile - which looks like "the wrong account".
            raise ActionError(f"your {account} account is set to Chrome profile '{profile}', which doesn't exist "
                              "on this PC. Pick the right one in Help → Setup → Your accounts")
    if browser:
        args = [browser] + ([f"--profile-directory={profile}"] if profile else []) + ["--", url]
        with clean_launch():
            subprocess.Popen(args, close_fds=True)
        return f"Opened in your {account} profile." if profile else "Opened in Chrome."
    with clean_launch():
        webbrowser.open(url, new=2)
    return "Opened in your default browser." + (" (Chrome wasn't found, so I couldn't pick the account.)" if profile else "")


def open_app(name: str, cfg: dict) -> str:
    launch = cfg["apps"][name]["launch"]
    if not validators.validate_launch_target(launch).allowed:
        raise ActionError("the app failed a final safety check")
    if sys.platform != "win32":
        return f"(Test mode) would open {name} via {launch}."
    if launch.lower() == "spotify:":
        from .media.spotify import spotify_exe
        exe = spotify_exe()
        if exe:     # open it with accessibility on, so "play ..." can press its buttons right away
            with clean_launch():
                subprocess.Popen([exe, "--force-renderer-accessibility"], close_fds=True)
            return f"Opening {name}."
    try:
        if len(launch) > 2 and launch[1] == ":" and launch[2] in "\\/":
            with clean_launch():
                subprocess.Popen([launch], cwd=os.path.dirname(launch), close_fds=True)
        elif launch.lower().endswith(".exe"):
            # Windows built-in: only run the real copy from the Windows folder.
            windir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
            for folder in (os.path.join(windir, "System32"), windir):
                real = os.path.join(folder, launch)
                if os.path.isfile(real):
                    with clean_launch():
                        subprocess.Popen([real], cwd=folder, close_fds=True)
                    break
            else:
                with clean_launch():
                    os.startfile(launch, cwd=windir)  # type: ignore[attr-defined]
        else:
            with clean_launch():
                os.startfile(launch)  # type: ignore[attr-defined]  # app links like spotify:
        return f"Opening {name}."
    except OSError:
        return f"I couldn't start {name}. Is it installed?"
