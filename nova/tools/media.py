"""Playing music and video: Spotify (desktop app), YouTube / Netflix / Disney+ / Prime Video (Nova's browser).

All LOW risk - playing something can't send, buy or delete anything. The one exception: if Spotify is
already open in a way that hides its buttons, Nova has to restart it once, which stops the current song,
so that step asks you first (MEDIUM).
"""
from __future__ import annotations
import re

from ..browser import BrowserError
from ..desktop import DesktopError
from ..media import spotify as sp
from ..media import web
from ..security.policy import Tier
from .base import ActionPlan, Context, Tool, ToolError, ToolResult


def _spotify(ctx: Context) -> sp.SpotifyController:
    if ctx.desktop is None:
        raise ToolError("App control isn't available.")
    return sp.SpotifyController(ctx.desktop)


def _browser(ctx: Context):
    if ctx.browser is None:
        raise ToolError("Nova's browser isn't available.")
    return ctx.browser


class SpotifyPlay(Tool):
    name = "spotify_play"
    quick = True
    tier = Tier.LOW
    category = "Music & video"
    title = "Play on Spotify"
    description = ("Play a specific song, artist, album, playlist or podcast in the Spotify app, or one of the user's "
                   "own playlists ('my liked songs', 'my chill playlist'). Nova searches, picks the best match and "
                   "presses Play. kind can be song, artist, album, playlist or podcast.")
    examples = ["play god's plan by drake", "play kendrick lamar on spotify", "play my liked songs",
                "play the lofi beats playlist", "play the album after hours"]
    parameters = {"type": "object", "properties": {
        "request": {"type": "string", "description": "What to play, e.g. 'blinding lights by the weeknd'"},
        "kind": {"type": "string", "enum": ["", "song", "artist", "album", "playlist", "podcast"]}},
        "required": ["request"]}

    def prepare(self, args, ctx):
        req = self.arg_str(args, "request", max_len=150)
        kind = (args.get("kind") or "").strip().lower()
        if kind not in ("", "song", "artist", "album", "playlist", "podcast", "audiobook"):
            kind = ""
        if ctx.platform == "win32" and not sp.installed():
            raise ToolError("The Spotify app isn't installed. I can play it on YouTube instead - just say "
                            f"'play {req} on youtube'.")
        controller = _spotify(ctx)
        restart = False
        if ctx.platform == "win32":
            try:
                ctx.desktop.call(lambda: controller.ensure(), timeout=40)
            except sp.NeedsRestart:
                restart = True
            except (sp.SpotifyError, DesktopError):
                pass

        def run():
            try:
                text = ctx.desktop.call(lambda: controller.play(req, kind, restart_ok=restart), timeout=90)
            except (sp.SpotifyError, DesktopError) as e:
                return ToolResult(str(e), ok=False)
            return ToolResult(text, speak=text.split(" Now playing")[0])
        plan = ActionPlan(f"Play {req} on Spotify", run, signature=f"spotify_play|{req}|{kind}")
        if restart:
            plan.tier = Tier.MEDIUM
            plan.warnings.append("Spotify is open in a way that hides its buttons from me, so I need to restart it "
                                 "once (the current song will stop). After that it stays controllable.")
        return plan


class SpotifyControl(Tool):
    name = "spotify_control"
    quick = True
    tier = Tier.LOW
    category = "Music & video"
    title = "Spotify buttons"
    description = ("In the Spotify app's player bar: like the current song, shuffle on/off, repeat (all / this song / "
                   "off), show lyrics or the queue. Nova checks the current state first, so 'on' never turns it off.")
    examples = ["like this song", "turn on shuffle", "repeat this song", "turn off repeat", "show the lyrics"]
    ACTIONS = ("like", "shuffle_on", "shuffle_off", "repeat_all", "repeat_one", "repeat_off", "lyrics", "queue")
    parameters = {"type": "object", "properties": {"action": {"type": "string", "enum": list(ACTIONS)}},
                  "required": ["action"]}

    def prepare(self, args, ctx):
        action = self.arg_str(args, "action", max_len=20).lower().replace(" ", "_")
        action = {"shuffle": "shuffle_on", "repeat": "repeat_all"}.get(action, action)
        if action not in self.ACTIONS:
            raise ToolError("I can like the song, turn shuffle or repeat on/off, or show lyrics or the queue.")
        controller = _spotify(ctx)

        def run():
            try:
                return ToolResult(ctx.desktop.call(lambda: controller.control(action), timeout=40))
            except (sp.SpotifyError, DesktopError) as e:
                return ToolResult(str(e), ok=False)
        return ActionPlan(f"Spotify: {action}", run, signature=f"spotify_control|{action}")


def _played(res: dict, where: str) -> ToolResult:
    by = f" by {res['by']}" if res.get("by") else ""
    note = "" if res.get("playing") in (True, None) else " (press play if it didn't start)"
    return ToolResult(f"Playing “{res['title']}”{by} on {where}.{note}", sources=[], untrusted=True,
                      speak=f"Playing {res['title']}")


