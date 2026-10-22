"""App control (with a fake UI Automation) and the speech pipeline (with fake audio/models)."""
import hashlib
import math

import numpy as np
import pytest

from nova import desktop as dk
from nova.desktop import DesktopError, DesktopSession, Target, window_problem
from nova.voice import models
from nova.voice.handsfree import HandsFree
from nova.voice.segmenter import RATE, Segmenter
from nova.voice.stt import build_prompt, clean_transcript

from conftest import FakeChannel, FakeLLM, call, no, run, yes


# ================================================================ fake UI Automation
class Rect:
    def __init__(self, w=100, h=30):
        self.w, self.h = w, h

    def width(self):
        return self.w

    def height(self):
        return self.h


class Ctl:
    def __init__(self, ctype, name, aid="", password=False, value=True):
        self.ControlTypeName, self.Name, self.AutomationId = ctype, name, aid
        self.ClassName, self.IsOffscreen, self.IsEnabled = "", False, True
        self.BoundingRectangle, self.IsPassword = Rect(), password
        self.log = []
        self._value = value

    def GetInvokePattern(self):
        ctl = self

        class P:
            def Invoke(self):
                ctl.log.append("invoke")
        return P() if self.ControlTypeName == "ButtonControl" else None

    def GetTogglePattern(self):
        return None

    def GetSelectionItemPattern(self):
        return None

    def GetExpandCollapsePattern(self):
        return None

    def GetValuePattern(self):
        ctl = self
        if not self._value:
            return None

        class V:
            IsReadOnly = False

            def SetValue(self, t):
                ctl.log.append(("value", t))
        return V()

    def SetFocus(self):
        self.log.append("focus")

    def Click(self, simulateMove=False):
        self.log.append("click")


class Win:
    def __init__(self, handle, title, process):
        self.handle, self.title, self.process = handle, title, process


class FakeAuto:
    def __init__(self, tree):
        self.tree = tree

    def SetGlobalSearchTimeout(self, s):
        pass

    def ControlFromHandle(self, h):
        root = Ctl("WindowControl", "root")
        root.handle = h
        return root

    def WalkControl(self, root, includeTop=False, maxDepth=30):
        for c in self.tree.get(root.handle, []):
            yield c, 1

    def GetFocusedControl(self):
        return None


SPOTIFY = [Ctl("EditControl", "What do you want to play?", "search-input"), Ctl("ButtonControl", "Play"),
           Ctl("ButtonControl", "Home")]
DISCORD = [Ctl("EditControl", "Message #general", "textbox"), Ctl("ButtonControl", "Send message")]
WINDOWS = [Win(1, "Spotify Premium", "spotify.exe"), Win(2, "#general | Discord", "discord.exe"),
           Win(3, "Command Prompt", "cmd.exe"), Win(4, "Downloads - File Explorer", "explorer.exe"),
           Win(5, "main.py - Visual Studio Code", "code.exe"), Win(6, "KeePassXC", "keepassxc.exe")]


@pytest.fixture
def desk(make_assistant):
    a = make_assistant()
    a.desktop = DesktopSession(finder=lambda: WINDOWS, auto_module=FakeAuto({1: SPOTIFY, 2: DISCORD}), own_pid=-1)
    return a


def tool(a, name, args, answers=()):
    from nova.brain import Task
    ch = FakeChannel(answers)
    return a.execute_tool(name, args, Task(from_agent=True), ch), ch


def test_look_and_search_in_spotify(desk):
    r, _ = tool(desk, "app_look", {"app": "spotify"})
    assert r.ok and "[1] search box: What do you want to play?" in r.text and r.untrusted
    r, ch = tool(desk, "app_type", {"element": 1, "text": "lofi beats", "submit": True})
    assert r.ok and not ch.confirms                                       # search box: no question
    assert ("value", "lofi beats") in SPOTIFY[0].log
    r, ch = tool(desk, "app_click", {"element": 2})
    assert r.ok and "invoke" in SPOTIFY[1].log


@pytest.mark.parametrize("app", ["command prompt", "file explorer", "visual studio code", "keepassxc"])
def test_dangerous_apps_are_off_limits(desk, app):
    r, _ = tool(desk, "app_look", {"app": app})
    assert not r.ok and "never control" in r.text


def test_sending_a_message_needs_a_click(desk):
    tool(desk, "app_look", {"app": "discord"})
    r, ch = tool(desk, "app_type", {"element": 1, "text": "hi", "submit": True}, [yes("typed")])
    assert ch.confirms[0].tier.name == "HIGH" and not r.ok and DISCORD[0].log == []
    r, ch = tool(desk, "app_click", {"element": 2}, [yes("voice")])
    assert ch.confirms[0].tier.name == "HIGH" and not r.ok and "invoke" not in DISCORD[1].log
    r, ch = tool(desk, "app_press", {"keys": "enter"}, [no()])
    assert ch.confirms[0].tier.name == "HIGH"


