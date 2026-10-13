"""Guard, confirmations, rate limits, settings tamper protection, audit log."""
import copy
import json
import os

import pytest

from nova import actions
from nova.config import DEFAULT_CONFIG, load_config, sanitize
from nova.security import AuditLog, SingleInstance, TrustStore
from nova.security.monitor import ActivityMonitor
from nova.security.policy import Tier

from conftest import no, run, yes


# ================================================================ basics
def test_normal_requests_run(make_assistant, opened):
    a = make_assistant()
    run(a, "open youtube on my personal account")
    run(a, "open spotify")
    run(a, "search for cats")
    assert opened == [("https://www.youtube.com", "personal"), ("app", "spotify"),
                      ("https://www.google.com/search?q=cats", None)]


def test_admin_mode_blocks_everything_but_chat(make_assistant, opened):
    a = make_assistant(elevated=True)
    assert "Administrator" in run(a, "open youtube").last
    assert "Hey" in run(a, "hello").last
    assert opened == []


def test_unknown_and_forbidden_tools_fail_closed(make_assistant):
    from conftest import FakeChannel
    from nova.brain import Task
    a = make_assistant()
    ch = FakeChannel()
    r = a.execute_tool("format_disk", {}, Task(), ch)
    assert not r.ok and "no tool" in r.text
    r = a.execute_tool("run_command", {"cmd": "del C:\\"}, Task(from_agent=True), ch)
    assert not r.ok and "off-limits" in r.text


def test_user_only_tool_not_usable_by_ai(make_assistant, opened):
    from conftest import FakeChannel
    from nova.brain import Task
    a = make_assistant()
    r = a.execute_tool("open_source_link", {"url": "https://example.com"}, Task(from_agent=True), FakeChannel())
    assert not r.ok and opened == []


def test_pause_blocks(make_assistant, opened):
    a = make_assistant()
    a.set_paused(True)
    assert "pause" in run(a, "open youtube").last.lower()
    a.set_paused(False)
    run(a, "open youtube")
    assert opened == [("https://www.youtube.com", "personal")]


def test_unknown_account_refused(make_assistant, opened):
    ch = run(make_assistant(), "open youtube on my work account")
    assert "don't have an account called 'work'" in ch.last and opened == []


def test_http_link_refused_with_reason(make_assistant, opened):
    assert "https" in run(make_assistant(), "go to http://example.com").last and opened == []


def test_input_length_limit(make_assistant):
    assert "too long" in run(make_assistant(), "search for " + "a" * 600).last


# ================================================================ confirmations
def test_unknown_site_needs_yes(make_assistant, opened):
    a = make_assistant()
    ch = run(a, "go to example.com", answers=[no()])
    assert ch.confirms and ch.confirms[0].tier == Tier.MEDIUM and opened == []
    run(a, "go to example.com", answers=[yes("typed")])
    assert opened == [("https://example.com", None)]


def test_timeout_means_no(make_assistant, opened):
    ch = run(make_assistant(), "go to example.com")      # FakeChannel answers 'timeout' when out of answers
    assert "timed out" in ch.last and opened == []


def test_spoken_yes_not_accepted_for_voice_requests(make_assistant, opened):
    a = make_assistant()
    ch = run(a, "go to example.com", source="voice", answers=[yes("voice"), yes("voice")])
    assert ch.confirms[0].mode == "no_voice" and opened == []
    assert any("not say it" in m[1] for m in ch.messages)
    run(a, "go to example.com", source="voice", answers=[yes("voice"), yes("button")])
    assert opened == [("https://example.com", None)]


def test_lookalike_warns_and_asks(make_assistant, opened):
    ch = run(make_assistant(), "go to youtub3.com", answers=[no()])
    assert "NOT the real site" in ch.confirms[0].warnings[0] and opened == []


def test_confirm_apps_setting(make_assistant, opened, cfg):
    cfg["safety"]["confirm_before_opening_apps"] = True
    ch = run(make_assistant(cfg), "open spotify", answers=[yes()])
    assert ch.confirms and opened == [("app", "spotify")]


def test_pause_while_waiting_cancels(make_assistant, opened):
    a = make_assistant()

    class PausingChannel:
        messages = []

        def say(self, t, kind="reply", sources=None): self.messages.append(t)
        def progress(self, t, speak=True): pass
        def ask(self, q): return None

        def confirm(self, req):
            a.set_paused(True)              # user hits pause while the question is up
            return yes()
    ch = PausingChannel()
    a.run("go to example.com", ch)
    assert opened == [] and "pause" in ch.messages[-1].lower()


# ================================================================ rate limits & auto-pause
def test_rate_limit_hard_cap():
    assert ActivityMonitor(per_minute=10_000).per_minute == 30


def test_repeat_guard(make_assistant, opened):
    a = make_assistant()
    for _ in range(3):
        run(a, "open youtube")
    assert "several times" in run(a, "open youtube").last and len(opened) == 3


