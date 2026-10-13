"""Using the buttons and boxes inside desktop apps (see desktop.py for how and the hard limits).

Risk levels:
  * Looking at an app:                                         LOW (not rate limited)
  * Clicking ordinary buttons, tabs, list items:               LOW
  * Buttons named Send / Post / Buy / Delete / Install ...:    HIGH - your CLICK on Yes
  * Buttons named Submit / Confirm / Share / Sign out ...:     MEDIUM - asks you
  * Typing into a search box (with Enter):                     LOW
  * Typing elsewhere:                                          LOW, MEDIUM if the task read web content
  * Pressing Enter outside a search box:                       MEDIUM (it may submit something)
  * Pressing Enter / submitting in a chat or email app:        HIGH (it would send a message as you)
"""
from __future__ import annotations

from ..desktop import ALLOWED_KEYS, DesktopError, describe, is_messaging
from ..security.policy import Tier
from .base import ActionPlan, Context, Tool, ToolError, ToolResult
from .browse import click_tier


def _session(ctx: Context):
    if ctx.desktop is None:
        raise ToolError("App control isn't available.")
    return ctx.desktop


def _element(ctx, args):
    try:
        eid = int(str(args.get("element")).strip().strip("[]#"))
    except (TypeError, ValueError):
        raise ToolError("Give the item's number from app_look, e.g. 4.")
    el = _session(ctx).element(eid)
    if el is None:
        raise ToolError(f"There's no item [{eid}] right now. Call app_look first.")
    return eid, el


def _app_label(ctx) -> str:
    t = _session(ctx).target
    return t.title[:40] if t else "the app"


class AppLook(Tool):
    name = "app_look"
    observes = True
    tier = Tier.LOW
    category = "Use apps"
    title = "See inside an app"
    description = ("List the numbered buttons, boxes, tabs and list items in an open app's window (or the app in "
                   "front if no name is given). Use before app_click/app_type, and again after to check. "
                   "Open the app first with open_app if needed.")
    examples = ["look at spotify", "what can I press in discord"]
    parameters = {"type": "object", "properties": {"app": {"type": "string", "description": "App or window name"}}}

    def prepare(self, args, ctx):
        name = self.arg_str(args, "app", required=False, max_len=80)

        def run():
            try:
                snap = _session(ctx).look(name)
            except DesktopError as e:
                return ToolResult(str(e), ok=False)
            return ToolResult(describe(snap), untrusted=True, speak=f"Looking at {snap['title'][:40]}.")
        return ActionPlan(f"Look at {name or 'the app in front'}", run, signature=f"app_look|{name}", read_only=True)


class AppClick(Tool):
    name = "app_click"
    tier = Tier.LOW
    category = "Use apps"
    title = "Press a button in an app"
    description = ("Click a numbered item from app_look. Buttons that send, post, buy, delete or install always "
                   "need the user's click on Yes first.")
    examples = ["click play in spotify", "open the second chat"]
    parameters = {"type": "object", "properties": {"element": {"type": "integer"}}, "required": ["element"]}

    def prepare(self, args, ctx):
        eid, el = _element(ctx, args)
        label = el.get("label") or f"item {eid}"
        tier, warn = click_tier(label)

        def run():
            try:
                _session(ctx).click(eid)
            except DesktopError as e:
                return ToolResult(str(e), ok=False)
            return ToolResult(f"Clicked '{label[:50]}' in {_app_label(ctx)}. Use app_look to see the result.")
        plan = ActionPlan(f"Click '{label[:60]}' in {_app_label(ctx)}", run, signature=f"app_click|{eid}|{label}",
                          tier=tier if tier > Tier.LOW else None)
        if warn:
            plan.warnings.append(warn)
        return plan


