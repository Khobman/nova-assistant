"""A system-wide shortcut (default Ctrl+Alt+Space): press it in any app and Nova listens.

Uses Windows' own RegisterHotKey - Nova is told when that one key combination is pressed. It does NOT watch or
record any other keys (no keyboard hook), so it can't see what you type.
"""
from __future__ import annotations
import sys
import threading

MODS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
KEYS = {"space": 0x20, "n": 0x4E}
MOD_NOREPEAT = 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
LABELS = {"ctrl+alt+space": "Ctrl+Alt+Space", "ctrl+shift+space": "Ctrl+Shift+Space", "alt+n": "Alt+N",
          "ctrl+alt+n": "Ctrl+Alt+N", "win+alt+n": "Win+Alt+N", "off": "Off"}


def parse_combo(combo: str) -> tuple[int, int] | None:
    parts = (combo or "").lower().split("+")
    if not parts or parts == ["off"]:
        return None
    mods, key = 0, None
    for p in parts:
        if p in MODS:
            mods |= MODS[p]
        elif p in KEYS:
            key = KEYS[p]
        else:
            return None
    return (mods, key) if key and mods else None


class GlobalHotkey:
    def __init__(self, combo: str, callback):
        self.combo, self.callback = combo, callback
        self.error: str | None = None
        self._thread_id = None
        self._ready = threading.Event()
        self._thread = None

    def start(self) -> bool:
        if sys.platform != "win32" or parse_combo(self.combo) is None:
            return False
        self._thread = threading.Thread(target=self._run, daemon=True, name="nova-hotkey")
        self._thread.start()
        self._ready.wait(2)
        return self.error is None

    def _run(self):
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        mods, key = parse_combo(self.combo)
        self._thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, key):
            self.error = f"{LABELS.get(self.combo, self.combo)} is already used by another app."
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, 1)

    def stop(self):
        if self._thread_id and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        self._thread_id = None
