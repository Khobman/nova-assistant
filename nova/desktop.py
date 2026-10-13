"""Seeing and using the buttons, boxes and lists inside desktop apps.

Uses Windows UI Automation - the accessibility system screen readers use - so
Nova presses an app's real buttons by name instead of guessing where to click
on the screen.

Safety (enforced here, below the AI):
  * Never touches apps that can run commands or hold secrets: terminals,
    PowerShell, File Explorer (its address bar can run programs), the Run box,
    Start menu/search, code editors with terminals, Task Manager, Windows
    Settings, Control Panel, password managers, sign-in/UAC windows - or Nova
    itself.
  * The window is re-checked right before every click/keypress.
  * Never types into password boxes.
  * Keys are limited to a safe list (no Windows-key shortcuts, no Alt+F4,
    no Ctrl+Alt+Del ...).
Risk levels for clicks / typing / Enter are decided in tools/desktop.py.

UI Automation is COM-based, so everything runs on one dedicated thread.
"""
from __future__ import annotations
import ctypes
import os
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass

from . import winctl
from .security import validators
from .understand import best

BLOCKED_PROCESSES = {
    *validators.BANNED_EXECUTABLES,
    "explorer", "searchhost", "searchapp", "startmenuexperiencehost", "shellexperiencehost", "systemsettings",
    "taskmgr", "control", "consent", "credentialuibroker", "lockapp", "logonui", "securityhealthsystray",
    "secureassessmentbrowser", "keepass", "keepassxc", "1password", "bitwarden", "lastpass", "dashlane",
    "nordpass", "roboform", "icloudpasswords", "enpass", "proton pass", "code", "code - insiders", "cursor",
    "windsurf", "devenv", "pycharm64", "idea64", "rider64", "webstorm64", "clion64", "goland64", "studio64",
    "eclipse", "pythonw", "python", "py", "pyw", "node", "notepad++", "sublime_text", "atom", "zed",
    "githubdesktop", "gitkraken", "sourcetree", "putty", "winscp", "filezilla", "mobaxterm", "termius",
    "virtualbox", "vmware", "vmconnect", "mstsc", "anydesk", "teamviewer", "rustdesk", "quickassist",
    "regedit", "mmc", "eventvwr", "perfmon", "resmon", "msconfig", "services", "nova",
}
BLOCKED_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow",
                   "Credential Dialog Xaml Host", "Windows.UI.Core.CoreWindow"}
BLOCKED_TITLES = re.compile(r"^(run|settings|windows security|user account control|task manager|"
                            r"command prompt|windows powershell|.*administrator:.*)$", re.I)
MESSAGING = {"discord", "teams", "ms-teams", "msteams", "slack", "whatsapp", "telegram", "signal", "messenger",
             "outlook", "olk", "thunderbird", "skype", "zoom", "element", "instagram", "snapchat", "wechat",
             "line", "viber", "mailspring", "hxoutlook"}

INTERESTING = {"ButtonControl", "EditControl", "HyperlinkControl", "ListItemControl", "MenuItemControl",
               "TabItemControl", "CheckBoxControl", "RadioButtonControl", "ComboBoxControl", "TreeItemControl",
               "SplitButtonControl", "DataItemControl", "DocumentControl", "TextControl"}

# Allowed key presses -> list of virtual-key codes (modifiers first)
VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "space": 0x20,
      "backspace": 0x08, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "f5": 0x74, "f": 0x46, "l": 0x4C, "k": 0x4B, "t": 0x54, "n": 0x4E,
      "a": 0x41, "c": 0x43, "v": 0x56, "z": 0x5A, "y": 0x59, "s": 0x53, "p": 0x50,
      "plus": 0xBB, "minus": 0xBD, "0": 0x30}
ALLOWED_KEYS = {"enter", "tab", "shift+tab", "escape", "space", "backspace", "up", "down", "left", "right", "home",
                "end", "pageup", "pagedown", "f5", "ctrl+f", "ctrl+l", "ctrl+k", "ctrl+t", "ctrl+n", "ctrl+a",
                "ctrl+c", "ctrl+v", "ctrl+z", "ctrl+y", "ctrl+s", "ctrl+tab", "ctrl+shift+tab", "alt+left",
                "alt+right", "ctrl+plus", "ctrl+minus", "ctrl+0", "ctrl+p"}


class DesktopError(Exception):
    pass


@dataclass
class Target:
    handle: int
    title: str
    process: str


def process_stem(process: str) -> str:
    return os.path.splitext((process or "").lower())[0]


def window_problem(t: Target, class_name: str = "") -> str | None:
    stem = process_stem(t.process)
    if not stem:
        return "I can't tell which program that window belongs to"
    if stem in BLOCKED_PROCESSES:
        return f"{t.process} can run commands or holds private settings, so I never control it"
    if class_name in BLOCKED_CLASSES:
        return "that's a terminal or sign-in window, which I never control"
    if BLOCKED_TITLES.match((t.title or "").strip()):
        return f"'{t.title}' is a system window I never control"
    return None


