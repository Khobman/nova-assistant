"""Controlling the Spotify desktop app: search, pick the right song / artist / album / playlist, press its
real Play button, play your own playlists, like / shuffle / repeat, and say what's playing.

How: Spotify is built on Chromium. Started with --force-renderer-accessibility it shows its buttons to
Windows UI Automation (the screen-reader system), each named the way a person would read it:
"Play God's Plan by Drake", "Play Liked Songs". Nova presses those buttons by name - no screen
coordinates, no guessing. It only presses buttons inside the section it means:
    search results   -> the area Spotify labels "main-view"
    your playlists   -> "Desktop_LeftSidebar_Id"
Nothing here sends, buys or deletes anything; playing music is a LOW-risk action. Restarting Spotify
(needed once if it was opened without accessibility) asks you first.
"""
from __future__ import annotations
import ctypes
import os
import re
import subprocess
import sys
import time
from urllib.parse import quote

from ..desktop import DesktopError
from .matching import Item, choose, split_by, words
from ..proc import clean_launch

FILTERS = {"song": "Songs", "artist": "Artists", "album": "Albums", "playlist": "Playlists",
           "podcast": "Podcasts & Shows", "audiobook": "Audiobooks"}
KIND_WORDS = {"song": "song", "songs": "song", "track": "song", "tracks": "song", "single": "song",
              "artist": "artist", "band": "artist", "rapper": "artist", "singer": "artist",
              "album": "album", "albums": "album", "playlist": "playlist", "playlists": "playlist", "mix": "playlist",
              "podcast": "podcast", "show": "podcast", "episode": "podcast", "audiobook": "audiobook"}


class SpotifyError(DesktopError):
    """Messages are written for you and shown as-is."""


class NotInLibrary(SpotifyError):
    pass


class NeedsRestart(SpotifyError):
    """Spotify is open but was started without accessibility, so Nova can't see its buttons."""


