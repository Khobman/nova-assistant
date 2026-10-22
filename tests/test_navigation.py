"""v0.7: website navigation - click by name, dropdowns, find, sign-in hand-off, stuck detection."""
import os
import stat
import sys

import pytest

pytest.importorskip("playwright.sync_api")

from conftest import FakeChannel, FakeLLM, call, yes  # noqa: E402
from nova.browser import BrowserError, BrowserSession, best_text, rank_items  # noqa: E402
from test_browser_real import launcher  # noqa: E402


@pytest.fixture
def nova(make_assistant, tmp_path):
    a = make_assistant()
    a.browser = BrowserSession(str(tmp_path / "profile"), launcher=launcher)
    yield a
    a.browser.close()


def run_tool(a, name, args, ch=None, task=None):
    from nova.brain import Task
    if name == "browser_open" and ch is None:
        ch = FakeChannel(answers=[yes()])           # an unfamiliar site: Nova asks first
    return a.execute_tool(name, args, task or Task(source="text"), ch or FakeChannel())


def test_click_and_type_by_name(nova):
    run_tool(nova, "browser_open", {"url": "https://shop.example.test/"})
    r = run_tool(nova, "browser_type", {"text": "red shoes", "submit": True})        # no number: the search box
    assert r.ok and "Results" in r.text
    run_tool(nova, "browser_back", {})
    r = run_tool(nova, "browser_click", {"name": "about us"})
    assert r.ok and "PAGE: About" in r.text
    r = run_tool(nova, "browser_click", {"name": "flux capacitor"})
    assert not r.ok and "couldn't find" in r.text


def test_click_by_name_keeps_the_risk_rules(nova):
    run_tool(nova, "browser_open", {"url": "https://shop.example.test/"})
    ch = FakeChannel(answers=[yes("typed")])                        # HIGH needs a click - typed yes isn't enough
    r = run_tool(nova, "browser_click", {"name": "buy now"}, ch)
    assert ch.confirms and ch.confirms[0].tier.name == "HIGH" and not r.ok


def test_select_and_find_tools(nova):
    run_tool(nova, "browser_open", {"url": "https://shop.example.test/shop2"})
    r = run_tool(nova, "browser_select", {"name": "sort by", "option": "newest"})
    assert r.ok and "= 'Newest'" in r.text
    r = run_tool(nova, "browser_find", {"words": "add to cart"})
    assert r.ok and "in Arctis Nova 7" in r.text and "in HyperX Cloud II" in r.text


def test_fuzzy_matching_helpers():
    assert best_text("price low to high", ["Featured", "Price: Low to High", "Price: High to Low"]) == "Price: Low to High"
    assert best_text("grade 10", ["Grade 9", "Grade 10", "Grade 11"]) == "Grade 10"
    assert best_text("alphabetical", ["Featured", "Newest"]) is None
    items = [{"id": 1, "label": "Next page", "inView": False}, {"id": 2, "label": "Previous page", "inView": True},
             {"id": 3, "label": "Next", "inView": True}]
    assert rank_items(items, "next")[0]["id"] == 3 and rank_items(items, "next page")[0]["id"] == 1


def fake_chrome(tmp_path, seconds=1.5):
    p = tmp_path / "fake-chrome"
    p.write_text(f"#!{sys.executable}\nimport time, sys\nopen(sys.argv[0] + '.args', 'w').write(repr(sys.argv))\n"
                 f"time.sleep({seconds})\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def test_sign_in_opens_a_plain_window_on_novas_profile(tmp_path, monkeypatch):
    from nova import browser
    exe = fake_chrome(tmp_path)
    monkeypatch.setattr(browser, "browser_exe", lambda channel="chrome": exe)
    s = BrowserSession(str(tmp_path / "profile"), launcher=launcher)
    proc = s.sign_in("https://accounts.google.com/")
    assert s.signing_in()
    with pytest.raises(BrowserError, match="still signing in"):
        s.goto("https://shop.example.test/")                         # Nova waits until you close the window
    proc.wait()
    args = open(exe + ".args").read()
    assert f"--user-data-dir={tmp_path / 'profile'}" in args and "accounts.google.com" in args
    assert "remote-debugging" not in args and "enable-automation" not in args       # a plain, undriven Chrome
    assert s.goto("https://shop.example.test/")["title"] == "Test Shop"
    s.close()
    with pytest.raises(BrowserError):
        s.sign_in("http://192.168.1.1/")                             # same page safety rules


def test_sign_in_tool_waits_then_returns_to_the_page(nova, tmp_path, monkeypatch):
    from nova import browser
    monkeypatch.setattr(browser, "browser_exe", lambda channel="chrome": fake_chrome(tmp_path, 1))
    run_tool(nova, "browser_open", {"url": "https://shop.example.test/about"})
    ch = FakeChannel()
    r = run_tool(nova, "browser_sign_in", {"url": "accounts.google.com"}, ch)
    assert r.ok and "finished signing in" in r.text and "PAGE: About" in r.text
    assert any("sign in there" in m for m in ch.progress_msgs)


def test_agent_is_nudged_when_stuck(nova):
    nova.cfg["sites"]["test shop"] = {"url": "https://shop.example.test/about", "aliases": []}
    llm = FakeLLM([call("browser_open", url="test shop")] +
                  [call("browser_scroll", direction="down")] * 3 + ["I couldn't find it."])
    nova.llm = llm
    from nova.agent.agent import Agent
    from nova.brain import Task
    Agent(nova).run("find the careers page", Task(source="text"), FakeChannel())
    sent = [m for m in llm.calls[-1] if m.get("role") == "user"]
    assert any("didn't change the page" in m["content"] for m in sent)