def is_messaging(t: Target) -> bool:
    stem = process_stem(t.process)
    return stem in MESSAGING or bool(re.search(r"discord|teams|whatsapp|outlook|slack|messenger|telegram",
                                               (t.title or "").lower()))


# ---------------------------------------------------------------- low-level input (Windows only)
if sys.platform == "win32":
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _send(events: list[tuple[int, int, int]]) -> None:
    """events: (vk, scan, flags)."""
    if sys.platform != "win32":
        return
    arr = (INPUT * len(events))()
    for i, (vk, scan, flags) in enumerate(events):
        arr[i].type = 1
        arr[i].u.ki = KEYBDINPUT(vk, scan, flags, 0, None)
    ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def type_text(text: str) -> None:
    """Type any characters (unicode), without interpreting anything as a shortcut."""
    for ch in text:
        if ch == "\n":
            continue                     # never press Enter by accident
        code = ord(ch)
        units = [code] if code < 0x10000 else [0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)]
        for u in units:
            _send([(0, u, 0x0004), (0, u, 0x0004 | 0x0002)])       # KEYEVENTF_UNICODE, then KEYUP
        time.sleep(0.004)


def press_keys(combo: str) -> None:
    if combo not in ALLOWED_KEYS:
        raise DesktopError("That key isn't on my safe list.")
    keys = [VK[k] for k in combo.split("+")]
    down = [(k, 0, 0) for k in keys]
    up = [(k, 0, 0x0002) for k in reversed(keys)]
    _send(down + up)