def spotify_exe() -> str | None:
    p = os.path.join(os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe")
    return p if os.path.isfile(p) else None


def installed() -> bool:
    return sys.platform == "win32" and spotify_exe() is not None


def _kill_spotify() -> None:
    """End Spotify's processes (only ever called after you agreed to restart Spotify)."""
    if sys.platform != "win32":
        return
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    pe = PE()
    pe.dwSize = ctypes.sizeof(PE)
    ok = k32.Process32FirstW(snap, ctypes.byref(pe))
    while ok:
        if pe.szExeFile.lower() == "spotify.exe":
            h = k32.OpenProcess(0x0001, False, pe.th32ProcessID)       # PROCESS_TERMINATE
            if h:
                k32.TerminateProcess(h, 0)
                k32.CloseHandle(h)
        ok = k32.Process32NextW(snap, ctypes.byref(pe))
    k32.CloseHandle(snap)


def parse_request(text: str) -> tuple[str, str, bool]:
    """'the song gods plan by drake' -> ('gods plan by drake', 'song', False);
    'my chill playlist' -> ('chill', 'playlist', True)."""
    t = re.sub(r"\s+on\s+spotify$", "", (text or "").strip(), flags=re.I).strip()
    mine = bool(re.match(r"^(my|our)\b", t, re.I)) or bool(re.search(r"\bfrom my library\b", t, re.I))
    kind = ""
    for w in re.findall(r"[a-z]+", t.lower()):
        if w in KIND_WORDS:
            kind = KIND_WORDS[w]
    t = re.sub(r"^(my|the|some|a)\s+", "", t, flags=re.I)
    t = re.sub(r"\b(the\s+)?(song|track|single|artist|band|rapper|singer|album|playlist|podcast|show|episode|"
               r"audiobook|mix)\b(\s+called)?", "", t, flags=re.I)
    t = re.sub(r"\bfrom my library\b", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" ,"), kind, mine


def press(control) -> None:
    """Press a button: the accessibility 'Invoke' first, a real click as a backup."""
    try:
        control.GetInvokePattern().Invoke()
    except Exception:
        control.Click(simulateMove=False)


def _startfile(uri: str) -> None:
    with clean_launch():
        os.startfile(uri)  # type: ignore[attr-defined]


class SpotifyController:
    """Runs every UI Automation call on the desktop-control thread (COM rules)."""

    def __init__(self, desktop, launcher=None, opener=None, sleep=time.sleep):
        self.d = desktop                       # nova.desktop.DesktopSession
        self._launch = launcher or self._launch_real
        self._open = opener or _startfile
        self.sleep = sleep

    # ------------------------------------------------------------ window & startup
    def _window(self):
        from .. import winctl
        wins = [w for w in self.d._finder() if w.process == "spotify.exe" and w.title]
        if not wins:
            return None
        return self.d.auto.ControlFromHandle(wins[0].handle), wins[0]

    def _main(self, root, timeout=1.0):
        c = root.Control(searchDepth=30, AutomationId="main-view")
        return c if c.Exists(timeout) else None

    def _launch_real(self, uri: str | None):
        exe = spotify_exe()
        if exe:
            args = [exe, "--force-renderer-accessibility"] + ([f"--uri={uri}"] if uri else [])
            with clean_launch():
                subprocess.Popen(args, close_fds=True)
        else:
            self._open(uri or "spotify:")

    def ensure(self, uri: str | None = None):
        """Make sure Spotify is open and Nova can see its buttons. Returns (root, window)."""
        found = self._window()
        if found is None:
            self._launch(uri)
            for _ in range(40):
                self.sleep(0.5)
                found = self._window()
                if found and self._main(found[0], 0.5):
                    self.sleep(1.0)
                    return found
            raise SpotifyError("Spotify didn't open. Is it installed and signed in?")
        if not self._main(found[0], 1.5):
            raise NeedsRestart("Spotify is open, but it was started in a way that hides its buttons from me.")
        if uri:
            self._open(uri)
        return found

    def restart(self, uri: str | None = None):
        _kill_spotify()
        self.sleep(2.0)
        self._launch(uri)
        for _ in range(40):
            self.sleep(0.5)
            found = self._window()
            if found and self._main(found[0], 0.5):
                self.sleep(1.0)
                return found
        raise SpotifyError("Spotify didn't come back after restarting.")

    # ------------------------------------------------------------ reading the page
    def _play_buttons(self, container, max_nodes=6000) -> list[Item]:
        auto = self.d.auto
        items, n = [], 0
        stack = {}                                    # depth -> group name, to label bare "Play" buttons
        walker = auto.WalkControl(container, includeTop=False, maxDepth=40)
        while True:
            try:                                      # the page can redraw while we read it: keep what we have
                c, depth = next(walker)
            except StopIteration:
                break
            except Exception:
                break
            n += 1
            if n > max_nodes:
                break
            try:
                ctype, name = c.ControlTypeName, (c.Name or "").strip()
            except Exception:
                continue
            if ctype in ("GroupControl", "DataItemControl") and name:
                stack[depth] = name
                for d in [k for k in stack if k > depth]:
                    stack.pop(d)
            if ctype != "ButtonControl" or not name.startswith("Play"):
                continue
            label = name[5:].strip() if name != "Play" else next((stack[k] for k in sorted(stack, reverse=True)
                                                                  if k < depth), "")
            if not label or label.lower().startswith(("next", "previous")):
                continue
            title, by = split_by(label)
            items.append(Item(label=label, title=title, by=by, rank=len(items), ref=c))
        return items

    def _current_labels(self) -> set[str]:
        found = self._window()
        if not found:
            return set()
        main = self._main(found[0], 0.3)
        return {i.label for i in self._play_buttons(main)} if main else set()

    def _wait_results(self, main, query: str, old: set[str] | None = None, timeout=9.0, settle=0.0) -> list[Item]:
        """Wait until fresh results for this search are showing (not the previous page's)."""
        if settle:
            self.sleep(settle)
        end = time.monotonic() + timeout
        last: list[Item] = []
        self.sleep(0.8)                              # let the new page start drawing
        while time.monotonic() < end:
            last = self._play_buttons(main, max_nodes=3500)
            labels = {i.label for i in last}
            fresh = bool(last) and (not old or labels != old)
            relevant = any(choose(query, [i], min_score=0.34)[0] for i in last[:12])
            if fresh and relevant:
                return last
            self.sleep(0.3)
        return last

    def _search_box_matches(self, query: str) -> bool:
        found = self._window()
        if not found:
            return False
        box = found[0].EditControl(searchDepth=30, Name="What do you want to play?")
        try:
            v = box.GetValuePattern().Value if box.Exists(0.3) else ""
        except Exception:
            v = ""
        return not v or words(v) == words(query) or set(words(query)) <= set(words(v))

    def now_playing(self) -> str:
        found = self._window()
        if not found:
            return ""
        title = found[1].title
        return "" if title.lower().startswith("spotify") else title

    # ------------------------------------------------------------ actions (call through self.d.call)
    def play(self, request: str, kind: str = "", restart_ok: bool = False) -> str:
        try:
            return self._play(request, kind, restart_ok)
        except SpotifyError:
            raise
        except Exception:
            self.sleep(1.0)                           # Spotify was mid-redraw; one calm retry
            return self._play(request, kind, False)

    def _play(self, request: str, kind: str = "", restart_ok: bool = False) -> str:
        query, k2, mine = parse_request(request)
        kind = kind or k2
        if mine or re.fullmatch(r"(my )?(liked|favou?rite|saved) (songs?|tracks?|music)", request.strip().lower()):
            try:
                return self.play_library(query if query else "liked songs", strict=True)
            except NotInLibrary:
                pass                                    # not one of yours: search Spotify instead
        if not query:
            raise SpotifyError("What should I play?")
        title, by = split_by(query)
        search_text = f"{title} {by}".strip() if by else query
        uri = "spotify:search:" + quote(search_text, safe="")
        old = self._current_labels()
        if restart_ok:
            root, win = self.restart(uri)
        else:
            root, win = self.ensure(uri)
        main = self._main(root, 4)
        if main is None:
            raise SpotifyError("I couldn't see Spotify's search page.")
        items = self._wait_results(main, search_text, old)
        if kind in FILTERS:
            chip = main.HyperlinkControl(searchDepth=30, Name=FILTERS[kind])
            if chip.Exists(3):
                before = {i.label for i in items}
                press(chip)
                items = self._wait_results(main, search_text, before, settle=0.6)
        if not items:
            raise SpotifyError(f"Spotify didn't show any results for “{query}”.")
        pick, score = choose(title if by else query, items, by=by, min_score=0.45)
        pick = pick or items[0]
        before = self.now_playing()
        press(pick.ref)
        for _ in range(12):
            self.sleep(0.5)
            now = self.now_playing()
            if now and now != before:
                break
        now = self.now_playing()
        return f"Playing {pick.label} on Spotify." + (f" Now playing: {now}." if now and now not in pick.label else "")

    def play_library(self, name: str, strict: bool = False) -> str:
        root, win = self.ensure()
        side = root.Control(searchDepth=30, AutomationId="Desktop_LeftSidebar_Id")
        if not side.Exists(3):
            raise SpotifyError("I couldn't see your library in Spotify.")
        items = self._play_buttons(side)
        if not items:
            raise SpotifyError("Your library list looks empty.")
        q = name or "liked songs"
        if re.fullmatch(r"(liked|favou?rite|saved)( songs?| tracks?| music)?", q.lower()):
            q = "liked songs"
        pick, score = choose(q, items, min_score=0.55)
        if not pick and strict:
            raise NotInLibrary(name)
        if not pick:
            names = ", ".join(i.label for i in items[:8])
            raise SpotifyError(f"I couldn't find “{name}” in your library. You have: {names}.")
        press(pick.ref)
        self.sleep(1.5)
        now = self.now_playing()
        return f"Playing {pick.label} from your library." + (f" Now playing: {now}." if now else "")

    # Buttons in the player bar change their names with their state, e.g. shuffle cycles
    #   "Enable Shuffle" (off) -> "Enable Smart Shuffle" (on) -> "Disable Smart Shuffle" (smart) -> off
    # and repeat cycles "Enable repeat" (off) -> "Enable repeat one" (all) -> "Disable repeat" (one) -> off.
    # Nova reads the current name and presses only as many times as needed - and only inside the
    # section Spotify calls "Now playing bar", never a button in a list.
    def _bar(self):
        root, win = self.ensure()
        bar = root.GroupControl(searchDepth=30, Name="Now playing bar")
        if not bar.Exists(2):
            raise SpotifyError("I couldn't find Spotify's player bar.")
        return bar

    def _bar_button(self, bar, *prefixes):
        for c, depth in self.d.auto.WalkControl(bar, includeTop=False, maxDepth=20):
            try:
                if c.ControlTypeName in ("ButtonControl", "CheckBoxControl") and \
                        any((c.Name or "").startswith(p) for p in prefixes):
                    return c
            except Exception:
                continue
        return None

    def _cycle(self, bar, prefixes, done, max_presses=3):
        for _ in range(max_presses + 1):
            b = self._bar_button(bar, *prefixes)
            if b is None:
                raise SpotifyError("I couldn't find that button. Is something playing?")
            if done(b.Name or ""):
                return True
            press(b)
            self.sleep(0.9)
        return False

    def control(self, action: str) -> str:
        bar = self._bar()
        if action == "like":
            b = self._bar_button(bar, "Add to Liked Songs", "Add to playlist")
            if b is None:
                raise SpotifyError("Nothing seems to be playing.")
            if b.Name.startswith("Add to playlist"):
                return "That song is already in your Liked Songs."
            press(b)
            self.sleep(0.6)
            return "Added to your Liked Songs."
        shuffle = ("Enable Shuffle", "Enable Smart Shuffle", "Disable Smart Shuffle", "Disable Shuffle")
        if action in ("shuffle", "shuffle_on"):
            self._cycle(bar, shuffle, lambda n: not n.startswith("Enable Shuffle"))
            return "Shuffle is on."
        if action == "shuffle_off":
            self._cycle(bar, shuffle, lambda n: n.startswith("Enable Shuffle"))
            return "Shuffle is off."
        repeat = ("Enable repeat", "Disable repeat")
        if action in ("repeat", "repeat_all"):
            self._cycle(bar, repeat, lambda n: n.startswith("Enable repeat one"))
            return "Repeating this playlist/album."
        if action == "repeat_one":
            self._cycle(bar, repeat, lambda n: n.startswith("Disable repeat"))
            return "Repeating this song."
        if action == "repeat_off":
            self._cycle(bar, repeat, lambda n: n.strip() == "Enable repeat")
            return "Repeat is off."
        if action in ("lyrics", "queue"):
            b = self._bar_button(bar, "Lyrics" if action == "lyrics" else "Queue")
            if b is None:
                raise SpotifyError("I couldn't find that button.")
            press(b)
            return "Showing the lyrics." if action == "lyrics" else "Showing the queue."
        raise SpotifyError("I can like the song, turn shuffle or repeat on/off, or show lyrics or the queue.")

    def library_names(self) -> list[str]:
        try:
            root, win = self.ensure()
        except SpotifyError:
            return []
        side = root.Control(searchDepth=30, AutomationId="Desktop_LeftSidebar_Id")
        return [i.label for i in self._play_buttons(side)] if side.Exists(2) else []
