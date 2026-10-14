"""Timers, reminders, alarms and memory.

Reminders only show and say their text - they never run commands later. Setting one from a task that has
read a web page asks you first (a page can't plant "reminders" that look like they came from you), and
memories can only come straight from you.
"""
from __future__ import annotations
import datetime as dt
import re

from .. import reminders as R
from ..security.policy import Tier
from .base import ActionPlan, Context, Tool, ToolError, ToolResult


def _store(ctx: Context):
    if getattr(ctx, "reminders", None) is None:
        raise ToolError("Reminders aren't available.")
    return ctx.reminders


def _memory(ctx: Context):
    if getattr(ctx, "memory", None) is None:
        raise ToolError("Memory isn't available.")
    return ctx.memory


def _tainted(ctx: Context) -> bool:
    return bool(ctx.task is not None and getattr(ctx.task, "tainted", False))


def _guard_plan(plan: ActionPlan, ctx: Context, what: str) -> ActionPlan:
    if _tainted(ctx):
        plan.tier = Tier.MEDIUM
        plan.warnings.append(f"This {what} comes from a task that read a web page or your screen - check the "
                             "text is really something you want.")
    return plan


class SetTimer(Tool):
    name = "set_timer"
    quick = True
    tier = Tier.LOW
    category = "Timers, reminders & memory"
    title = "Timer"
    description = "Start a countdown timer, e.g. duration '10 minutes', optional label 'pizza'."
    examples = ["set a timer for 10 minutes", "pizza timer for 12 minutes", "timer 90 seconds"]
    parameters = {"type": "object", "properties": {
        "duration": {"type": "string", "description": "e.g. '10 minutes', '1 hour 30 minutes'"},
        "label": {"type": "string"}}, "required": ["duration"]}

    def prepare(self, args, ctx):
        store = _store(ctx)
        d = R.parse_duration(self.arg_str(args, "duration", max_len=60).lower())
        if not d:
            raise ToolError("How long should the timer be? For example: 'a timer for 10 minutes'.")
        secs = d[0]
        if secs < 1 or secs > 24 * 3600:
            raise ToolError("Timers can be from 1 second to 24 hours.")
        label = R.clean_text(self.arg_str(args, "label", required=False, max_len=60) or "")
        label = re.sub(r"\btimer\b", "", label, flags=re.I).strip()

        def run():
            r = store.add("timer", store.clock() + secs, label.capitalize(), duration=secs)
            what = f"{label} timer" if label else "Timer"
            return ToolResult(f"{what.capitalize()} set for {R.friendly_duration(secs)}.", speak=None)
        return _guard_plan(ActionPlan(f"Timer: {R.friendly_duration(secs)}", run, signature=f"timer|{secs}|{label}"),
                           ctx, "timer")


class SetReminder(Tool):
    name = "set_reminder"
    quick = True
    tier = Tier.LOW
    category = "Timers, reminders & memory"
    title = "Reminder"
    description = ("Remind the user of something at a time: when like 'in 20 minutes', 'tomorrow at 8', "
                   "'friday at 3 pm', 'every day at 7'; text is what to remind them of.")
    examples = ["remind me to take the pizza out in 20 minutes", "remind me about my test tomorrow at 8",
                "remind me to stretch every day at 4 pm"]
    parameters = {"type": "object", "properties": {
        "when": {"type": "string"}, "text": {"type": "string"}}, "required": ["when", "text"]}

    def prepare(self, args, ctx):
        store = _store(ctx)
        when_text = self.arg_str(args, "when", max_len=80)
        text = R.clean_text(self.arg_str(args, "text", max_len=200))
        got = R.parse_when(when_text)
        if not got:
            raise ToolError("When should I remind you? For example: 'in 20 minutes', 'tomorrow at 8', or "
                            "'friday at 3 pm'.")
        when, repeat, _ = got
        if when > dt.datetime.now() + dt.timedelta(days=366):
            raise ToolError("That's more than a year away - pick a closer time.")
        if not text:
            raise ToolError("What should I remind you about?")
        nice = ("every weekday " if repeat == "weekdays" else "every day " if repeat == "daily" else "") + \
            R.friendly_time(when).replace("tomorrow ", "" if repeat else "tomorrow ")
        if repeat:
            nice = nice.replace(" on ", " ")

        def run():
            store.add("reminder", when.timestamp(), text, repeat)
            return ToolResult(f"Okay, I'll remind you {nice}: {text}.")
        return _guard_plan(ActionPlan(f"Reminder {nice}: {text}", run, signature=f"reminder|{when}|{text}"),
                           ctx, "reminder")


