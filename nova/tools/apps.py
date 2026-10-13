"""Opening and switching apps."""
from __future__ import annotations
import os

from .. import actions, winctl
from ..catalog import BLOCKED_NAME_WORDS, check_app
from ..catalog import launch as catalog_launch
from ..understand import best, suggestions
from ..security import validators
from ..security.policy import Tier
from .base import ActionPlan, Context, Tool, ToolError, ToolResult


def app_candidates(cfg: dict, catalog=None) -> list[tuple[str, str, list[str]]]:
    """Your saved apps first, then everything in the Start menu."""
    out = [(k, "app", [k, *v.get("aliases", [])]) for k, v in cfg["apps"].items()]
    if catalog is not None:
        out += [(a.name, "start", [a.name]) for a in catalog.apps()]
    return out


def find_app(name: str, cfg: dict, catalog=None):
    """Returns an understand.Match (kind 'app' = saved app, 'start' = Start menu) or None."""
    n = name.strip().lower().removeprefix("the ").removesuffix(" app").strip()
    return best(n, app_candidates(cfg, catalog))


class OpenApp(Tool):
    name = "open_app"
    quick = True
    tier = Tier.LOW
    category = "Apps & windows"
    title = "Open any app"
    description = ("Open a desktop app by name: the user's saved apps or anything in their Start menu "
                   "(e.g. Photoshop, OBS, Minecraft). System tools like Command Prompt or PowerShell are blocked.")
    examples = ["open spotify", "open photoshop", "launch OBS", "start minecraft"]
    parameters = {"type": "object", "properties": {"name": {"type": "string", "description": "App name"}},
                  "required": ["name"]}

    def prepare(self, args, ctx: Context):
        name = self.arg_str(args, "name", max_len=80)
        m = find_app(name, ctx.cfg, ctx.catalog)
        if not m:
            blocked = BLOCKED_NAME_WORDS.search(name)
            if blocked:
                raise ToolError(f"I never open system or scripting tools like {name}.", security=True)
            hint = suggestions(name, app_candidates(ctx.cfg, ctx.catalog))
            raise ToolError(f"I couldn't find an app called '{name}'."
                            + (f" Did you mean {' or '.join(hint)}?" if hint else ""))
        if m.ambiguous:
            raise ToolError(f"Which one: {' or '.join(m.alternatives)}?")
        if m.kind == "start":
            app = ctx.catalog.get(m.key)
            why = check_app(app) if app else "it disappeared from the Start menu"
            if why:
                raise ToolError(f"I won't open {m.key}: {why}.", security=True)
            plan = ActionPlan(f"Open {app.name}", lambda: ToolResult(catalog_launch(app)),
                              signature=f"open_app|{app.name}")
        else:
            key = m.key
            launch = ctx.cfg["apps"][key]["launch"]
            v = validators.validate_launch_target(launch)
            if not v.allowed:
                raise ToolError(v.reason, security=True)
            plan = ActionPlan(f"Open {key}", lambda: ToolResult(actions.open_app(key, ctx.cfg)),
                              signature=f"open_app|{key}")
            is_path = len(launch) > 2 and launch[1] == ":" and launch[2] in "\\/"
            if is_path and ctx.platform == "win32":
                self._fingerprint(key, launch, ctx, plan)
        if ctx.cfg["safety"].get("confirm_before_opening_apps"):
            plan.tier = Tier.MEDIUM
        return plan

    @staticmethod
    def _fingerprint(key, launch, ctx, plan):
        if not os.path.isfile(launch):
            raise ToolError(f"I can't find {key} at its saved location. Was it uninstalled or moved?")
        sha = validators.file_sha256(launch)
        if sha is None:
            raise ToolError(f"I couldn't read {key}'s program file to check it.")
        pinned = ctx.trust.fingerprint(key)
        inner = plan.run

        def run_and_pin():
            res = inner()
            ctx.trust.pin(key, launch, sha)
            return res
        plan.run = run_and_pin
        if pinned and pinned.get("path") == launch and pinned.get("sha256") != sha:
            plan.tier = Tier.MEDIUM
            plan.warnings.append(f"{key}'s program file has changed since you last used it. That's normal after "
                                 "an update, but could also mean it was replaced.")


class SwitchToApp(Tool):
    name = "switch_to_app"
    quick = True
    tier = Tier.LOW
    category = "Apps & windows"
    title = "Switch to an open window"
    description = "Bring an already-open window to the front, matched by app or window title (e.g. 'chrome', 'spotify', 'homework.docx')."
    examples = ["switch to spotify", "go back to chrome", "show my word document"]
    parameters = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}

    def prepare(self, args, ctx):
        name = self.arg_str(args, "name", max_len=80).lower()
        wins = winctl.list_windows()
        if not wins:
            raise ToolError("I couldn't see any open windows (this only works on Windows).")
        exe_guess = name.replace(" ", "") + ".exe"
        match = next((w for w in wins if w.process == exe_guess), None) \
            or next((w for w in wins if name in w.title.lower()), None) \
            or next((w for w in wins if name.replace(" ", "") in w.process), None)
        if not match:
            raise ToolError(f"I don't see an open window for '{name}'. Open windows: "
                            + "; ".join(w.title[:40] for w in wins[:12]))
        return ActionPlan(f"Switch to '{match.title[:60]}'",
                          lambda: ToolResult(f"Switched to {match.title[:60]}." if winctl.focus(match.handle)
                                             else f"Windows didn't let me switch to {match.title[:60]}. Try clicking it."),
                          signature=f"switch|{match.handle}")


class ListWindows(Tool):
    name = "list_open_windows"
    observes = True
    tier = Tier.LOW
    category = "Apps & windows"
    title = "See which windows are open"
    description = "List the titles of open windows, to decide what to switch to."
    examples = ["what windows are open"]

    def prepare(self, args, ctx):
        def run():
            wins = winctl.list_windows()
            if not wins:
                return ToolResult("No open windows found (only works on Windows).")
            # Window titles can contain web page titles, so treat them as untrusted text.
            return ToolResult("Open windows:\n" + "\n".join(f"- {w.title[:80]} ({w.process})" for w in wins[:30]),
                              untrusted=True)
        return ActionPlan("List open windows", run, signature="list_windows")
