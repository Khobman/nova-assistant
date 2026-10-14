"""Screenshots for "what's on my screen?" - taken only when you ask, kept in memory, never saved or uploaded.

The picture goes to the vision model running in Ollama on THIS PC. Nova looks at the window you're using (not
its own window) unless you say "the whole screen". Password managers and Windows sign-in / security windows are
never captured.
"""
from __future__ import annotations
import io
import os
import re
import sys
from dataclasses import dataclass

PRIVATE_PROCESSES = {"keepass", "keepassxc", "1password", "bitwarden", "lastpass", "dashlane", "nordpass", "roboform",
                     "icloudpasswords", "enpass", "proton pass", "protonpass", "credentialuibroker", "lockapp",
                     "logonui", "consent", "securityhealthsystray"}
PRIVATE_TITLES = re.compile(r"(password manager|windows security|user account control|sign in to windows|"
                            r"credential|^bitwarden|^1password|keepass)", re.I)
MAX_SIDE = 1600


class ScreenError(Exception):
    pass


@dataclass
class Shot:
    png: bytes
    width: int
    height: int
    title: str          # window title or "your screen"
    process: str


def _stem(process: str) -> str:
    return re.sub(r"\.exe$", "", (process or "").lower())


def private_window(title: str, process: str) -> bool:
    return _stem(process) in PRIVATE_PROCESSES or bool(PRIVATE_TITLES.search(title or ""))


def _win_info(hwnd: int):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    rect = wintypes.RECT()
    # The visible frame (without the invisible resize borders Windows adds)
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
    cloaked = ctypes.c_int(0)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return buf.value.strip(), (rect.left, rect.top, rect.right, rect.bottom), bool(cloaked.value)


def _proc(hwnd: int) -> str:
    from . import winctl
    for w in winctl.list_windows():
        if w.handle == hwnd:
            return w.process
    pid = winctl.window_pid(hwnd)
    return f"pid{pid}"


def pick_window(own_pid: int | None = None):
    """The window you're working in: the foreground one, or (if that's Nova) the next one down."""
    import ctypes
    user32 = ctypes.windll.user32
    own_pid = os.getpid() if own_pid is None else own_pid
    from . import winctl
    h = user32.GetForegroundWindow()
    seen = 0
    while h and seen < 400:
        seen += 1
        if user32.IsWindowVisible(h) and not user32.IsIconic(h) and winctl.window_pid(h) != own_pid \
                and not user32.GetWindow(h, 4):
            title, rect, cloaked = _win_info(h)
            w, hgt = rect[2] - rect[0], rect[3] - rect[1]
            ex = user32.GetWindowLongW(h, -20)
            if title and not cloaked and w >= 200 and hgt >= 120 and not ex & 0x80 and \
                    title not in ("Program Manager",):
                return int(h), title, rect
        h = user32.GetWindow(h, 2)            # GW_HWNDNEXT: the window underneath
    return None


def capture(target: str = "window", own_pid: int | None = None) -> Shot:
    if sys.platform != "win32":
        raise ScreenError("Looking at the screen only works on Windows.")
    try:
        from PIL import ImageGrab
    except ImportError:
        raise ScreenError("Screen capture isn't available (Pillow is missing).")
    title, process, bbox = "your screen", "", None
    if target != "screen":
        got = pick_window(own_pid)
        if got:
            hwnd, title, bbox = got
            process = _proc(hwnd)
            if private_window(title, process):
                raise ScreenError(f"That's {title or 'a private window'} - I never look at password managers or "
                                  "sign-in windows.")
    try:
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
    except Exception as e:
        raise ScreenError(f"I couldn't take a screenshot ({type(e).__name__}).")
    img = img.convert("RGB")
    if max(img.size) > MAX_SIDE:
        scale = MAX_SIDE / max(img.size)
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False)
    return Shot(buf.getvalue(), img.width, img.height, title, process)


def thumbnail(png: bytes, width: int = 360):
    """A small preview (PIL Image) for the chat."""
    from PIL import Image
    img = Image.open(io.BytesIO(png))
    scale = width / img.width
    return img.resize((width, max(1, int(img.height * scale))))
