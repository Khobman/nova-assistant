"""Search inside apps and websites, open Settings pages, and media keys.

Searches are built from FIXED templates - your words are only ever URL-encoded
into the query part, never into the address or the app link itself - so a
search can't turn into a different link or command.
"""
from __future__ import annotations
import os
import sys
import time
from dataclasses import dataclass
from urllib.parse import quote, quote_plus

from .. import actions
from ..security import validators
from ..security.policy import Tier
from ..understand import best
from .base import ActionPlan, Context, Tool, ToolError, ToolResult
from .web import check_account
from ..proc import clean_launch


@dataclass(frozen=True)
class Service:
    key: str
    label: str
    template: str              # {q} = URL-encoded query
    aliases: tuple = ()
    app: bool = False          # True = opens a desktop app via its own link type
    plus: bool = False         # encode spaces as + instead of %20


SERVICES = [
    Service("google", "Google", "https://www.google.com/search?q={q}", ("the web", "the internet", "online"), plus=True),
    Service("youtube", "YouTube", "https://www.youtube.com/results?search_query={q}", ("yt",), plus=True),
    Service("spotify", "Spotify", "spotify:search:{q}", ("spotify app",), app=True),
    Service("spotify web", "Spotify (web)", "https://open.spotify.com/search/{q}"),
    Service("google images", "Google Images", "https://www.google.com/search?tbm=isch&q={q}", ("images", "pictures", "photos"), plus=True),
    Service("google maps", "Google Maps", "https://www.google.com/maps/search/{q}", ("maps", "map")),
    Service("google news", "Google News", "https://news.google.com/search?q={q}", ("news",), plus=True),
    Service("google scholar", "Google Scholar", "https://scholar.google.com/scholar?q={q}", ("scholar",), plus=True),
    Service("google drive", "Google Drive", "https://drive.google.com/drive/search?q={q}", ("drive",), plus=True),
    Service("gmail", "Gmail", "https://mail.google.com/mail/u/0/#search/{q}", ("email", "my email", "mail")),
    Service("wikipedia", "Wikipedia", "https://en.wikipedia.org/w/index.php?search={q}", ("wiki",), plus=True),
    Service("amazon", "Amazon", "https://www.amazon.ca/s?k={q}", (), plus=True),
    Service("ebay", "eBay", "https://www.ebay.ca/sch/i.html?_nkw={q}", (), plus=True),
    Service("reddit", "Reddit", "https://www.reddit.com/search/?q={q}", (), plus=True),
    Service("github", "GitHub", "https://github.com/search?q={q}", (), plus=True),
    Service("stack overflow", "Stack Overflow", "https://stackoverflow.com/search?q={q}", ("stackoverflow",), plus=True),
    Service("twitch", "Twitch", "https://www.twitch.tv/search?term={q}", (), plus=True),
    Service("tiktok", "TikTok", "https://www.tiktok.com/search?q={q}", ("tick tock",), plus=True),
    Service("pinterest", "Pinterest", "https://www.pinterest.com/search/pins/?q={q}", (), plus=True),
    Service("netflix", "Netflix", "https://www.netflix.com/search?q={q}", (), plus=True),
    Service("roblox", "Roblox", "https://www.roblox.com/discover/?Keyword={q}", (), plus=True),
    Service("steam", "Steam store", "https://store.steampowered.com/search/?term={q}", ("steam store",), plus=True),
    Service("curseforge", "CurseForge", "https://www.curseforge.com/minecraft/search?search={q}", ("curse forge",), plus=True),
    Service("minecraft wiki", "Minecraft Wiki", "https://minecraft.wiki/?search={q}", (), plus=True),
    Service("khan academy", "Khan Academy", "https://www.khanacademy.org/search?page_search_query={q}", ("khan",), plus=True),
    Service("quizlet", "Quizlet", "https://quizlet.com/search?query={q}&type=sets", (), plus=True),
    Service("dictionary", "Dictionary", "https://www.merriam-webster.com/dictionary/{q}", ("the dictionary", "merriam webster")),
    Service("thesaurus", "Thesaurus", "https://www.merriam-webster.com/thesaurus/{q}", ()),
    Service("microsoft store", "Microsoft Store", "ms-windows-store://search/?query={q}", ("the store", "app store", "store"), app=True),
]
BY_KEY = {s.key: s for s in SERVICES}
APP_SCHEMES = {"spotify", "ms-windows-store"}          # the only app link types searches may use