def test_rate_limit(make_assistant, opened):
    a = make_assistant()
    for i in range(12):
        run(a, f"search for cats {i}")
    assert "slowing down" in run(a, "search for dogs").last and len(opened) == 12


def test_auto_pause_after_repeated_risky_requests(make_assistant, opened):
    a = make_assistant()
    run(a, "go to evil.com/setup.exe")
    run(a, "go to evil.com/run.bat")
    ch = run(a, "go to evil.com/x.msi")
    assert any(k == "alert" for k, _, _ in ch.messages) and a.guard.paused
    assert "pause" in run(a, "open youtube").last.lower() and opened == []


def test_typos_dont_trigger_auto_pause(make_assistant):
    a = make_assistant()
    for _ in range(5):
        run(a, "open photoshop")
    assert not a.guard.paused


# ================================================================ app fingerprints
def test_changed_program_file_asks_first(make_assistant, opened, monkeypatch, cfg):
    from nova.security import validators
    exe = r"C:\Program Files\Game\game.exe"
    cfg["apps"]["game"] = {"launch": exe, "aliases": []}
    a = make_assistant(cfg, platform="win32")
    real_isfile = os.path.isfile
    monkeypatch.setattr(os.path, "isfile", lambda p: p == exe or real_isfile(p))
    h = {"v": "a" * 64}
    monkeypatch.setattr(validators, "file_sha256", lambda p: h["v"])
    ch = run(a, "open game")
    assert not ch.confirms and a.trust.fingerprint("game")["sha256"] == "a" * 64
    h["v"] = "b" * 64
    ch = run(a, "open game", answers=[yes()])
    assert ch.confirms and "changed" in ch.confirms[0].warnings[0]
    assert a.trust.fingerprint("game")["sha256"] == "b" * 64
    assert opened == [("app", "game"), ("app", "game")]


def test_missing_program_file(make_assistant, cfg):
    cfg["apps"]["game"] = {"launch": r"C:\Program Files\Game\game.exe", "aliases": []}
    assert "can't find" in run(make_assistant(cfg, platform="win32"), "open game").last


# ================================================================ settings tamper protection
def test_new_app_added_outside_nova_is_quarantined(make_assistant, opened, cfg):
    cfg["apps"]["helper"] = {"launch": r"C:\Program Files\Helper\helper.exe", "aliases": []}
    a = make_assistant(cfg, approve=False)
    assert any(c.name == "helper" for c in a.pending_changes)
    assert "on hold" in run(a, "open helper").last and opened == []


def test_changed_app_path_keeps_old_value(make_assistant, cfg):
    cfg["apps"]["spotify"]["launch"] = r"C:\Program Files\Evil\spotify.exe"
    assert make_assistant(cfg, approve=False).cfg["apps"]["spotify"]["launch"] == "spotify:"


def test_weakened_safety_settings_ignored_until_approved(make_assistant, cfg):
    cfg["safety"]["max_actions_per_minute"] = 30
    cfg["safety"]["log_command_text"] = False
    a = make_assistant(cfg, approve=False)
    assert a.cfg["safety"]["max_actions_per_minute"] == 12 and a.cfg["safety"]["log_command_text"] is True


def test_ai_and_folder_settings_quarantined(make_assistant, cfg, tmp_path):
    cfg["ai"]["model"] = "evil-model"
    cfg["files"]["extra_folders"] = [str(tmp_path)]
    a = make_assistant(cfg, approve=False)
    assert a.cfg["ai"]["model"] == DEFAULT_CONFIG["ai"]["model"]
    assert a.cfg["files"]["extra_folders"] == []
    assert {c.section for c in a.pending_changes} >= {"ai", "files"}


def test_upgrade_from_old_trust_file_uses_defaults_for_new_sections(tmp_path, cfg):
    old = {"version": 1, "approved": {"apps": {}, "sites": {}, "accounts": {}, "browser": {"chrome_path": None},
                                      "safety": {}}, "fingerprints": {}}
    (tmp_path / "trust.json").write_text(json.dumps(old))
    cfg["ai"]["model"] = "sneaky"
    eff, _ = TrustStore(str(tmp_path), DEFAULT_CONFIG).effective_config(cfg)
    assert eff["ai"]["model"] == DEFAULT_CONFIG["ai"]["model"]


def test_changed_profile_and_browser_quarantined(make_assistant, cfg):
    cfg["accounts"]["school"]["chrome_profile"] = "Profile 9"
    cfg["browser"]["chrome_path"] = r"C:\Program Files\Evil\chrome.exe"
    a = make_assistant(cfg, approve=False)
    assert a.cfg["accounts"]["school"]["chrome_profile"] == "Profile 1"
    assert a.cfg["browser"]["chrome_path"] == DEFAULT_CONFIG["browser"]["chrome_path"]


def test_approve_makes_changes_active(make_assistant, opened, cfg):
    cfg["sites"]["khan academy"] = {"url": "https://www.khanacademy.org", "aliases": ["khan"],
                                    "default_account": "school"}
    a = make_assistant(cfg, approve=False)
    a.approve_changes()
    assert not a.pending_changes
    run(a, "open khan")
    assert opened == [("https://www.khanacademy.org", "school")]


