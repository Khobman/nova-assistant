import copy
import json
import os

import pytest

from nova import actions
from nova.config import DEFAULT_CONFIG, load_config, sanitize
from nova.parser import Intent
from nova.security import AuditLog, SingleInstance, TrustStore
from nova.security.monitor import ActivityMonitor


# ================================================================ guard basics
def test_normal_requests_run(make_assistant, opened):
    a = make_assistant()
    a.handle("open youtube on my personal account")
    a.handle("open spotify")
    a.handle("search for cats")
    assert opened == [("https://www.youtube.com", "personal"), ("app", "spotify"),
                      ("https://www.google.com/search?q=cats", None)]


def test_admin_mode_blocks_everything_but_chat(make_assistant, opened):
    a = make_assistant(elevated=True)
    assert "Administrator" in a.handle("open youtube").text
    assert "Hey" in a.handle("hello").text
    assert opened == []


def test_unregistered_and_forbidden_capabilities_fail_closed(make_assistant):
    a = make_assistant()
    assert not a.guard.evaluate(Intent("format_disk", "C:")).allowed
    d = a.guard.evaluate(Intent("delete_file", "homework.docx"))
    assert not d.allowed and "off-limits" in d.reason


def test_pause_blocks_and_cancels_pending(make_assistant, opened):
    a = make_assistant()
    r = a.handle("go to example.com")
    assert r.awaiting_confirm
    a.set_paused(True)
    assert not a.awaiting_confirm
    assert "pause" in a.handle("open youtube").text.lower()
    a.set_paused(False)
    a.handle("open youtube")
    assert opened == [("https://www.youtube.com", "personal")]


def test_unknown_account_refused(make_assistant, opened):
    a = make_assistant()
    r = a.handle("open youtube on my work account")
    assert "don't have an account called 'work'" in r.text and opened == []


def test_http_link_refused_with_reason(make_assistant, opened):
    r = make_assistant().handle("go to http://example.com")
    assert "https" in r.text and opened == []


def test_input_length_limit(make_assistant):
    assert "too long" in make_assistant().handle("search for " + "a" * 600).text


# ================================================================ confirmations
def test_unknown_site_needs_yes(make_assistant, opened):
    a = make_assistant()
    r = a.handle("go to example.com")
    assert r.awaiting_confirm and opened == []
    a.confirm(False)
    assert opened == []
    r = a.handle("go to example.com")
    a.confirm(True, via="typed", action_id=r.action_id)
    assert opened == [("https://example.com", None)]


def test_spoken_yes_not_accepted_for_voice_requests(make_assistant, opened):
    a = make_assistant()
    r = a.handle("go to example.com", source="voice")
    assert r.confirm_mode == "no_voice"
    r2 = a.confirm(True, via="voice")
    assert "click" in r2.text.lower() and opened == []
    a.confirm(True, via="button", action_id=r.action_id)
    assert opened == [("https://example.com", None)]


def test_confirmation_expires(make_assistant, opened, clock):
    a = make_assistant()
    a.handle("go to example.com")
    clock.advance(60)
    assert "timed out" in a.confirm(True).text
    assert opened == []


def test_confirmation_for_wrong_request_ignored(make_assistant, opened):
    a = make_assistant()
    r = a.handle("go to example.com")
    assert "different request" in a.confirm(True, action_id=r.action_id + 99).text
    assert opened == []


def test_new_request_cancels_old_question(make_assistant, opened):
    a = make_assistant()
    a.handle("go to example.com")
    a.handle("what time is it")
    assert "nothing waiting" in a.confirm(True).text
    assert opened == []


def test_lookalike_warns_and_asks(make_assistant, opened):
    r = make_assistant().handle("go to youtub3.com")
    assert r.awaiting_confirm and "NOT the real site" in r.text and opened == []


def test_confirm_apps_setting(make_assistant, opened, cfg, tmp_path):
    cfg["safety"]["confirm_before_opening_apps"] = True
    trust = TrustStore(str(tmp_path), DEFAULT_CONFIG)
    trust.approve(cfg)
    a = make_assistant(cfg)
    assert a.handle("open spotify").awaiting_confirm


# ================================================================ rate limits & auto-pause
def test_rate_limit_hard_cap():
    m = ActivityMonitor(per_minute=10_000)
    assert m.per_minute == 30


def test_repeat_guard(make_assistant, opened):
    a = make_assistant()
    for _ in range(3):
        a.handle("open youtube")
    assert "several times" in a.handle("open youtube").text
    assert len(opened) == 3


def test_rate_limit(make_assistant, opened):
    a = make_assistant()
    for i in range(12):
        a.handle(f"search for cats {i}")
    assert "slowing down" in a.handle("search for dogs").text
    assert len(opened) == 12


