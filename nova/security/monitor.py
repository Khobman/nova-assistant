"""Watches behaviour over time: rate limits, repeat spam, and anomaly auto-pause.

- Overall cap: N real actions per minute (hard max 30, whatever the config says).
- Repeat guard: the exact same action 3+ times in 10 seconds is refused
  (catches stuck loops and someone holding a key / replaying audio).
- Anomaly auto-pause: 3 blocked requests within a minute flips the kill switch,
  because that pattern means something is probing for a way around the rules.
"""
from __future__ import annotations
import time
from collections import deque

HARD_MAX_PER_MINUTE = 30
REPEAT_WINDOW, REPEAT_LIMIT = 10.0, 3
BLOCK_WINDOW, BLOCK_LIMIT = 60.0, 3


class ActivityMonitor:
    def __init__(self, per_minute: int, clock=time.monotonic):
        self.per_minute = max(1, min(int(per_minute), HARD_MAX_PER_MINUTE))
        self.clock = clock
        self._actions: deque[tuple[float, str]] = deque()
        self._blocks: deque[float] = deque()

    def _trim(self, now: float) -> None:
        while self._actions and now - self._actions[0][0] > 60:
            self._actions.popleft()
        while self._blocks and now - self._blocks[0] > BLOCK_WINDOW:
            self._blocks.popleft()

    def check(self, signature: str) -> str | None:
        """Return a refusal message, or None if the action may proceed."""
        now = self.clock()
        self._trim(now)
        if len(self._actions) >= self.per_minute:
            return "That's a lot of actions very fast, so I'm slowing down for a minute."
        repeats = sum(1 for t, s in self._actions if s == signature and now - t <= REPEAT_WINDOW)
        if repeats >= REPEAT_LIMIT:
            return "You've asked for that exact thing several times in a row, so I'm holding off for a few seconds."
        return None

    def record_action(self, signature: str) -> None:
        self._actions.append((self.clock(), signature))

    def record_block(self) -> bool:
        """Record a blocked request. Returns True if Nova should auto-pause."""
        now = self.clock()
        self._trim(now)
        self._blocks.append(now)
        if len(self._blocks) >= BLOCK_LIMIT:
            self._blocks.clear()
            return True
        return False