# ---------------------------------------------------------------- session
class DesktopSession:
    def __init__(self, finder=None, auto_module=None, max_items: int = 70, own_pid: int | None = None):
        self._finder = finder or winctl.list_windows
        self._auto = auto_module
        self.max_items = max_items
        self.own_pid = own_pid if own_pid is not None else os.getpid()
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self.target: Target | None = None
        self.elements: dict[int, dict] = {}
        self._controls: dict[int, object] = {}
        self.last_typed_search = False

    # ------------------------------------------------------------ thread plumbing
    def call(self, fn, timeout: float = 30):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True, name="nova-desktop")
            self._thread.start()
        box = {"ev": threading.Event()}
        self._jobs.put((fn, box))
        if not box["ev"].wait(timeout):
            raise DesktopError("The app took too long to respond.")
        if "err" in box:
            raise box["err"]
        return box.get("res")

    def _loop(self):
        init = None
        try:
            auto = self.auto
            init = auto.UIAutomationInitializerInThread() if hasattr(auto, "UIAutomationInitializerInThread") else None
            if init is not None:
                init.__enter__()
        except Exception:
            init = None
        while True:
            fn, box = self._jobs.get()
            try:
                box["res"] = fn()
            except DesktopError as e:
                box["err"] = e
            except Exception as e:
                box["err"] = DesktopError(f"The app didn't cooperate ({type(e).__name__}).")
            finally:
                box["ev"].set()

    @property
    def auto(self):
        if self._auto is None:
            try:
                import uiautomation
            except ImportError:
                raise DesktopError("App control isn't installed in this build of Nova.")
            uiautomation.SetGlobalSearchTimeout(2)
            self._auto = uiautomation
        return self._auto

    # ------------------------------------------------------------ choosing the window
    def find_window(self, name: str | None) -> Target:
        wins = [w for w in self._finder() if w.title]
        if name:
            n = name.lower().strip()
            cands = [(str(i), "win", [w.title, process_stem(w.process)]) for i, w in enumerate(wins)]
            m = best(n, cands, threshold=0.78)
            pick = wins[int(m.key)] if m else next((w for w in wins if n in w.title.lower()
                                                    or n.replace(" ", "") in w.process), None)
            if not pick:
                raise DesktopError(f"I don't see an open window for '{name}'. Open it first (e.g. 'open {name}').")
        else:
            fg = winctl.foreground() if sys.platform == "win32" else None
            pick = next((w for w in wins if fg and w.handle == fg and not self._is_nova(w)), None) \
                or (self.target and next((w for w in wins if w.handle == self.target.handle), None))
            if not pick:
                raise DesktopError("Which app should I look at? Say its name, e.g. 'look at Spotify'.")
        return Target(pick.handle, pick.title, pick.process)

    def _is_nova(self, w) -> bool:
        return winctl.window_pid(w.handle) == self.own_pid if sys.platform == "win32" else False

    def check_target(self, t: Target, control=None) -> None:
        if sys.platform == "win32" and winctl.window_pid(t.handle) == self.own_pid:
            raise DesktopError("That's my own window.")
        cls = ""
        try:
            cls = control.ClassName if control is not None else ""
        except Exception:
            pass
        why = window_problem(t, cls)
        if why:
            raise DesktopError(f"I won't control that: {why}.")

    # ------------------------------------------------------------ operations
    def look(self, name: str | None = None) -> dict:
        def job():
            t = self.find_window(name)
            auto = self.auto
            root = auto.ControlFromHandle(t.handle)
            self.check_target(t, root)
            if sys.platform == "win32":
                winctl.focus(t.handle)
                time.sleep(0.25)
            items, controls = [], {}
            deadline = time.monotonic() + 3.0
            visited = 0
            for control, depth in auto.WalkControl(root, includeTop=False, maxDepth=30):
                visited += 1
                if visited > 4000 or time.monotonic() > deadline or len(items) >= self.max_items:
                    break
                try:
                    ctype = control.ControlTypeName
                    if ctype not in INTERESTING:
                        continue
                    name_ = (control.Name or "").strip().replace("\n", " ")
                    if ctype == "TextControl" and (not name_ or len(items) > self.max_items * 0.6):
                        continue
                    editable = ctype in ("EditControl", "ComboBoxControl") or (ctype == "DocumentControl")
                    if not name_ and not editable:
                        continue
                    if control.IsOffscreen or not control.IsEnabled:
                        continue
                    rect = control.BoundingRectangle
                    if rect.width() <= 2 or rect.height() <= 2:
                        continue
                    secret = bool(getattr(control, "IsPassword", False))
                    aid = (control.AutomationId or "").lower()
                    search = editable and bool(re.search(r"search|find|query|filter", (name_ + " " + aid).lower()))
                except Exception:
                    continue
                eid = len(items) + 1
                items.append({"id": eid, "type": ctype.replace("Control", "").lower(), "label": name_[:90],
                              "editable": editable, "secret": secret, "search": search})
                controls[eid] = control
            self.target, self.elements, self._controls = t, {i["id"]: i for i in items}, controls
            return {"title": t.title, "process": t.process, "items": items}
        return self.call(job)

    def element(self, eid: int) -> dict | None:
        return self.elements.get(eid)

    def _control(self, eid: int):
        if self.target is None or eid not in self._controls:
            raise DesktopError("Look at the app first (app_look), then use the numbers it gives.")
        t = self.target
        live = next((w for w in self._finder() if w.handle == t.handle), None)
        if live is None:
            raise DesktopError("That window was closed.")
        self.check_target(Target(live.handle, live.title, live.process))
        if sys.platform == "win32":
            winctl.focus(t.handle)
            time.sleep(0.15)
        return self._controls[eid]

    def click(self, eid: int) -> dict:
        def job():
            c = self._control(eid)
            done = False
            for getter, action in (("GetInvokePattern", "Invoke"), ("GetTogglePattern", "Toggle"),
                                   ("GetSelectionItemPattern", "Select"), ("GetExpandCollapsePattern", "Expand")):
                try:
                    pat = getattr(c, getter)()
                    if pat:
                        getattr(pat, action)()
                        done = True
                        break
                except Exception:
                    continue
            if not done:
                c.Click(simulateMove=False)
            time.sleep(0.6)
            return {"ok": True}
        return self.call(job)

    def type(self, eid: int | None, text: str, submit: bool = False) -> dict:
        def job():
            if eid is not None:
                c = self._control(eid)
                if getattr(c, "IsPassword", False):
                    raise DesktopError("That's a password box. I never type into those.")
                set_ok = False
                try:
                    vp = c.GetValuePattern()
                    if vp and not vp.IsReadOnly:
                        c.SetFocus()
                        vp.SetValue(text)
                        set_ok = True
                except Exception:
                    set_ok = False
                if not set_ok:
                    c.SetFocus()
                    time.sleep(0.1)
                    type_text(text)
                self.last_typed_search = bool(self.elements.get(eid, {}).get("search"))
            else:
                if self.target is None:
                    raise DesktopError("Look at the app first (app_look).")
                self.check_target(self.target)
                focused = self.auto.GetFocusedControl()
                if focused is not None and getattr(focused, "IsPassword", False):
                    raise DesktopError("The selected box is a password box. I never type into those.")
                type_text(text)
                self.last_typed_search = False
            if submit:
                time.sleep(0.1)
                press_keys("enter")
            time.sleep(0.4)
            return {"ok": True}
        return self.call(job)

    def press(self, combo: str) -> dict:
        def job():
            if self.target is None:
                raise DesktopError("Look at the app first (app_look), so I know which window to use.")
            live = next((w for w in self._finder() if w.handle == self.target.handle), None)
            if live is None:
                raise DesktopError("That window was closed.")
            self.check_target(Target(live.handle, live.title, live.process))
            if sys.platform == "win32":
                winctl.focus(live.handle)
                time.sleep(0.15)
            press_keys(combo)
            time.sleep(0.4)
            return {"ok": True}
        return self.call(job)


def describe(snap: dict) -> str:
    lines = [f"APP WINDOW: {snap['title']} ({snap['process']})",
             "Things in the window (use the number to click or type):"]
    for it in snap["items"]:
        kind = ("password box - never type here" if it["secret"] else "search box" if it["editable"] and it["search"]
                else "text box" if it["editable"] else it["type"])
        lines.append(f"  [{it['id']}] {kind}: {it['label'] or '(no label)'}")
    if not snap["items"]:
        lines.append("  (This app doesn't expose its buttons to Windows. Try keyboard keys like ctrl+f, or "
                     "use its website instead.)")
    return "\n".join(lines)
