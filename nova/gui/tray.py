"""Nova's tray icon (by the clock), so it keeps running - and your timers keep ticking - when the window is closed.
Also: start with Windows (your user's "Run at sign-in" list; only Nova's own .exe, started quietly in the tray)."""
from __future__ import annotations
import os
import sys
import threading

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Nova"


class Tray:
    def __init__(self, app, icon_path: str):
        self.app = app
        self.icon_path = icon_path
        self.icon = None
        self.ok = False

    def start(self) -> bool:
        try:
            import pystray
            from PIL import Image
        except ImportError:
            return False
        try:
            img = Image.open(self.icon_path) if os.path.exists(self.icon_path) else Image.new("RGBA", (64, 64), "#FFC24B")
        except Exception:
            return False
        a = self.app

        def later(fn):
            return lambda icon=None, item=None: a.after(0, fn)

        menu = pystray.Menu(
            pystray.MenuItem("Open Nova", later(a.show_window), default=True),
            pystray.MenuItem("Talk to Nova", later(a.hotkey_pressed)),
            pystray.MenuItem(lambda item: "Resume" if a.brain.guard.paused else "Pause actions", later(a.toggle_pause)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Nova", later(a.quit_app)),
        )
        self.icon = pystray.Icon("nova", img, "Nova", menu)
        try:
            self.icon.run_detached()
            self.ok = True
        except Exception:
            self.ok = False
        return self.ok

    def notify(self, title: str, text: str):
        if self.icon is not None and self.ok:
            try:
                self.icon.notify(text, title)
            except Exception:
                pass

    def stop(self):
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:
                pass


def startup_command() -> str | None:
    """What Windows runs at sign-in: only the packaged Nova.exe (never a script)."""
    if not getattr(sys, "frozen", False):
        return None
    return f'"{sys.executable}" --tray'


def start_with_windows_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            val, _ = winreg.QueryValueEx(k, RUN_NAME)
            return bool(val)
    except OSError:
        return False


def set_start_with_windows(enabled: bool) -> str | None:
    """Returns an error message, or None when done."""
    if sys.platform != "win32":
        return "Only on Windows."
    import winreg
    cmd = startup_command()
    if enabled and not cmd:
        return "This works in the built Nova.exe (not when running from source)."
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
        return None
    except OSError as e:
        return f"Windows didn't allow it ({type(e).__name__})."


_ = threading
