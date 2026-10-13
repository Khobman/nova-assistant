"""Navigating websites in Nova's own browser window.

The AI works like a person would: open a page, LOOK at the numbered list of
buttons/links/boxes, click or type by number, look again.

Risk rules (enforced here, not by the AI):
  * Looking, scrolling, going back, following ordinary links:  LOW
  * Typing into a search box (and pressing Enter):             LOW
  * Typing into any other box:                                  LOW, or MEDIUM if the task read web content
  * Submitting a form (Enter in a non-search box):              MEDIUM - asks you
  * Buttons like Send / Post / Buy / Pay / Place order /
    Delete / Transfer / Upload / Install / Download:             HIGH - only your CLICK on Yes allows it
  * Buttons like Submit / Confirm / Subscribe / Share / Reply /
    Accept / Sign out / Add to cart:                            MEDIUM - asks you
  * Password / card / one-time-code boxes:                      never typed into
"""
from __future__ import annotations
import re

from ..browser import BrowserError, describe, navigation_problem
from ..security import validators
from ..security.policy import Tier
from .base import ActionPlan, Context, Tool, ToolError, ToolResult
from .web import known_domains

HIGH_WORDS = re.compile(
    r"\b(send|post|publish|tweet|buy|purchase|pay|payment|checkout|check out|place (?:your )?order|order now|"
    r"complete (?:order|purchase)|delete|remove|erase|transfer|donate|withdraw|upload|install|download|"
    r"submit (?:payment|order)|confirm (?:payment|order|purchase)|book now|reserve|bid)\b", re.I)
MEDIUM_WORDS = re.compile(
    r"\b(submit|confirm|subscribe|unsubscribe|share|reply|comment|accept|agree|allow|sign out|log ?out|"
    r"add to (?:cart|bag|basket)|join|follow|unfollow|like|save changes|apply|turn in|hand in|mark as done|"
    r"unsend|archive|block|report|enroll|register|sign up|create account|continue to payment)\b", re.I)
KEYS = {"enter": "Enter", "tab": "Tab", "shift+tab": "Shift+Tab", "escape": "Escape", "esc": "Escape",
        "pagedown": "PageDown", "page down": "PageDown", "pageup": "PageUp", "page up": "PageUp",
        "down": "ArrowDown", "up": "ArrowUp", "left": "ArrowLeft", "right": "ArrowRight", "space": "Space",
        "home": "Home", "end": "End", "backspace": "Backspace", "ctrl+f": "Control+F", "f5": "F5"}
TRUSTED_SITES = {"google.com", "youtube.com", "wikipedia.org", "amazon.ca", "amazon.com", "reddit.com", "github.com",
                 "stackoverflow.com", "twitch.tv", "spotify.com", "khanacademy.org", "quizlet.com", "roblox.com",
                 "steampowered.com", "curseforge.com", "minecraft.wiki", "merriam-webster.com", "ebay.ca",
                 "netflix.com", "disneyplus.com", "primevideo.com", "microsoft.com", "office.com", "bing.com", "duckduckgo.com", "britannica.com",
                 "nasa.gov", "bbc.com", "cbc.ca", "weather.gc.ca", "theweathernetwork.com", "desmos.com", "canva.com"}


def click_tier(label: str) -> tuple[Tier, str | None]:
    if HIGH_WORDS.search(label or ""):
        return Tier.HIGH, f"'{label[:60]}' could send, buy, delete or install something."
    if MEDIUM_WORDS.search(label or ""):
        return Tier.MEDIUM, f"'{label[:60]}' changes something on the site."
    return Tier.LOW, None


def _session(ctx: Context):
    if ctx.browser is None:
        raise ToolError("Website control isn't available.")
    return ctx.browser


def _element(ctx: Context, args) -> tuple[int, dict]:
    raw = args.get("element")
    try:
        eid = int(str(raw).strip().strip("[]#"))
    except (TypeError, ValueError):
        raise ToolError("Give the element's number from browser_look, e.g. 12.")
    el = _session(ctx).element(eid)
    if el is None:
        raise ToolError(f"There's no item [{eid}] on the page right now. Call browser_look first.")
    return eid, el


def _result(snap: dict, lead: str, only_view: bool = True) -> ToolResult:
    return ToolResult(lead + "\n" + describe(snap, only_view=only_view), untrusted=True,
                      speak=lead)


def _run(fn, lead):
    def run():
        try:
            return _result(fn(), lead)
        except BrowserError as e:
            return ToolResult(str(e), ok=False)
    return run