def find_service(name: str) -> Service | None:
    m = best(name or "", [(s.key, "service", [s.key, s.label, *s.aliases]) for s in SERVICES], threshold=0.84)
    return BY_KEY[m.key] if m else None


def build_search(service: Service, query: str) -> str:
    q = (quote_plus if service.plus else quote)(query.strip(), safe="")
    return service.template.replace("{q}", q)


class SearchIn(Tool):
    name = "search_in"
    quick = True
    tier = Tier.LOW
    category = "Websites & search"
    title = "Search inside an app or site"
    description = ("Search for something inside a specific app or website and show the results: "
                   + ", ".join(s.label for s in SERVICES) + ". Use google_search for general web searches.")
    examples = ["search drake on spotify", "look up wireless earbuds on amazon", "find photosynthesis on khan academy",
                "search the microsoft store for minecraft", "show me pictures of red pandas"]
    parameters = {"type": "object", "properties": {
        "service": {"type": "string", "description": "Where to search, e.g. spotify, amazon, wikipedia, maps"},
        "query": {"type": "string"},
        "account": {"type": "string", "description": "Optional browser account, e.g. school or personal"}},
        "required": ["service", "query"]}

    def prepare(self, args, ctx: Context):
        svc = find_service(self.arg_str(args, "service", max_len=40))
        if not svc:
            raise ToolError("I can search these: " + ", ".join(s.label for s in SERVICES) + ".")
        query = self.arg_str(args, "query", max_len=200)
        account = check_account(args.get("account"), ctx.cfg) or ctx.cfg["sites"].get(svc.key, {}).get("default_account")
        target = build_search(svc, query)
        if svc.app:
            scheme = target.split(":", 1)[0]
            if scheme not in APP_SCHEMES:
                raise ToolError("That app link type isn't allowed.", security=True)

            def run():
                if sys.platform != "win32":
                    return ToolResult(f"(Test mode) would search {svc.label} for {query}.")
                try:
                    with clean_launch():
                        os.startfile(target)  # type: ignore[attr-defined]
                except OSError:
                    return ToolResult(f"I couldn't open {svc.label}. Is it installed?", ok=False)
                return ToolResult(f"Searching {svc.label} for {query}.")
            return ActionPlan(f"Search {svc.label} for '{query}'", run, signature=f"search_in|{svc.key}|{query}")
        v = validators.validate_url(target, set(), ctx.cfg["safety"].get("blocked_domains", []))
        if not v.allowed:
            raise ToolError(v.reason, security=True)
        return ActionPlan(f"Search {svc.label} for '{query}'" + (f" ({account} account)" if account else ""),
                          lambda: (actions.open_url(target, ctx.cfg, account),
                                   ToolResult(f"Searching {svc.label} for {query}."))[1],
                          signature=f"search_in|{svc.key}|{query}")


