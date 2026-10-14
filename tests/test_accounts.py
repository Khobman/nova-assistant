"""Chrome profile detection, account picker and wake word."""
import json
import os

import pytest

from nova import actions, chrome_profiles
from nova.parser import parse
from nova.voice.handsfree import split_wake

from conftest import run


def fake_chrome(monkeypatch, tmp_path, profiles: dict):
    ud = tmp_path / "localappdata" / "Google" / "Chrome" / "User Data"
    ud.mkdir(parents=True, exist_ok=True)
    (ud / "Local State").write_text(json.dumps({"profile": {"info_cache": profiles}}))
    return ud


PROFILES = {
    "Default": {"name": "School", "user_name": "student@school.ca"},
    "Profile 2": {"name": "Me", "user_name": "me@gmail.com"},
    "--evil": {"name": "x"},                                     # invalid names are ignored
}


def test_lists_profiles_with_emails(monkeypatch, tmp_path):
    fake_chrome(monkeypatch, tmp_path, PROFILES)
    ps = chrome_profiles.list_profiles()
    assert [p.folder for p in ps] == ["Default", "Profile 2"]
    assert "me@gmail.com" in ps[1].label and "(Profile 2)" in ps[1].label


def test_no_chrome_means_unknown():
    assert chrome_profiles.list_profiles() is None and chrome_profiles.profile_exists("Default") is None


def test_missing_profile_is_refused_not_created(monkeypatch, tmp_path, cfg):
    fake_chrome(monkeypatch, tmp_path, PROFILES)
    launched = []
    monkeypatch.setattr(actions, "_browser", lambda c: r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    monkeypatch.setattr(actions.subprocess, "Popen", lambda args, **kw: launched.append(args))
    with pytest.raises(actions.ActionError) as e:      # default config: school = "Profile 1", which doesn't exist
        actions.open_url("https://classroom.google.com", cfg, "school")
    assert "doesn't exist" in str(e.value) and not launched


def test_searches_use_default_account(monkeypatch, cfg):
    launched = []
    monkeypatch.setattr(actions, "_browser", lambda c: r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    monkeypatch.setattr(actions.subprocess, "Popen", lambda args, **kw: launched.append(args))
    cfg["accounts"]["personal"]["chrome_profile"] = "Profile 2"
    actions.open_url("https://www.google.com/search?q=x", cfg, None)
    assert launched[0][1] == "--profile-directory=Profile 2"
    cfg["browser"]["default_account"] = None
    actions.open_url("https://www.google.com/search?q=x", cfg, None)
    assert not any(a.startswith("--profile-directory") for a in launched[1])


def test_account_picker_saves_and_approves(make_assistant, opened):
    a = make_assistant()
    msg = a.set_account_profiles({"school": "Default", "personal": "Profile 2"})
    assert "School → Default" in msg and not a.pending_changes
    assert a.cfg["accounts"]["school"]["chrome_profile"] == "Default"
    assert json.load(open(a.cfg_path))["accounts"]["personal"]["chrome_profile"] == "Profile 2"
    run(a, "open gmail")
    assert opened[-1][1] == "personal"


def test_account_picker_cannot_sneak_in_other_changes(make_assistant, cfg):
    cfg["apps"]["evil"] = {"launch": "C:/evil/evil.exe", "aliases": []}
    a = make_assistant(cfg, approve=False)
    assert a.pending_changes
    with pytest.raises(ValueError):
        a.set_account_profiles({"school": "Default"})
    assert "evil" not in a.cfg["apps"]


@pytest.mark.parametrize("bad", ["--disable-web-security", "Profile 1 --x", "../x", ""])
def test_account_picker_rejects_bad_profile_names(make_assistant, bad):
    with pytest.raises(ValueError):
        make_assistant().set_account_profiles({"school": bad})


def test_startup_warns_about_missing_profiles(monkeypatch, tmp_path, make_assistant):
    fake_chrome(monkeypatch, tmp_path, PROFILES)
    assert make_assistant().account_problems() == ["school"]       # default "Profile 1" isn't on this PC


@pytest.mark.parametrize("text,acct", [
    ("open classroom on my school account", "school"),
    ("open youtube on my personal count", "personal"),          # common mishearing of "account"
    ("open youtube on my personal", "personal"),
])
def test_account_phrases(cfg, text, acct):
    assert parse(text, cfg).account == acct


@pytest.mark.parametrize("heard,cmd", [
    ("nova open spotify", "open spotify"),
    ("hey nova open spotify", "open spotify"),
    ("nova, open youtube on my school account", "open youtube on my school account"),
])
def test_just_nova_is_enough(heard, cmd):
    assert split_wake(heard) == (True, cmd)


def test_no_wake_word_no_command():
    assert split_wake("open spotify")[0] is False


def test_ai_status_starts_installed_ollama(monkeypatch):
    """Ollama installed but not running -> Nova starts it once and waits for it."""
    from nova.agent import llm as L

    class Client:
        calls = 0

        def get(self, url, timeout=None):
            Client.calls += 1
            if Client.calls < 3:
                raise ConnectionError("not up yet")

            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"models": [{"name": "qwen2.5:7b"}]}
            return R()

    started = []
    monkeypatch.setattr(L, "ollama_exe", lambda: "C:/x/ollama app.exe")
    monkeypatch.setattr(L, "start_ollama", lambda: started.append(1) or True)
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    ok, msg = L.OllamaLLM(client=Client()).status()
    assert ok and started == [1]


def test_ai_status_not_installed(monkeypatch):
    from nova.agent import llm as L

    class Client:
        def get(self, url, timeout=None):
            raise ConnectionError

    monkeypatch.setattr(L, "ollama_exe", lambda: None)
    ok, msg = L.OllamaLLM(client=Client()).status()
    assert not ok and "isn't installed" in msg
