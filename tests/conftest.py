import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nova.config import DEFAULT_CONFIG  # noqa: E402
from nova import actions  # noqa: E402


@pytest.fixture
def cfg():
    return copy.deepcopy(DEFAULT_CONFIG)


@pytest.fixture
def opened(monkeypatch):
    """Capture what would be opened instead of really opening it."""
    calls = []
    monkeypatch.setattr(actions, "open_url", lambda url, c, acct: calls.append((url, acct)) or "ok")
    monkeypatch.setattr(actions, "open_app", lambda name, c: calls.append(("app", name)) or "ok")
    return calls


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make_assistant(tmp_path, cfg, clock):
    from nova.brain import Assistant

    def _make(c=None, elevated=False):
        return Assistant(c or cfg, data_path=str(tmp_path), elevated=elevated, clock=clock)
    return _make