# ---------------------------------------------------------------- Settings pages (open only)
SETTINGS_PAGES = {
    "bluetooth": "bluetooth", "wifi": "network-wifi", "wi-fi": "network-wifi", "network": "network-status",
    "internet": "network-status", "display": "display", "screen": "display", "brightness": "display",
    "night light": "nightlight", "sound": "sound", "audio": "sound", "volume": "apps-volume",
    "microphone": "privacy-microphone", "mic": "privacy-microphone", "camera": "privacy-webcam",
    "updates": "windowsupdate", "windows update": "windowsupdate", "apps": "appsfeatures",
    "installed apps": "appsfeatures", "default apps": "defaultapps", "startup apps": "startupapps",
    "storage": "storagesense", "battery": "batterysaver", "power": "powersleep", "notifications": "notifications",
    "focus": "focus", "do not disturb": "notifications", "background": "personalization-background",
    "wallpaper": "personalization-background", "colors": "colors", "dark mode": "colors", "themes": "themes",
    "mouse": "mousetouchpad", "touchpad": "devices-touchpad", "keyboard": "typing", "printers": "printers",
    "date and time": "dateandtime", "time": "dateandtime", "language": "regionlanguage", "about": "about",
    "accounts": "yourinfo", "gaming": "gaming-gamebar", "game mode": "gaming-gamemode", "taskbar": "taskbar",
    "clipboard": "clipboard", "multitasking": "multitasking", "accessibility": "easeofaccess",
}


class OpenSettingsPage(Tool):
    name = "open_settings_page"
    quick = True
    tier = Tier.LOW
    category = "Apps & windows"
    title = "Open a Windows Settings page"
    description = ("Open a page of Windows Settings so the user can look or change something themselves "
                   "(Nova never changes system settings): " + ", ".join(sorted(set(SETTINGS_PAGES))) + ".")
    examples = ["open bluetooth settings", "open sound settings", "show my display settings"]
    parameters = {"type": "object", "properties": {"page": {"type": "string"}}, "required": ["page"]}

    def prepare(self, args, ctx):
        page = self.arg_str(args, "page", max_len=40).lower().replace(" settings", "").strip()
        m = best(page, [(k, "page", [k]) for k in SETTINGS_PAGES], threshold=0.85)
        if not m:
            raise ToolError("I can open these Settings pages: " + ", ".join(sorted(SETTINGS_PAGES)) + ".")
        uri = "ms-settings:" + SETTINGS_PAGES[m.key]

        def run():
            if sys.platform != "win32":
                return ToolResult(f"(Test mode) would open {uri}.")
            with clean_launch():
                os.startfile(uri)  # type: ignore[attr-defined]
            return ToolResult(f"Opened {m.key} settings. I can't change settings myself, but you can there.")
        return ActionPlan(f"Open {m.key} settings", run, signature=f"settings|{m.key}")


# ---------------------------------------------------------------- media keys
MEDIA_KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
              "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD}


def press_media(action: str, times: int = 1) -> None:
    if sys.platform != "win32":
        return
    import ctypes
    vk = MEDIA_KEYS[action]
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)


class MediaControl(Tool):
    name = "media_control"
    quick = True
    tier = Tier.LOW
    category = "Apps & windows"
    title = "Music and volume controls"
    description = ("Press the media keys: play_pause, next, previous, stop, volume_up, volume_down, mute. "
                   "Works with Spotify, YouTube in the browser and most players.")
    examples = ["pause the music", "next song", "turn the volume up", "mute"]
    parameters = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(MEDIA_KEYS)},
        "steps": {"type": "integer", "description": "For volume: how many steps (each is 2%), default 5"}},
        "required": ["action"]}

    def prepare(self, args, ctx):
        action = self.arg_str(args, "action", max_len=20).lower().replace(" ", "_")
        if action not in MEDIA_KEYS:
            raise ToolError("Media actions: " + ", ".join(MEDIA_KEYS) + ".")
        steps = 1
        if action.startswith("volume"):
            try:
                steps = max(1, min(int(args.get("steps") or 5), 25))
            except (TypeError, ValueError):
                steps = 5
        words = {"play_pause": "Play/pause", "next": "Next track", "previous": "Previous track", "stop": "Stopped",
                 "volume_up": "Volume up", "volume_down": "Volume down", "mute": "Mute toggled"}

        def run():
            press_media(action, steps)
            return ToolResult(words[action] + ".", speak="")
        return ActionPlan(words[action], run, signature=f"media|{action}|{time.monotonic()}")  # repeats are fine
