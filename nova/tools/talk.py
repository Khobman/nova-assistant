"""Talking to you during a task: progress updates and questions."""
from __future__ import annotations

from ..security.policy import Tier
from .base import ActionPlan, Tool, ToolError, ToolResult


class TellUser(Tool):
    name = "tell_user"
    observes = True
    tier = Tier.SAFE
    category = "Talking with you"
    title = "Keep you updated"
    description = "Send the user a short progress update (one sentence) during a multi-step task."
    examples = []
    in_help = False
    parameters = {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}

    def prepare(self, args, ctx):
        msg = self.arg_str(args, "message", max_len=300)

        def run():
            if ctx.channel:
                ctx.channel.progress(msg)
            return ToolResult("(told the user)")
        return ActionPlan("Update", run, signature=f"tell|{msg}")


class AskUser(Tool):
    name = "ask_user"
    tier = Tier.SAFE
    category = "Talking with you"
    title = "Ask you a question"
    description = ("Ask the user a question when you need a choice or missing detail (e.g. which folder). "
                   "Returns their answer. Never use this to ask for passwords.")
    examples = []
    in_help = False
    parameters = {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}

    def prepare(self, args, ctx):
        q = self.arg_str(args, "question", max_len=300)
        if any(w in q.lower() for w in ("password", "passcode", "credit card", "card number", "security code", "2fa", "one-time code")):
            raise ToolError("I'm not allowed to ask for passwords, codes or card details.", security=True)

        def run():
            ans = ctx.channel.ask(q) if ctx.channel else None
            if ans is None:
                return ToolResult("The user didn't answer. Stop and summarize what you did so far.", ok=False)
            return ToolResult(f"User answered: {ans[:300]}")
        return ActionPlan("Ask", run, signature=f"ask|{q}")
