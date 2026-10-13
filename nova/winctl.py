"""Windows window control via the Windows API (ctypes). Best-effort; no-ops elsewhere.

Lists visible top-level windows, brings one to the front, and tells which program owns a window.
(Clicking and typing inside apps lives in desktop.py, with its own safety rules.)
"""
from __future__ import annotations
import sys
from dataclasses import dataclass


@dataclass
class Window:
    handle: int
    title: str
    process: str


def list_windows() -> list[Window]:
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    out: list[Window] = []

    def proc_name(hwnd) -> str:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(520)
            size = wintypes.DWORD(520)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value.replace("\\", "/").rsplit("/", 1)[-1].lower()
        finally:
            kernel32.CloseHandle(h)
        return ""

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):  # no owner
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                title = buf.value.strip()
                if title and title not in ("Program Manager", "Settings"):
                    out.append(Window(int(hwnd), title, proc_name(hwnd)))
        return True

    user32.EnumWindows(cb, 0)
    return out


def focus(handle: int) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes
    user32 = ctypes.windll.user32
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, 9)          # SW_RESTORE
    # Windows only lets the foreground app hand focus over; pressing+releasing
    # ALT is the documented-in-practice way to be allowed to do it.
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    ok = bool(user32.SetForegroundWindow(handle))
    user32.BringWindowToTop(handle)
    return ok


def foreground() -> int | None:
    if sys.platform != "win32":
        return None
    import ctypes
    h = ctypes.windll.user32.GetForegroundWindow()
    return int(h) if h else None


def window_pid(handle: int) -> int | None:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return int(pid.value)