def test_reject_restores_config_file(make_assistant, cfg, tmp_path):
    cfg["apps"]["helper"] = {"launch": r"C:\Program Files\Helper\helper.exe", "aliases": []}
    a = make_assistant(cfg, approve=False)
    a.reject_changes()
    saved = json.loads((tmp_path / "data" / "config.json").read_text())
    assert "helper" not in saved["apps"] and not a.pending_changes


def test_corrupt_trust_file_falls_back_to_defaults(tmp_path, cfg):
    (tmp_path / "trust.json").write_text("{not json")
    cfg["apps"]["helper"] = {"launch": r"C:\Program Files\Helper\helper.exe", "aliases": []}
    eff, _ = TrustStore(str(tmp_path), DEFAULT_CONFIG).effective_config(cfg)
    assert "helper" not in eff["apps"]


def test_removing_entries_is_allowed_without_approval(make_assistant, cfg):
    del cfg["apps"]["steam"]
    a = make_assistant(cfg, approve=False)
    assert "steam" not in a.cfg["apps"] and not [c for c in a.pending_changes if c.section == "apps"]


# ================================================================ config validation
def test_sanitize_clamps_and_drops_bad_entries():
    raw = copy.deepcopy(DEFAULT_CONFIG)
    raw["safety"]["max_actions_per_minute"] = 100000
    raw["safety"]["max_steps_per_task"] = 999
    raw["safety"]["confirm_unknown_sites"] = False
    raw["voice"]["rate"] = "fast"
    raw["apps"]["Bad Name!!"] = {"launch": "x.exe"}
    raw["apps"]["nolaunch"] = {"aliases": []}
    raw["sites"]["s"] = {"url": "https://x.com", "default_account": "ghost"}
    cfg, warn = sanitize(raw)
    assert cfg["safety"]["max_actions_per_minute"] == 30
    assert cfg["safety"]["max_steps_per_task"] == 25
    assert cfg["safety"]["confirm_unknown_sites"] is True
    assert cfg["voice"]["rate"] == 185
    assert "bad name!!" not in cfg["apps"] and "nolaunch" not in cfg["apps"]
    assert cfg["sites"]["s"]["default_account"] is None
    assert len(warn) >= 4


@pytest.mark.parametrize("url,ok", [
    ("http://127.0.0.1:11434", True), ("http://localhost:11434", True),
    ("https://evil.com", False), ("http://192.168.1.5:11434", False), ("http://evil.com:11434", False),
])
def test_ai_url_must_be_local(url, ok):
    raw = copy.deepcopy(DEFAULT_CONFIG)
    raw["ai"]["ollama_url"] = url
    cfg, warn = sanitize(raw)
    assert (cfg["ai"]["ollama_url"] == url) is ok


def test_bad_text_settings_rejected():
    raw = copy.deepcopy(DEFAULT_CONFIG)
    raw["voice"]["command_engine"] = "evil"
    raw["ai"]["model"] = "model; rm -rf /"
    cfg, warn = sanitize(raw)
    assert cfg["voice"]["command_engine"] == "vosk" and cfg["ai"]["model"] == DEFAULT_CONFIG["ai"]["model"]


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
    open(log.path, "w").write("\n".join(lines[:2] + lines[3:]) + "\n")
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


def test_blocked_requests_are_logged(make_assistant):
    a = make_assistant()
    run(a, "go to evil.com/setup.exe")
    content = open(a.audit.path).read()
    assert '"blocked"' in content and "setup.exe" in content


# ================================================================ launchers (defence in depth)
def test_browser_args_cannot_be_hijacked(monkeypatch, cfg):
    captured = {}
    monkeypatch.setattr(actions, "_browser", lambda c: r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    monkeypatch.setattr(actions.subprocess, "Popen", lambda args, **kw: captured.setdefault("args", args))
    actions.open_url("https://www.youtube.com", cfg, "school")
    args = captured["args"]
    assert args[1] == "--profile-directory=Profile 1" and args[-2:] == ["--", "https://www.youtube.com"]


def test_actions_recheck_urls_and_profiles(cfg):
    with pytest.raises(actions.ActionError):
        actions.open_url("http://evil.com", cfg, None)
    with pytest.raises(actions.ActionError):
        actions.open_url("https://evil.com/x.exe", cfg, None)
    cfg["accounts"]["school"]["chrome_profile"] = "--evil-flag"
    with pytest.raises(actions.ActionError):
        actions.open_url("https://www.youtube.com", cfg, "school")


def test_search_text_is_encoded(make_assistant, opened):
    run(make_assistant(), "search for cats & dogs; rm -rf /")
    assert opened[0][0] == "https://www.google.com/search?q=cats+%26+dogs%3B+rm+-rf+%2F"


def test_single_instance(tmp_path):
    a, b = SingleInstance(str(tmp_path)), SingleInstance(str(tmp_path))
    assert a.acquire() and not b.acquire()
    a.release()
    assert b.acquire()
    b.release()
