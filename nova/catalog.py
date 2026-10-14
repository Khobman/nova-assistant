"""The apps in your Start menu, so you can open any of them by name.

Nova reads the same list the Start menu shows (Windows' "AppsFolder") and
opens an app exactly the way clicking it in Start would:
    explorer.exe shell:AppsFolder\\<AppID>
No command line, no arguments, nothing typed.

Safety:
  * System and scripting tools are never opened (Command Prompt, PowerShell,
    Terminal, Registry Editor, Windows Tools ...) - by name AND by program file.
  * Desktop programs must be real .exe files, not scripts, and not in
    temp/download folders.
  * Entries that are web links or odd link types are skipped.
"""
from __future__ import annotations
import ntpath
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from .security import validators
from .proc import clean_launch

BLOCKED_NAME_WORDS = re.compile(
    r"\b(command prompt|powershell|terminal|registry|regedit|windows tools|administrative tools|computer management|"
    r"services|group policy|local security|system configuration|disk management|device manager|event viewer|"
    r"task scheduler|recovery drive|odbc|iscsi|resource monitor|performance monitor|component services|"
    r"windows defender firewall|firewall|memory diagnostic|defragment|disk cleanup|print management|"
    r"hyper-v|sandbox|developer command|developer powershell|wsl|ubuntu|debian|kali|git bash|cmd)\b", re.I)
APPID_RE = re.compile(r"^[\w .{}\\/:!@#&()'+,\-~$=?%]{1,300}$")


@dataclass
class StartApp:
    name: str
    app_id: str

    @property
    def key(self) -> str:
        return self.name.lower()


def check_app(app: StartApp) -> str | None:
    """Why this Start menu entry can't be opened, or None if it's fine."""
    if not APPID_RE.fullmatch(app.app_id) or '"' in app.app_id or "\n" in app.app_id:
        return "it has an unusual app ID"
    if BLOCKED_NAME_WORDS.search(app.name):
        return "it's a system or scripting tool"
    low = app.app_id.lower()
    if re.match(r"^[a-z][a-z0-9+.-]*://", low) or low.startswith(("http:", "https:", "file:")):
        scheme = low.split(":", 1)[0]
        if scheme in ("http", "https", "file") or scheme in validators.BANNED_PROTOCOLS:
            return "it's a web link, not an app"
        return None                                         # e.g. steam://rungameid/...
    # Desktop programs show up as a path (sometimes behind a {known-folder-GUID}).
    if "\\" in low or "/" in low:
        exe = ntpath.basename(low.replace("/", "\\"))
        stem, ext = os.path.splitext(exe)
        if ext and ext != ".exe":
            return "it isn't a normal program (.exe)"
        if stem in validators.BANNED_EXECUTABLES:
            return "it's a system or scripting tool"
        norm = "\\" + low.replace("/", "\\")
        if any(p in norm for p in validators.RISKY_DIR_PARTS):
            return "it's in a temporary or download folder, where malware often hides"
    return None


def _enumerate_windows() -> list[StartApp]:
    """Read the Start menu's app list via the Windows shell (no PowerShell, no command line)."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return []
    apps: list[StartApp] = []
    pythoncom.CoInitialize()
    try:
        shell = win32com.client.Dispatch("Shell.Application")
        folder = shell.NameSpace("shell:::{4234d49b-0245-4df3-b780-3893943456e1}")
        for item in folder.Items():
            name, app_id = str(item.Name or "").strip(), str(item.Path or "").strip()
            if name and app_id:
                apps.append(StartApp(name[:80], app_id))
    except Exception:
        return []
    finally:
        pythoncom.CoUninitialize()
    return apps


class AppCatalog:
    """Cached list of Start menu apps (refreshed every 10 minutes)."""

    def __init__(self, loader=None, ttl: float = 600):
        self._loader = loader or (_enumerate_windows if sys.platform == "win32" else (lambda: []))
        self._ttl = ttl
        self._apps: list[StartApp] = []
        self._at = 0.0
        self._lock = threading.Lock()

    def apps(self) -> list[StartApp]:
        with self._lock:
            if not self._at or time.monotonic() - self._at > self._ttl:
                try:
                    found = self._loader()
                except Exception:
                    found = []
                seen, out = set(), []
                for a in found:
                    if a.key not in seen and check_app(a) is None:
                        seen.add(a.key)
                        out.append(a)
                self._apps, self._at = out, time.monotonic()
            return list(self._apps)

    def names(self) -> list[str]:
        return [a.name for a in self.apps()]

    def get(self, name: str) -> StartApp | None:
        n = name.lower()
        return next((a for a in self.apps() if a.key == n), None)


def launch(app: StartApp) -> str:
    """Open a Start menu app the way clicking it in Start would."""
    why = check_app(app)
    if why:
        raise OSError(f"I won't open {app.name}: {why}.")
    if sys.platform != "win32":
        return f"(Test mode) would open {app.name}."
    windir = os.environ.get("SystemRoot") or r"C:\Windows"
    explorer = os.path.join(windir, "explorer.exe")
    with clean_launch():
        subprocess.Popen([explorer, "shell:AppsFolder\\" + app.app_id], close_fds=True)
    return f"Opening {app.name}."