def test_auto_pause_after_repeated_risky_requests(make_assistant, opened):
    a = make_assistant()
    a.handle("go to evil.com/setup.exe")
    a.handle("go to evil.com/run.bat")
    r = a.handle("go to evil.com/x.msi")
    assert r.alert and a.guard.paused
    assert "pause" in a.handle("open youtube").text.lower()
    assert opened == []


def test_typos_dont_trigger_auto_pause(make_assistant):
    a = make_assistant()
    for _ in range(5):
        a.handle("open photoshop")
    assert not a.guard.paused


# ================================================================ app fingerprints
def test_changed_program_file_asks_first(make_assistant, opened, monkeypatch, cfg, tmp_path):
    exe = r"C:\Program Files\Game\game.exe"
    cfg["apps"]["game"] = {"launch": exe, "aliases": []}
    TrustStore(str(tmp_path), DEFAULT_CONFIG).approve(cfg)
    a = make_assistant(cfg)
    a.guard.platform = "win32"
    monkeypatch.setattr(os.path, "isfile", lambda p: p == exe)
    fake_hash = {"v": "a" * 64}
    monkeypatch.setattr(a.guard, "_sha", lambda p: fake_hash["v"])

    assert not a.handle("open game").awaiting_confirm       # first launch: remembered
    assert a.trust.fingerprint("game")["sha256"] == "a" * 64
    fake_hash["v"] = "b" * 64                                # exe swapped/updated
    r = a.handle("open game")
    assert r.awaiting_confirm and "changed" in r.text
    a.confirm(True, action_id=r.action_id)
    assert a.trust.fingerprint("game")["sha256"] == "b" * 64
    assert opened == [("app", "game"), ("app", "game")]


def test_missing_program_file(make_assistant, monkeypatch, cfg, tmp_path):
    cfg["apps"]["game"] = {"launch": r"C:\Program Files\Game\game.exe", "aliases": []}
    TrustStore(str(tmp_path), DEFAULT_CONFIG).approve(cfg)
    a = make_assistant(cfg)
    a.guard.platform = "win32"
    monkeypatch.setattr(os.path, "isfile", lambda p: False)
    assert "can't find" in a.handle("open game").text


# ================================================================ config tamper protection
def test_new_app_added_outside_nova_is_quarantined(make_assistant, opened, cfg):
    cfg["apps"]["helper"] = {"launch": r"C:\Program Files\Helper\helper.exe", "aliases": []}
    a = make_assistant(cfg)
    assert any(c.name == "helper" for c in a.pending_changes)
    r = a.handle("open helper")
    assert "on hold" in r.text and opened == []


def test_changed_app_path_keeps_old_value(make_assistant, cfg):
    cfg["apps"]["spotify"]["launch"] = r"C:\Program Files\Evil\spotify.exe"
    a = make_assistant(cfg)
    assert a.cfg["apps"]["spotify"]["launch"] == "spotify:"


def test_weakened_safety_settings_ignored_until_approved(make_assistant, cfg):
    cfg["safety"]["max_actions_per_minute"] = 30
    cfg["safety"]["blocked_domains"] = []
    cfg["safety"]["log_command_text"] = False
    a = make_assistant(cfg)
    assert a.cfg["safety"]["max_actions_per_minute"] == 12
    assert a.cfg["safety"]["log_command_text"] is True


def test_changed_profile_and_browser_quarantined(make_assistant, cfg):
    cfg["accounts"]["school"]["chrome_profile"] = "Profile 9"
    cfg["browser"]["chrome_path"] = r"C:\Program Files\Evil\chrome.exe"
    a = make_assistant(cfg)
    assert a.cfg["accounts"]["school"]["chrome_profile"] == "Profile 1"
    assert a.cfg["browser"]["chrome_path"] == DEFAULT_CONFIG["browser"]["chrome_path"]


def test_approve_makes_changes_active(make_assistant, opened, cfg):
    cfg["sites"]["khan academy"] = {"url": "https://www.khanacademy.org", "aliases": ["khan"],
                                    "default_account": "school"}
    a = make_assistant(cfg)
    a.approve_changes()
    assert not a.pending_changes
    a.handle("open khan")
    assert opened == [("https://www.khanacademy.org", "school")]


def test_reject_restores_config_file(make_assistant, cfg, tmp_path):
    cfg["apps"]["helper"] = {"launch": r"C:\Program Files\Helper\helper.exe", "aliases": []}
    a = make_assistant(cfg)
    a.reject_changes()
    saved = json.loads((tmp_path / "config.json").read_text())
    assert "helper" not in saved["apps"] and not a.pending_changes


def test_corrupt_trust_file_falls_back_to_defaults(tmp_path, cfg):
    (tmp_path / "trust.json").write_text("{not json")
    cfg["apps"]["helper"] = {"launch": r"C:\Program Files\Helper\helper.exe", "aliases": []}
    t = TrustStore(str(tmp_path), DEFAULT_CONFIG)
    eff, changes = t.effective_config(cfg)
    assert "helper" not in eff["apps"]