def _resolve_target(target: str, ctx: Context) -> str:
    t = target.strip()
    site = ctx.cfg["sites"].get(t.lower())
    if site:
        return site["url"]
    for key, s in ctx.cfg["sites"].items():
        if t.lower() in s.get("aliases", []):
            return s["url"]
    if "://" not in t:
        if " " in t or "." not in t:
            raise ToolError("Give a web address (like wikipedia.org) or one of the saved sites.")
        t = "https://" + t
    return t


class BrowserOpen(Tool):
    name = "browser_open"
    tier = Tier.LOW
    category = "Browse websites"
    title = "Open a page in Nova's browser"
    description = ("Open a web page in Nova's own browser window so you can then look at it and click/type. "
                   "Use this (not open_website) when the task needs doing things ON a website. Accepts a URL or a "
                   "saved site name. Returns the page's numbered items.")
    examples = ["go to wikipedia and find the article about volcanoes", "on youtube, find a video about black holes "
                "and play it", "check the weather on the weather network"]
    parameters = {"type": "object", "properties": {"url": {"type": "string", "description": "URL or saved site name"}},
                  "required": ["url"]}

    def prepare(self, args, ctx):
        url = _resolve_target(self.arg_str(args, "url", max_len=2000), ctx)
        why = navigation_problem(url, ctx.cfg["safety"].get("blocked_domains", []))
        if why:
            raise ToolError(f"I won't open that page: {why}.", security=True)
        plan = ActionPlan(f"Open {url[:80]} in Nova's browser", _run(lambda: _session(ctx).goto(url), f"Opened {url[:80]}."),
                          signature=f"browser_open|{url}")
        host = (url.split("://", 1)[1].split("/")[0].split(":")[0]).lower()
        reg = validators.registrable_domain(host)
        known = {validators.registrable_domain(d) for d in known_domains(ctx.cfg)} | TRUSTED_SITES
        v = validators.validate_url("https://" + url.split("://", 1)[1], known_domains(ctx.cfg) | TRUSTED_SITES,
                                    ctx.cfg["safety"].get("blocked_domains", []))
        plan.warnings += v.warnings
        if v.raise_to or reg not in known:
            plan.tier = Tier.MEDIUM          # unfamiliar site: ask first (same rule as opening links)
        return plan


class BrowserLook(Tool):
    name = "browser_look"
    observes = True
    tier = Tier.LOW
    category = "Browse websites"
    title = "See what's on the page"
    description = ("List the numbered buttons, links and boxes on the current page in Nova's browser, plus the start "
                   "of the page text. Call this before clicking or typing, and again after, to check what happened.")
    examples = ["what's on the page", "what can I click here"]
    parameters = {"type": "object", "properties": {"all": {"type": "boolean",
                  "description": "Include items below the visible area"}}}

    def prepare(self, args, ctx):
        only_view = not bool(args.get("all"))

        def run():
            try:
                return _result(_session(ctx).look(), "Here's the page.", only_view=only_view)
            except BrowserError as e:
                return ToolResult(str(e), ok=False)
        return ActionPlan("Look at the page", run, signature="browser_look", read_only=True)


class BrowserRead(Tool):
    name = "browser_read"
    observes = True
    tier = Tier.LOW
    category = "Browse websites"
    title = "Read the page"
    description = "Read the full text of the current page in Nova's browser (to answer questions about it or summarize it)."
    examples = ["read this page", "summarize this article"]

    def prepare(self, args, ctx):
        def run():
            try:
                snap = _session(ctx).read()
            except BrowserError as e:
                return ToolResult(str(e), ok=False)
            ctx.add_source(snap.get("title") or snap.get("url", ""), snap.get("url", ""))
            return ToolResult(f"PAGE: {snap.get('title')}\nURL: {snap.get('url')}\n\n{(snap.get('text') or '')[:9000]}",
                              untrusted=True)
        return ActionPlan("Read the page", run, signature="browser_read", read_only=True)