def test_typing_without_sending_is_fine_but_asks_after_web_content(desk):
    from nova.brain import Task
    tool(desk, "app_look", {"app": "discord"})
    r, ch = tool(desk, "app_type", {"element": 1, "text": "draft"})
    assert r.ok and not ch.confirms
    ch = FakeChannel([no()])
    r = desk.execute_tool("app_type", {"element": 1, "text": "x"}, Task(from_agent=True, tainted=True), ch)
    assert ch.confirms and ch.confirms[0].tier.name == "MEDIUM"


@pytest.mark.parametrize("keys", ["win+r", "alt+f4", "ctrl+alt+delete", "ctrl+shift+escape", "alt+tab", "delete"])
def test_unsafe_keys_refused(desk, keys):
    tool(desk, "app_look", {"app": "spotify"})
    r, _ = tool(desk, "app_press", {"keys": keys})
    assert not r.ok


def test_password_boxes_refused(make_assistant):
    a = make_assistant()
    pw = [Ctl("EditControl", "Password", password=True)]
    a.desktop = DesktopSession(finder=lambda: [Win(9, "Login", "game.exe")], auto_module=FakeAuto({9: pw}), own_pid=-1)
    tool(a, "app_look", {"app": "login"})
    r, _ = tool(a, "app_type", {"element": 1, "text": "secret"})
    assert not r.ok and "password" in r.text and pw[0].log == []


def test_window_rules():
    assert window_problem(Target(1, "x", "powershell.exe"))
    assert window_problem(Target(1, "Run", "someapp.exe"))
    assert window_problem(Target(1, "x", "app.exe"), "ConsoleWindowClass")
    assert window_problem(Target(1, "Spotify", "spotify.exe")) is None
    assert dk.is_messaging(Target(1, "Inbox - Outlook", "olk.exe"))


# ================================================================ speech pipeline
def tone(seconds, amp):
    t = np.arange(int(RATE * seconds)) / RATE
    return (amp * np.sin(2 * math.pi * 220 * t)).astype(np.int16).tobytes()


def quiet(seconds, amp=60):
    rng = np.random.default_rng(1)
    return (rng.normal(0, amp, int(RATE * seconds))).astype(np.int16).tobytes()


def test_segmenter_finds_one_sentence():
    seg = Segmenter()
    out = []
    audio = quiet(1.0) + tone(1.2, 6000) + quiet(1.5)
    for i in range(0, len(audio), 3200):
        out += seg.feed(audio[i:i + 3200])
    assert len(out) == 1
    secs = len(out[0]) / 2 / RATE
    assert 1.2 <= secs <= 2.3


def test_segmenter_ignores_clicks_and_silence():
    seg = Segmenter()
    out = seg.feed(quiet(2.0)) + seg.feed(tone(0.09, 6000)) + seg.feed(quiet(1.5))
    assert out == []


def test_segmenter_caps_long_speech():
    seg = Segmenter(max_seconds=3)
    out = seg.feed(quiet(0.5) + tone(7, 6000))
    assert len(out) >= 2


def test_transcript_cleanup_and_prompt():
    assert clean_transcript(" Thank you. ") == "" and clean_transcript("Nova, open Spotify.") == "Nova, open Spotify"
    p = build_prompt(["google classroom", "Adobe Photoshop 2026"])
    assert "Google Classroom" in p and "Photoshop" in p and len(p) < 800


class FakeTranscriber:
    def __init__(self, text):
        self.text, self.calls = text, 0

    def transcribe(self, pcm, prompt=""):
        self.calls += 1
        return self.text


def test_gate_then_whisper(monkeypatch):
    got = []
    hf = HandsFree(None, on_command=got.append, transcriber=FakeTranscriber("Nova, open YouTube."))
    hf._handle_audio(b"\0" * 3200, gate_model=None)           # no gate model: Whisper decides
    assert got == ["open youtube"]
    t = FakeTranscriber("I was talking about something else")
    hf = HandsFree(None, on_command=got.append, transcriber=t)
    hf._handle_audio(b"\0" * 3200, gate_model=None)
    assert got == ["open youtube"]                            # no "Nova" -> ignored
    assert hf.gate_says_maybe("nova") and hf.gate_says_maybe("hey nova") and not hf.gate_says_maybe("[unk]")


def test_followup_skips_wake_word():
    got = []
    hf = HandsFree(None, on_command=got.append, transcriber=FakeTranscriber("Documents."))
    hf.expect_followup(8)
    hf._handle_audio(b"\0" * 3200, gate_model=None)
    assert got == ["Documents"]