class SetAlarm(Tool):
    name = "set_alarm"
    quick = True
    tier = Tier.LOW
    category = "Timers, reminders & memory"
    title = "Alarm"
    description = ("Set an alarm that rings until dismissed: time like '7 am', 'tomorrow at 6:30'; repeat '' or "
                   "'daily' or 'weekdays'. (The PC must be on and Nova running or in the tray.)")
    examples = ["wake me up at 7", "set an alarm for 6:30 am", "alarm every weekday at 7"]
    parameters = {"type": "object", "properties": {
        "time": {"type": "string"}, "repeat": {"type": "string", "enum": ["", "daily", "weekdays"]},
        "label": {"type": "string"}}, "required": ["time"]}

    def prepare(self, args, ctx):
        store = _store(ctx)
        t = self.arg_str(args, "time", max_len=60)
        repeat = (args.get("repeat") or "").strip().lower() or None
        if repeat and repeat not in ("daily", "weekdays"):
            repeat = None
        got = R.parse_when(t if re.search(r"\b(at|in|tomorrow|tonight|every|on)\b", t) else "at " + t)
        if not got:
            raise ToolError("What time should the alarm go off? For example: 'an alarm for 7 am'.")
        when, rep2, _ = got
        repeat = repeat or rep2
        label = R.clean_text(self.arg_str(args, "label", required=False, max_len=60) or "")
        nice = R.friendly_time(when)
        if repeat:
            nice = ("every weekday " if repeat == "weekdays" else "every day ") + \
                re.sub(r"^(tomorrow |on \w+ )", "", nice)

        def run():
            store.add("alarm", when.timestamp(), label, repeat)
            return ToolResult(f"Alarm set {nice}.")
        return _guard_plan(ActionPlan(f"Alarm {nice}", run, signature=f"alarm|{when}|{repeat}"), ctx, "alarm")


class ListReminders(Tool):
    name = "list_reminders"
    quick = True
    tier = Tier.SAFE
    category = "Timers, reminders & memory"
    title = "What's coming up"
    description = "List the user's timers (with time left), reminders and alarms."
    examples = ["how long is left on my timer", "what reminders do i have", "what alarms do i have"]
    parameters = {"type": "object", "properties": {"kind": {"type": "string", "enum": ["", "timer", "reminder",
                                                                                         "alarm"]}}}

    def prepare(self, args, ctx):
        store = _store(ctx)
        kind = (args.get("kind") or "").strip().lower() or None
        if kind not in (None, "timer", "reminder", "alarm"):
            kind = None

        def run():
            items = store.active(kind)
            what = {"timer": "timers", "reminder": "reminders", "alarm": "alarms"}.get(kind or "", "timers, "
                                                                                        "reminders or alarms")
            if not items:
                return ToolResult(f"You don't have any {what} right now.")
            now = store.clock()
            lines = []
            for r in items[:12]:
                if r.kind == "timer":
                    lines.append(f"⏱ {r.label}: {R.friendly_duration(r.due - now)} left")
                else:
                    when = R.friendly_time(dt.datetime.fromtimestamp(r.due))
                    rep = {"daily": " (every day)", "weekdays": " (weekdays)"}.get(r.repeat or "", "")
                    lines.append(f"{'⏰' if r.kind == 'alarm' else '🔔'} {r.label} - {when}{rep}")
            if len(items) == 1:
                r = items[0]
                if r.kind == "timer":
                    text = f"Your {r.label.lower() if r.text else 'timer'} has {R.friendly_duration(r.due - now)} left."
                else:
                    text = lines[0].split(" ", 1)[1]
                return ToolResult(text)
            return ToolResult("Coming up:\n" + "\n".join(lines),
                              speak=f"You have {len(items)}. The next is {lines[0].split(' ', 1)[1]}.")
        return ActionPlan("List timers and reminders", run, read_only=True)


class CancelReminder(Tool):
    name = "cancel_reminder"
    quick = True
    tier = Tier.LOW
    category = "Timers, reminders & memory"
    title = "Cancel a timer, reminder or alarm"
    description = "Cancel timers/reminders/alarms matching words like 'pizza', 'timer', 'the 7 am alarm', or 'all'."
    examples = ["cancel my timer", "cancel the pizza reminder", "cancel all alarms"]
    parameters = {"type": "object", "properties": {
        "which": {"type": "string"}, "kind": {"type": "string", "enum": ["", "timer", "reminder", "alarm"]}},
        "required": ["which"]}

    def prepare(self, args, ctx):
        store = _store(ctx)
        which = self.arg_str(args, "which", max_len=80).lower()
        kind = (args.get("kind") or "").strip().lower() or None
        if kind not in (None, "timer", "reminder", "alarm"):
            kind = None
        every = bool(re.search(r"\b(all|every|everything)\b", which))
        hits = store.find(which, kind)
        if not hits:
            raise ToolError("I couldn't find that one. Say 'what reminders do I have' to see them.")
        if len(hits) > 1 and not every:
            if not re.sub(r"\b(the|my|a|timers?|reminders?|alarms?)\b", "", which).strip():
                names = "; ".join(r.label for r in hits[:5])
                raise ToolError(f"You have {len(hits)} of those ({names}). Which one? Or say 'cancel all'.")
            hits = hits[:1]

        def run():
            for r in hits:
                store.cancel(r.id)
            if len(hits) == 1:
                return ToolResult(f"Cancelled: {hits[0].label}.")
            return ToolResult(f"Cancelled {len(hits)}.")
        plan = ActionPlan(f"Cancel {', '.join(r.label for r in hits[:3])}{'…' if len(hits) > 3 else ''}", run,
                          signature=f"cancel|{which}")
        if len(hits) > 3:
            plan.tier = Tier.MEDIUM
        return plan


