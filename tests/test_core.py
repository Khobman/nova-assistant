"""Run with:  python -m pytest tests   (or: python tests/test_core.py)"""
import copy
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nova.config import DEFAULT_CONFIG
from nova.parser import parse
from nova.safety import SafetyGuard
from nova.brain import Assistant
import nova.actions as actions

CFG = copy.deepcopy(DEFAULT_CONFIG)


def p(text):
    i = parse(text, CFG)
    return i.kind, i.target, i.account


# ---------------- parser ----------------
def test_open_site_with_account():
    assert p("open youtube on my personal account") == ("open_site", "youtube", "personal")
    assert p("Open Google Classroom on my school account.") == ("open_site", "google classroom", "school")
    assert p("hey nova can you open classroom with my school profile") == ("open_site", "google classroom", "school")


def test_open_app():
    assert p("open spotify") == ("open_app", "spotify", None)
    assert p("launch the calculator") == ("open_app", "calculator", None)


def test_searches():
    assert p("search for best pizza near me") == ("search", "best pizza near me", None)
    assert p("google how tall is mount everest") == ("search", "how tall is mount everest", None)
    assert p("play lofi beats on youtube") == ("youtube_search", "lofi beats", None)
    assert p("search minecraft tutorials on youtube on my personal account") == \
        ("youtube_search", "minecraft tutorials", "personal")


def test_unknown_and_urls():
    assert p("open photoshop")[0] == "unknown"
    assert p("go to wikipedia.org") == ("open_url", "https://wikipedia.org", None)
    assert p("blah blah")[0] == "unknown"


def test_chat():
    assert p("help")[0] == "chat"
    assert p("what time is it") == ("chat", "time", None)


# ---------------- safety ----------------
def guard(cfg=CFG):
    return SafetyGuard(cfg, tempfile.mkdtemp())


def test_urls():
    g = guard()
    assert g.check_url("https://youtube.com").allowed
    assert not g.check_url("http://youtube.com").allowed           # not https
    assert not g.check_url("file:///C:/Windows").allowed
    assert not g.check_url("javascript:alert(1)").allowed
    assert not g.check_url("https://user@evil.com").allowed         # credential trick


def test_blocked_domain():
    cfg = copy.deepcopy(CFG)
    cfg["safety"]["blocked_domains"] = ["badsite.com"]
    g = guard(cfg)
    assert not g.check_url("https://www.badsite.com/x").allowed


def test_app_launch_rules():
    ok = SafetyGuard.launch_target_is_safe
    assert ok("spotify:")[0]
    assert ok("calc.exe")[0]
    assert ok(r"C:\Program Files\App\app.exe")[0]
    assert not ok("cmd.exe")[0]
    assert not ok(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")[0]
    assert not ok("notepad.exe & del C:\\*")[0]                      # injection
    assert not ok("script.bat")[0]
    assert not ok("evil.vbs")[0]
    assert not ok("file:")[0]


def test_dangerous_app_in_config_is_still_blocked():
    cfg = copy.deepcopy(CFG)
    cfg["apps"]["cleaner"] = {"launch": "cmd.exe", "aliases": []}
    a = Assistant(cfg, tempfile.mkdtemp())
    r = a.handle("open cleaner")
    assert "never allowed" in r.text


def test_pause_switch_and_rate_limit(monkeypatch=None):
    calls = []
    actions.open_url = lambda url, cfg, acct: calls.append(url) or "ok"
    cfg = copy.deepcopy(CFG)
    cfg["safety"]["max_actions_per_minute"] = 3
    a = Assistant(cfg, tempfile.mkdtemp())
    a.guard.paused = True
    assert "paused" in a.handle("open youtube").text
    a.guard.paused = False
    for _ in range(3):
        a.handle("search for cats")
    assert "slowing down" in a.handle("search for dogs").text
    assert len(calls) == 3


def test_unknown_site_needs_confirmation():
    calls = []
    actions.open_url = lambda url, cfg, acct: calls.append(url) or "ok"
    a = Assistant(copy.deepcopy(CFG), tempfile.mkdtemp())
    r = a.handle("go to example.com")
    assert r.awaiting_confirm and not calls
    a.confirm(False)
    assert not calls
    a.handle("go to example.com")
    a.confirm(True)
    assert calls == ["https://example.com"]


def test_account_routing_uses_site_default():
    seen = []
    actions.open_url = lambda url, cfg, acct: seen.append(acct) or "ok"
    a = Assistant(copy.deepcopy(CFG), tempfile.mkdtemp())
    a.handle("open classroom")            # default -> school
    a.handle("open youtube on my school account")
    assert seen == ["school", "school"]


if __name__ == "__main__":
    fns = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for f in fns:
        f()
        print("PASS", f.__name__)
    print(f"\nAll {len(fns)} tests passed.")