# ================================================================ model downloads
class FakeResp:
    def __init__(self, url, data):
        self.url, self.status_code, self._data = url, 200, data

    def iter_bytes(self, n=1 << 20):
        yield self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeClient:
    def __init__(self, files, hook):
        self.files, self.hook = files, hook

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def stream(self, method, url):
        r = FakeResp(url, self.files[url.rsplit("/", 1)[1]])
        self.hook(r)
        return r


def fake_model(monkeypatch, files, served=None):
    import httpx
    spec = {"rev": "abc", "label": "t", "files": {n: (len(d), hashlib.sha256(d).hexdigest()) for n, d in files.items()}}
    monkeypatch.setitem(models.WHISPER_MODELS, "tiny.test", spec)
    monkeypatch.setattr(httpx, "Client", lambda **kw: FakeClient(served or files, kw["event_hooks"]["response"][0]))


def test_whisper_download_verified(monkeypatch, tmp_path):
    files = {"config.json": b"{}", "model.bin": b"weights" * 100, "tokenizer.json": b"t", "vocabulary.txt": b"v"}
    fake_model(monkeypatch, files)
    d = models.download_whisper(str(tmp_path), "tiny.test")
    assert models.whisper_installed(str(tmp_path), "tiny.test") and open(d + "/model.bin", "rb").read() == files["model.bin"]


def test_whisper_tampered_file_rejected(monkeypatch, tmp_path):
    files = {"config.json": b"{}", "model.bin": b"weights" * 100, "tokenizer.json": b"t", "vocabulary.txt": b"v"}
    evil = dict(files, **{"model.bin": b"evilevi" * 100})              # same size, different content
    fake_model(monkeypatch, files, served=evil)
    with pytest.raises(RuntimeError, match="fingerprint"):
        models.download_whisper(str(tmp_path), "tiny.test")
    assert not models.whisper_installed(str(tmp_path), "tiny.test")


@pytest.mark.parametrize("url,ok", [
    ("https://huggingface.co/Systran/faster-whisper-small.en/resolve/x/model.bin", True),
    ("https://us.aws.cdn.hf.co/xet-bridge-us/abc", True),
    ("https://cdn-lfs.huggingface.co/x", True),
    ("http://huggingface.co/x", False), ("https://huggingface.co.evil.com/x", False),
    ("https://evil.com/huggingface.co", False), ("https://hf.co.evil.com/", False),
])
def test_whisper_sources(url, ok):
    assert models.check_hf_source(url) is ok


# ================================================================ balanced fast/accurate speech
class FakeModel:
    def __init__(self, text, conf):
        self.text, self.conf, self.calls, self.error = text, conf, 0, None

    def load(self):
        return True

    def transcribe_detail(self, pcm, prompt="", beam_size=None, max_tokens=96):
        self.calls += 1
        self.beam = beam_size
        return self.text, self.conf


def test_balanced_uses_fast_when_sure():
    from nova.voice.stt import SpeechRecognizer
    fast, acc = FakeModel("Nova, open YouTube", -0.04), FakeModel("Nova, open YouTube", -0.02)
    r = SpeechRecognizer(fast, acc, "auto")
    assert r.transcribe(b"x") == "Nova, open YouTube" and acc.calls == 0 and r.last_model == "fast"


def test_balanced_double_checks_when_unsure_or_complex():
    from nova.voice.stt import SpeechRecognizer
    fast, acc = FakeModel("Nova, Flame Oncraft", -0.7), FakeModel("Nova, play Minecraft", -0.1)
    assert SpeechRecognizer(fast, acc, "auto").transcribe(b"x") == "Nova, play Minecraft"
    fast, acc = FakeModel("Nova, find as if I just downloaded", -0.04), FakeModel("Nova, find the zip I just downloaded", -0.05)
    r = SpeechRecognizer(fast, acc, "auto", is_simple=lambda t: False)
    assert r.transcribe(b"x") == "Nova, find the zip I just downloaded" and r.last_model == "accurate"


def test_modes_and_missing_models():
    from nova.voice.stt import SpeechRecognizer
    fast, acc = FakeModel("a", -0.9), FakeModel("b", -0.1)
    assert SpeechRecognizer(fast, acc, "small.en").transcribe(b"x") == "b" and fast.calls == 0
    assert SpeechRecognizer(fast, acc, "base.en").transcribe(b"x") == "a"
    assert SpeechRecognizer(fast, None, "auto").transcribe(b"x") == "a"          # accurate not downloaded: fine
    assert SpeechRecognizer(None, None, "auto").transcribe(b"x") == ""


def test_download_plan(tmp_path):
    assert models.missing_models(str(tmp_path), "auto") == ["base.en", "small.en"]     # Whisper hears "Nova" itself
    assert models.missing_models(str(tmp_path), "small.en") == ["small.en"]
    assert not models.voice_ready(str(tmp_path), "auto")