class Remember(Tool):
    name = "remember"
    quick = True
    tier = Tier.LOW
    category = "Timers, reminders & memory"
    title = "Remember something"
    description = ("Save a fact the user explicitly asked you to remember about them (only when they asked). Write "
                   "it in their words, e.g. 'my math test is on Friday'.")
    examples = ["remember that my math test is on friday", "remember i like lofi when i study", "call me Khub"]
    parameters = {"type": "object", "properties": {"fact": {"type": "string"}}, "required": ["fact"]}

    def prepare(self, args, ctx):
        mem = _memory(ctx)
        fact = self.arg_str(args, "fact", max_len=240)
        kind = "name" if args.get("_kind") == "name" else "fact"
        if _tainted(ctx):
            raise ToolError("I only remember things you tell me directly - not things from a web page or your "
                            "screen.", security=True)
        why = mem.problem(mem.clean(fact))
        if why:
            raise ToolError(why)

        def run():
            m, err = mem.add(fact, kind)
            if err:
                return ToolResult(err, ok=False)
            if kind == "name":
                return ToolResult(f"Nice to meet you, {m.text}. I'll call you that from now on.")
            return ToolResult("Got it, I'll remember that.")
        return ActionPlan("Remember: " + fact[:80], run, signature=f"remember|{fact[:60]}")


class Recall(Tool):
    name = "recall"
    quick = True
    tier = Tier.SAFE
    category = "Timers, reminders & memory"
    title = "What Nova remembers"
    description = "Look up what the user asked you to remember (query words, or empty for everything)."
    examples = ["what do you remember about me", "when is my math test", "what's my sister's name"]
    parameters = {"type": "object", "properties": {"query": {"type": "string"}}}

    def prepare(self, args, ctx):
        mem = _memory(ctx)
        q = self.arg_str(args, "query", required=False, max_len=200) or ""

        def run():
            if not q or re.fullmatch(r"(everything|all|anything|me|about me)", q.strip().lower()):
                items = mem.all()
                if not items:
                    return ToolResult("You haven't asked me to remember anything yet. Try: \"remember that my "
                                      "math test is on Friday\".")
                lines = [f"• {m.text}  ({m.when()})" for m in items[:15]]
                more = f"\n…and {len(items) - 15} more in Settings → Memory." if len(items) > 15 else ""
                return ToolResult("Here's what you've told me:\n" + "\n".join(lines) + more,
                                  speak=f"You've told me {len(items)} thing{'s' if len(items) != 1 else ''}. "
                                        "They're on screen.")
            hits = [m for m, s in mem.search(q, k=5) if s >= 0.5]
            if not hits:
                return ToolResult("I don't remember anything about that.", ok=False)
            if len(hits) == 1:
                return ToolResult(f"You told me on {hits[0].when()}: “{hits[0].text}”.")
            return ToolResult("You told me:\n" + "\n".join(f"• {m.text}  ({m.when()})" for m in hits))
        return ActionPlan("Look in memory", run, read_only=True)


class Forget(Tool):
    name = "forget_memory"
    quick = True
    tier = Tier.LOW
    category = "Timers, reminders & memory"
    title = "Forget something"
    description = "Delete a remembered fact matching the words given, or 'everything'."
    examples = ["forget that my test is on friday", "forget everything you know about me"]
    parameters = {"type": "object", "properties": {"what": {"type": "string"}}, "required": ["what"]}
    for_agent = False

    def prepare(self, args, ctx):
        mem = _memory(ctx)
        what = self.arg_str(args, "what", max_len=200)
        if re.fullmatch(r"(everything|all|it all)(?: (?:you know )?about me)?", what.strip().lower()):
            n = len(mem.items)
            if not n:
                raise ToolError("There's nothing to forget.")

            def run_all():
                mem.clear()
                return ToolResult(f"Done - I've forgotten all {n} things you told me.")
            plan = ActionPlan(f"Forget all {n} things you told me", run_all, tier=Tier.MEDIUM)
            return plan
        hits = [m for m, s in mem.search(what, k=3) if s >= 0.5]
        if not hits:
            raise ToolError("I don't have anything like that remembered.")

        def run():
            mem.remove(hits[0].id)
            return ToolResult(f"Forgotten: “{hits[0].text}”.")
        return ActionPlan(f"Forget “{hits[0].text}”", run)