class BrowserClick(Tool):
    name = "browser_click"
    tier = Tier.LOW
    category = "Browse websites"
    title = "Click something on a page"
    description = ("Click a numbered item from browser_look. Buttons that send, post, buy, pay, delete, upload or "
                   "install always need the user's click on Yes first.")
    examples = ["click the first video", "click sign in"]
    parameters = {"type": "object", "properties": {"element": {"type": "integer"}}, "required": ["element"]}

    def prepare(self, args, ctx):
        eid, el = _element(ctx, args)
        label = el.get("label") or el.get("href") or f"item {eid}"
        tier, warn = click_tier(label if el.get("tag") != "a" else label)
        if el.get("href"):
            why = navigation_problem(el["href"], ctx.cfg["safety"].get("blocked_domains", [])) \
                if el["href"].startswith(("http:", "https:")) else None
            if why:
                raise ToolError(f"That link goes somewhere I won't open: {why}.", security=True)
        plan = ActionPlan(f"Click '{label[:70]}' on the page", _run(lambda: _session(ctx).click(eid), f"Clicked '{label[:50]}'."),
                          signature=f"browser_click|{eid}|{label}", tier=tier if tier > Tier.LOW else None)
        if warn:
            plan.warnings.append(warn)
        return plan


class BrowserType(Tool):
    name = "browser_type"
    tier = Tier.LOW
    category = "Browse websites"
    title = "Type into a box on a page"
    description = ("Type text into a numbered text/search box from browser_look. Set submit=true to press Enter "
                   "afterwards (e.g. to run a search). Never used for passwords or card numbers.")
    examples = ["type 'volcanoes' in the search box", "search the site for chemistry notes"]
    parameters = {"type": "object", "properties": {
        "element": {"type": "integer"}, "text": {"type": "string"},
        "submit": {"type": "boolean", "description": "Press Enter after typing"}},
        "required": ["element", "text"]}

    def prepare(self, args, ctx):
        eid, el = _element(ctx, args)
        text = self.arg_str(args, "text", max_len=1000)
        submit = bool(args.get("submit"))
        if el.get("secret"):
            raise ToolError("That's a password or payment box. I never type into those - please do it yourself.",
                            security=True)
        if not el.get("editable"):
            raise ToolError(f"Item [{eid}] isn't a text box.")
        if re.search(r"\b(?:\d[ -]?){13,19}\b", text):
            raise ToolError("That looks like a card number. I never type those.", security=True)
        label = el.get("label") or "the box"
        plan = ActionPlan(f"Type \"{text[:60]}\" into '{label[:40]}'" + (" and press Enter" if submit else ""),
                          _run(lambda: _session(ctx).type(eid, text, submit), f"Typed into '{label[:40]}'."),
                          signature=f"browser_type|{eid}|{text}")
        plan.details = [f"Text: {text[:300]}"]
        if not el.get("search"):
            if submit:
                plan.tier = Tier.MEDIUM
                plan.warnings.append("Pressing Enter here may submit a form.")
            plan.changes_world = True        # in a task that read web pages, this asks first
        return plan


class BrowserPress(Tool):
    name = "browser_press"
    tier = Tier.LOW
    category = "Browse websites"
    title = "Press a key on a page"
    description = "Press one key in Nova's browser: " + ", ".join(sorted(set(KEYS))) + "."
    examples = ["press enter", "press escape"]
    parameters = {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}

    def prepare(self, args, ctx):
        key = self.arg_str(args, "key", max_len=20).lower().strip()
        if key not in KEYS:
            raise ToolError("I can press: " + ", ".join(sorted(KEYS)) + ".")
        plan = ActionPlan(f"Press {key} on the page", _run(lambda: _session(ctx).press(KEYS[key]), f"Pressed {key}."),
                          signature=f"browser_press|{key}")
        if key == "enter":
            plan.changes_world = True
        return plan


class BrowserScroll(Tool):
    name = "browser_scroll"
    observes = True
    tier = Tier.LOW
    category = "Browse websites"
    title = "Scroll the page"
    description = "Scroll the page in Nova's browser: down, up, top or bottom."
    examples = ["scroll down", "go to the top of the page"]
    parameters = {"type": "object", "properties": {"direction": {"type": "string", "enum": ["down", "up", "top", "bottom"]}},
                  "required": ["direction"]}

    def prepare(self, args, ctx):
        d = self.arg_str(args, "direction", max_len=10).lower()
        if d not in ("down", "up", "top", "bottom"):
            raise ToolError("Scroll direction must be down, up, top or bottom.")
        return ActionPlan(f"Scroll {d}", _run(lambda: _session(ctx).scroll(d), f"Scrolled {d}."),
                          signature=f"browser_scroll|{d}", read_only=True)


class BrowserBack(Tool):
    name = "browser_back"
    observes = True
    tier = Tier.LOW
    category = "Browse websites"
    title = "Go back a page"
    description = "Go back to the previous page in Nova's browser."
    examples = ["go back"]

    def prepare(self, args, ctx):
        return ActionPlan("Go back a page", _run(lambda: _session(ctx).back(), "Went back."),
                          signature="browser_back", read_only=True)