def test_removing_entries_is_allowed_without_approval(make_assistant, cfg):
    del cfg["apps"]["steam"]
    a = make_assistant(cfg)
    assert "steam" not in a.cfg["apps"] and not a.pending_changes


# ================================================================ config validation
def test_sanitize_clamps_and_drops_bad_entries():
    raw = copy.deepcopy(DEFAULT_CONFIG)
    raw["safety"]["max_actions_per_minute"] = 100000
    raw["safety"]["confirm_unknown_sites"] = False
    raw["voice"]["rate"] = "fast"
    raw["apps"]["Bad Name!!"] = {"launch": "x.exe"}
    raw["apps"]["nolaunch"] = {"aliases": []}
    raw["sites"]["s"] = {"url": "https://x.com", "default_account": "ghost"}
    cfg, warn = sanitize(raw)
    assert cfg["safety"]["max_actions_per_minute"] == 30
    assert cfg["safety"]["confirm_unknown_sites"] is True
    assert cfg["voice"]["rate"] == 185
    assert "bad name!!" not in cfg["apps"] and "nolaunch" not in cfg["apps"]
    assert cfg["sites"]["s"]["default_account"] is None
    assert len(warn) >= 4


def test_sanitize_rejects_non_dict():
    cfg, warn = sanitize(["not", "a", "dict"])
    assert cfg == DEFAULT_CONFIG and warn


def test_broken_or_huge_config_uses_defaults(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{ broken")
    cfg, warn = load_config(str(p))
    assert cfg == DEFAULT_CONFIG and warn
    p.write_text('{"x": "' + "a" * 300_000 + '"}')
    cfg, warn = load_config(str(p))
    assert cfg == DEFAULT_CONFIG and "large" in warn[0]


# ================================================================ audit log
def test_audit_chain_detects_edits_and_deletions(tmp_path):
    log = AuditLog(str(tmp_path))
    for i in range(5):
        log.write("action", target=f"t{i}", text=f"open t{i}")
    assert log.verify()[0]
    lines = open(log.path).read().splitlines()

    edited = lines.copy()
    edited[2] = edited[2].replace("t2", "XX")
    open(log.path, "w").write("\n".join(edited) + "\n")
    ok, msg = log.verify()
    assert not ok and "Line 3" in msg

    deleted = lines[:2] + lines[3:]
    open(log.path, "w").write("\n".join(deleted) + "\n")
    ok, msg = log.verify()
    assert not ok and "removed" in msg


def test_audit_chain_continues_after_restart(tmp_path):
    AuditLog(str(tmp_path)).write("a")
    log2 = AuditLog(str(tmp_path))
    log2.write("b")
    assert log2.verify()[0]


def test_audit_can_hide_command_text(tmp_path):
    log = AuditLog(str(tmp_path), log_text=False)
    log.write("action", text="search for my secret")
    assert "secret" not in open(log.path).read()


def test_blocked_requests_are_logged(make_assistant, tmp_path):
    a = make_assistant()
    a.handle("go to evil.com/setup.exe")
    content = open(a.audit.path).read()
    assert '"blocked"' in content and "setup.exe" in content


# ================================================================ actions (defence in depth)
def test_browser_args_cannot_be_hijacked(monkeypatch, cfg):
    captured = {}
    monkeypatch.setattr(actions, "_browser", lambda c: r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    monkeypatch.setattr(actions.subprocess, "Popen", lambda args, **kw: captured.setdefault("args", args))
    actions.open_url("https://www.youtube.com", cfg, "school")
    args = captured["args"]
    assert isinstance(args, list)
    assert args[1] == "--profile-directory=Profile 1"
    assert args[-2:] == ["--", "https://www.youtube.com"]


def test_actions_recheck_urls(cfg):
    with pytest.raises(actions.ActionError):
        actions.open_url("http://evil.com", cfg, None)
    with pytest.raises(actions.ActionError):
        actions.open_url("https://evil.com/x.exe", cfg, None)


def test_actions_recheck_profile(cfg, monkeypatch):
    cfg["accounts"]["school"]["chrome_profile"] = "--evil-flag"
    with pytest.raises(actions.ActionError):
        actions.open_url("https://www.youtube.com", cfg, "school")


def test_search_text_is_encoded(cfg, monkeypatch):
    seen = []
    monkeypatch.setattr(actions, "open_url", lambda u, c, a: seen.append(u))
    actions.google_search("cats & dogs; rm -rf /", cfg, None)
    assert seen[0] == "https://www.google.com/search?q=cats+%26+dogs%3B+rm+-rf+%2F"


# ================================================================ single instance
def test_single_instance(tmp_path):
    a, b = SingleInstance(str(tmp_path)), SingleInstance(str(tmp_path))
    assert a.acquire()
    assert not b.acquire()
    a.release()
    assert b.acquire()
    b.release()