class AppType(Tool):
    name = "app_type"
    tier = Tier.LOW
    category = "Use apps"
    title = "Type into an app"
    description = ("Type text into a numbered box from app_look (or into whatever box is selected if no number). "
                   "submit=true presses Enter afterwards. In chat/email apps, Enter would SEND, so it needs the "
                   "user's click. Never used for passwords.")
    examples = ["search for lofi in spotify", "type my essay title into word"]
    parameters = {"type": "object", "properties": {
        "element": {"type": "integer", "description": "Box number from app_look (optional)"},
        "text": {"type": "string"}, "submit": {"type": "boolean"}}, "required": ["text"]}

    def prepare(self, args, ctx):
        text = self.arg_str(args, "text", max_len=2000)
        submit = bool(args.get("submit"))
        sess = _session(ctx)
        eid, el = (None, {})
        if args.get("element") not in (None, ""):
            eid, el = _element(ctx, args)
            if el.get("secret"):
                raise ToolError("That's a password box. I never type into those.", security=True)
            if not el.get("editable"):
                raise ToolError(f"Item [{eid}] isn't a text box.")
        elif sess.target is None:
            raise ToolError("Call app_look first so I know which app to type into.")

        def run():
            try:
                sess.type(eid, text, submit)
            except DesktopError as e:
                return ToolResult(str(e), ok=False)
            return ToolResult(f"Typed into {_app_label(ctx)}" + (" and pressed Enter." if submit else "."))
        where = f"'{el.get('label')[:40]}'" if el.get("label") else _app_label(ctx)
        plan = ActionPlan(f"Type \"{text[:60]}\" into {where}" + (" and press Enter" if submit else ""), run,
                          signature=f"app_type|{eid}|{text}", details=[f"Text: {text[:300]}"])
        searchy = bool(el.get("search"))
        if not searchy:
            plan.changes_world = True
        if submit and sess.target is not None and is_messaging(sess.target):
            plan.tier = Tier.HIGH
            plan.warnings.append(f"Pressing Enter in {sess.target.title[:40]} would SEND this as a message.")
        elif submit and not searchy:
            plan.tier = Tier.MEDIUM
            plan.warnings.append("Pressing Enter here may submit something.")
        return plan


class AppPress(Tool):
    name = "app_press"
    tier = Tier.LOW
    category = "Use apps"
    title = "Press keys in an app"
    description = ("Press a key or shortcut in the app last looked at. Allowed: " + ", ".join(sorted(ALLOWED_KEYS))
                   + ". Useful: ctrl+f / ctrl+k / ctrl+l to jump to a search or address box.")
    examples = ["press ctrl+f", "press escape", "press the down arrow"]
    parameters = {"type": "object", "properties": {"keys": {"type": "string", "description": "e.g. enter, ctrl+f"}},
                  "required": ["keys"]}

    def prepare(self, args, ctx):
        combo = self.arg_str(args, "keys", max_len=30).lower().replace(" ", "").replace("control", "ctrl") \
            .replace("esc", "escape").replace("escapeape", "escape").replace("return", "enter") \
            .replace("arrow", "").replace("pgdn", "pagedown").replace("pgup", "pageup")
        if combo not in ALLOWED_KEYS:
            raise ToolError("I can only press: " + ", ".join(sorted(ALLOWED_KEYS)) + ".")
        sess = _session(ctx)
        if sess.target is None:
            raise ToolError("Call app_look first so I know which app to use.")

        def run():
            try:
                sess.press(combo)
            except DesktopError as e:
                return ToolResult(str(e), ok=False)
            return ToolResult(f"Pressed {combo} in {_app_label(ctx)}.")
        plan = ActionPlan(f"Press {combo} in {_app_label(ctx)}", run, signature=f"app_press|{combo}")
        if combo == "enter":
            if is_messaging(sess.target):
                plan.tier = Tier.HIGH
                plan.warnings.append(f"Enter in {sess.target.title[:40]} would SEND a message.")
            elif not sess.last_typed_search:
                plan.tier = Tier.MEDIUM
                plan.warnings.append("Enter may submit or open something.")
            plan.changes_world = True
        if combo in ("ctrl+v",):
            plan.changes_world = True
        return plan
