import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nova.config import DEFAULT_CONFIG  # noqa: E402
from nova import actions  # noqa: E402
from nova.agent.llm import LLMReply, ToolCall  # noqa: E402
from nova.brain import ConfirmAnswer  # noqa: E402


class _NoLaunch:
    """Stands in for the subprocess module inside Nova during tests: records instead of starting programs."""

    def __init__(self):
        self.calls = []

    def Popen(self, args, **kw):          # noqa: N802
        self.calls.append(args)

    def run(self, args, **kw):
        self.calls.append(args)


@pytest.fixture(autouse=True)
def no_real_side_effects(monkeypatch):
    """Tests must never open apps, Settings pages, folders or press keys on the PC running them
    (build.bat runs these tests on your own computer)."""
    import nova.actions
    import nova.agent.llm
    import nova.catalog
    monkeypatch.setattr(nova.agent.llm, "start_ollama", lambda: False)
    import nova.tools.files
    import nova.tools.search
    import nova.winctl
    fake = _NoLaunch()
    for mod in (nova.actions, nova.catalog, nova.tools.files):
        monkeypatch.setattr(mod, "subprocess", fake)
    monkeypatch.setattr(os, "startfile", lambda *a, **k: fake.calls.append(a), raising=False)
    monkeypatch.setattr(nova.tools.search, "press_media", lambda *a, **k: None)
    monkeypatch.setattr(nova.winctl, "focus", lambda h: True)
    import nova.desktop
    monkeypatch.setattr(nova.desktop, "_send", lambda events: None)
    return fake


@pytest.fixture(autouse=True)
def no_real_chrome(monkeypatch, tmp_path):
    """Tests must never read the real Chrome profiles on the PC running them."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))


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


@pytest.fixture(autouse=True)
def fake_recycle(monkeypatch):
    """Send to a fake recycle bin (a list) instead of the real one."""
    import shutil
    from nova.tools import files
    binned = []

    def recycle(p):
        binned.append(p)
        if os.path.isdir(p):
            shutil.rmtree(p)
        else:
            os.remove(p)
    monkeypatch.setattr(files, "recycle", recycle)
    return binned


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


class FakeChannel:
    def __init__(self, answers=(), asks=()):
        self.messages, self.progress_msgs, self.confirms, self.questions = [], [], [], []
        self.answers, self.asks = list(answers), list(asks)

    def say(self, text, kind="reply", sources=None):
        self.messages.append((kind, text, sources or []))

    def progress(self, text, speak=True):
        self.progress_msgs.append(text)

    def confirm(self, req):
        self.confirms.append(req)
        return self.answers.pop(0) if self.answers else ConfirmAnswer(False, "timeout")

    def ask(self, q):
        self.questions.append(q)
        return self.asks.pop(0) if self.asks else None

    @property
    def last(self):
        return self.messages[-1][1] if self.messages else ""

    @property
    def text(self):
        return "\n".join(m[1] for m in self.messages)


def yes(via="button"):
    return ConfirmAnswer(True, via)


def no():
    return ConfirmAnswer(False, "button")


class FakeLLM:
    """Plays back scripted replies; records what it was sent."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def status(self):
        return True, "fake AI ready"

    def chat(self, messages, tools):
        self.calls.append([dict(m) for m in messages])
        if not self.script:
            return LLMReply(text="Done.")
        item = self.script.pop(0)
        if isinstance(item, str):
            return LLMReply(text=item)
        if isinstance(item, tuple):
            item = [item]
        return LLMReply(tool_calls=[ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(item)])


def call(_tool, **args):
    return (_tool, args)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    for f in ("Downloads", "Documents", "Desktop", "Pictures", "Music", "Videos"):
        (h / f).mkdir(parents=True)
    return h


@pytest.fixture
def make_assistant(tmp_path, cfg, clock, home):
    from nova.brain import Assistant

    class NoFetch:
        def get(self, *a, **k):
            from nova.security.net import FetchError
            raise FetchError("offline in tests")

        def page(self, *a, **k):
            return self.get()

    def _make(c=None, elevated=False, llm=None, fetcher=None, platform="linux", approve=True, catalog=None):
        """approve=False leaves the test's config changes un-approved (to test quarantine)."""
        from nova.security import TrustStore
        c = c or cfg
        c["ai"]["enabled"] = False      # tests never talk to a real Ollama; FakeLLM is injected instead
        folders = {k: str(home / k.capitalize()) for k in
                   ("downloads", "documents", "desktop", "pictures", "music", "videos")}
        data = tmp_path / "data"
        data.mkdir(exist_ok=True)
        if not os.path.exists(data / "trust.json"):
            base = copy.deepcopy(DEFAULT_CONFIG)
            base["ai"]["enabled"] = False
            TrustStore(str(data), DEFAULT_CONFIG).approve(base)
        if approve:
            TrustStore(str(data), DEFAULT_CONFIG).approve(c)
        return Assistant(c, data_path=str(data), elevated=elevated, clock=clock, llm=llm,
                         fetcher=fetcher or NoFetch(), platform=platform, folders=folders, catalog=catalog)
    return _make


def run(a, text, answers=(), asks=(), source="text"):
    ch = FakeChannel(answers, asks)
    a.run(text, ch, source=source)
    return ch