class YoutubePlay(Tool):
    name = "youtube_play"
    quick = True
    tier = Tier.LOW
    category = "Music & video"
    title = "Play a YouTube video"
    description = ("Find and play a specific video on YouTube in Nova's browser (no link needed). Say a channel with "
                   "'by': 'minecraft tutorial by grian'.")
    examples = ["play how black holes form on youtube", "watch the newest mrbeast video", "put on lofi girl on youtube"]
    parameters = {"type": "object", "properties": {"request": {"type": "string"}}, "required": ["request"]}

    def prepare(self, args, ctx):
        req = self.arg_str(args, "request", max_len=150)
        browser = _browser(ctx)

        def run():
            try:
                return _played(web.youtube_play(browser, req), "YouTube")
            except BrowserError as e:
                return ToolResult(str(e), ok=False)
        return ActionPlan(f"Play “{req}” on YouTube", run, signature=f"youtube_play|{req}")


class StreamPlay(Tool):
    name = "stream_play"
    quick = True
    tier = Tier.LOW
    category = "Music & video"
    title = "Play a show or movie"
    description = ("Find and play a movie or show on Netflix, Disney+ or Prime Video in Nova's browser. The user signs "
                   "in to those sites in Nova's browser once; Nova never types passwords.")
    examples = ["watch stranger things on netflix", "put on the office on netflix", "play bluey on disney plus"]
    parameters = {"type": "object", "properties": {
        "service": {"type": "string", "enum": list(web.STREAMING)}, "title": {"type": "string"},
        "profile": {"type": "string", "description": "Profile name, if the user said one"}},
        "required": ["service", "title"]}

    def prepare(self, args, ctx):
        service = self.arg_str(args, "service", max_len=20).lower().replace("+", " plus").replace("  ", " ").strip()
        service = {"disney": "disney plus", "disneyplus": "disney plus", "prime": "prime video",
                   "amazon prime": "prime video"}.get(service, service)
        if service not in web.STREAMING:
            raise ToolError("I can play from Netflix, Disney+ and Prime Video.")
        title = self.arg_str(args, "title", max_len=120)
        profile = self.arg_str(args, "profile", required=False, max_len=40)
        browser = _browser(ctx)

        def run():
            nonlocal profile
            for _ in range(2):
                try:
                    return _played(web.stream_play(browser, service, title, profile), service.title())
                except web.ProfileNeeded as e:
                    if ctx.channel is None:
                        return ToolResult("Which profile should I use? " + ", ".join(e.names), ok=False)
                    profile = ctx.channel.ask("Which profile should I use: " + ", ".join(e.names) + "?")
                    if not profile:
                        return ToolResult("Okay, I didn't pick a profile.", ok=False)
                except BrowserError as e:
                    return ToolResult(str(e), ok=False)
            return ToolResult("I couldn't pick that profile.", ok=False)
        return ActionPlan(f"Play “{title}” on {service.title()}", run, signature=f"stream_play|{service}|{title}")


class PickOnPage(Tool):
    name = "pick_on_page"
    quick = True
    tier = Tier.LOW
    category = "Music & video"
    title = "Pick something on the page"
    description = ("In Nova's browser, open the video/show/result the user describes from what's on the page now: "
                   "'the second video', 'the one by mrbeast', 'the minecraft one'.")
    examples = ["play the second video", "click the one by mrbeast", "open the minecraft one"]
    parameters = {"type": "object", "properties": {"request": {"type": "string"}}, "required": ["request"]}

    def prepare(self, args, ctx):
        req = self.arg_str(args, "request", max_len=150)
        browser = _browser(ctx)

        def run():
            try:
                res = web.pick_on_page(browser, req)
            except BrowserError as e:
                # Nothing suitable on the page (or no page open): treat it as a YouTube request instead.
                what = re.sub(r"^(play|click|open|watch|pick|choose|select|start|put on)\s+(the\s+)?", "", req,
                              flags=re.I)
                what = re.sub(r"\s+(one|video)$", "", what, flags=re.I).strip()
                if what and not re.search(r"\b(first|second|third|fourth|fifth|last|top)\b", what):
                    try:
                        return _played(web.youtube_play(browser, what), "YouTube")
                    except BrowserError:
                        pass
                return ToolResult(str(e), ok=False)
            return _played(res, "the page") if res.get("playing") is not None else \
                ToolResult(f"Opened “{res['title']}”.", untrusted=True)
        return ActionPlan(f"Pick “{req}” on the page", run, signature=f"pick_on_page|{req}")


class VideoControl(Tool):
    name = "video_control"
    quick = True
    tier = Tier.LOW
    category = "Music & video"
    title = "Video controls"
    description = ("Control the video in Nova's browser: pause, play, fullscreen, exit_fullscreen, captions, mute, "
                   "next, forward, back, theater, skip_ad, skip_intro, next_episode.")
    examples = ["skip the ad", "full screen", "turn on captions", "skip intro", "next episode"]
    parameters = {"type": "object", "properties": {"action": {"type": "string"}}, "required": ["action"]}

    def prepare(self, args, ctx):
        action = self.arg_str(args, "action", max_len=20).lower().replace(" ", "_")
        browser = _browser(ctx)

        def run():
            try:
                return ToolResult(web.video_control(browser, action))
            except BrowserError as e:
                return ToolResult(str(e), ok=False)
        return ActionPlan(f"Video: {action.replace('_', ' ')}", run, signature=f"video|{action}", read_only=True)
