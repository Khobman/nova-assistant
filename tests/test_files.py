"""File sandbox, safe ZIP extraction and file tools."""
import os
import sys
import zipfile

import pytest

from nova.security.files import FileScope, ScopeError, inspect_zip, validate_extra_folder
from nova.security.policy import Tier

from conftest import no, run, yes


@pytest.fixture
def scope(home, tmp_path):
    roots = {k: str(home / k.capitalize()) for k in ("downloads", "documents", "desktop")}
    return FileScope(roots, protected=[str(tmp_path / "data")], platform=sys.platform)


def make_zip(path, entries: dict, symlink=None):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (0o120777 << 16)
            z.writestr(info, "/etc/passwd")
    return str(path)


# ================================================================ sandbox
def test_scope_allows_personal_folders(scope, home):
    assert scope.resolve(str(home / "Downloads" / "a.txt")) == os.path.realpath(home / "Downloads" / "a.txt")
    assert scope.resolve("Downloads/sub/a.txt").endswith(os.path.join("Downloads", "sub", "a.txt"))
    assert scope.resolve("documents").endswith("Documents")


@pytest.mark.parametrize("bad,why", [
    ("/etc/passwd", "folder"),          # Linux: "personal folders"; Windows: "which folder" - blocked either way
    ("Downloads/../../etc", "personal folders"),
    ("\\\\server\\share\\x", "network"),
    ("//server/share/x", "network"),
    ("Downloads/report.txt:hidden", "data-stream"),
    ("Downloads/CON", "device"),
    ("Downloads/nul.txt", "device"),
    ("Downloads/evil.", "dot or space"),
    ("Downloads/%APPDATA%", "variables"),
    ("Downloads/a\x00b", "invalid"),
    ("", "No file"),
    ("somewhere/else", "which folder"),
])
def test_scope_blocks_escapes(scope, bad, why):
    with pytest.raises(ScopeError) as e:
        scope.resolve(bad)
    assert why.lower() in str(e.value).lower()


def test_scope_follows_symlinks(scope, home, tmp_path):
    outside = tmp_path / "secret"
    outside.mkdir()
    try:
        os.symlink(outside, home / "Downloads" / "link")
    except OSError:     # Windows only allows symlinks with admin rights / Developer Mode
        pytest.skip("symlinks not allowed on this PC")
    with pytest.raises(ScopeError):
        scope.resolve("Downloads/link/file.txt")


def test_scope_protects_nova_data(home, tmp_path):
    data = home / "Documents" / "NovaData"
    data.mkdir()
    s = FileScope({"documents": str(home / "Documents")}, protected=[str(data)], platform=sys.platform)
    with pytest.raises(ScopeError) as e:
        s.resolve(str(data / "trust.json"))
    assert "Nova's own" in str(e.value)
    with pytest.raises(ScopeError):        # nor a parent that contains it (e.g. moving all of Documents/NovaData)
        s.resolve(str(data))


def test_scope_root_itself_cannot_be_moved(scope):
    with pytest.raises(ScopeError):
        scope.resolve("Downloads", allow_root=False)


@pytest.mark.parametrize("folder,ok", [
    ("C:\\", False), ("/", False), ("C:\\Windows\\System32", False), ("C:\\Program Files\\X", False),
    ("C:\\Users\\me\\AppData\\Roaming", False),
    pytest.param("/etc", False, marks=pytest.mark.skipif(sys.platform == "win32", reason="Linux system folder")),
])
def test_extra_folders_must_be_safe(folder, ok):
    assert (validate_extra_folder(folder) is None) is ok


def test_extra_folder_home_too_broad(tmp_path):
    assert "too broad" in validate_extra_folder(str(tmp_path), home=str(tmp_path))


# ================================================================ zip checks
def test_zip_slip_blocked(home):
    z = make_zip(home / "Downloads" / "evil.zip", {"../../evil.txt": "x"})
    with pytest.raises(ScopeError) as e:
        inspect_zip(z)
    assert "dangerous path" in str(e.value)


@pytest.mark.parametrize("name", ["/abs/path.txt", "C:/Windows/x.dll", "a/../../b.txt", "x/CON", "ok/file.txt:ads"])
def test_zip_bad_member_names(home, name):
    z = make_zip(home / "Downloads" / "bad.zip", {name: "x"})
    with pytest.raises(ScopeError):
        inspect_zip(z)


def test_zip_symlink_blocked(home):
    z = make_zip(home / "Downloads" / "link.zip", {"a.txt": "x"}, symlink="evil_link")
    with pytest.raises(ScopeError) as e:
        inspect_zip(z)
    assert "link" in str(e.value)


def test_zip_bomb_blocked(home):
    z = make_zip(home / "Downloads" / "bomb.zip", {"zeros.bin": b"\0" * (30 * 1024 * 1024)})
    with pytest.raises(ScopeError) as e:
        inspect_zip(z)
    assert "zip bomb" in str(e.value)


def test_not_a_zip(home):
    p = home / "Downloads" / "fake.zip"
    p.write_text("not a zip")
    with pytest.raises(ScopeError):
        inspect_zip(str(p))


def test_zip_reports_executables(home):
    rep = inspect_zip(make_zip(home / "Downloads" / "p.zip", {"proj/readme.txt": "hi", "proj/setup.exe": "MZ"}))
    assert rep.executables == ["proj/setup.exe"] and rep.top_level == {"proj"}


# ================================================================ tools
def test_extract_latest_zip_quick_command(make_assistant, home):
    make_zip(home / "Downloads" / "old.zip", {"old.txt": "o"})
    os.utime(home / "Downloads" / "old.zip", (1, 1))
    make_zip(home / "Downloads" / "project.zip", {"project/a.txt": "a", "project/b/c.txt": "c"})
    ch = run(make_assistant(), "extract the zip i just downloaded")
    assert "Extracted" in ch.last and not ch.confirms
    assert (home / "Downloads" / "project" / "project" / "b" / "c.txt").read_text() == "c"


def test_extract_with_programs_asks_first(make_assistant, home):
    make_zip(home / "Downloads" / "tool.zip", {"tool/run.exe": "MZ", "tool/readme.txt": "r"})
    ch = run(make_assistant(), "extract the latest zip", answers=[no()])
    assert ch.confirms[0].tier == Tier.MEDIUM and "program" in ch.confirms[0].warnings[0]
    assert not (home / "Downloads" / "tool").exists()


def test_extract_never_overwrites_without_click(make_assistant, home, fake_recycle):
    from conftest import FakeChannel
    from nova.brain import Task
    make_zip(home / "Downloads" / "n.zip", {"notes.txt": "new"})
    dest = home / "Documents"
    (dest / "notes.txt").write_text("old")
    a = make_assistant()
    ch = FakeChannel([yes("typed")])
    r = a.execute_tool("extract_zip", {"zip_path": "Downloads/n.zip", "destination": "Documents"}, Task(), ch)
    assert ch.confirms[0].tier == Tier.HIGH and ch.confirms[0].mode == "button"
    assert not r.ok and (dest / "notes.txt").read_text() == "old"     # typed yes isn't enough for HIGH
    ch = FakeChannel([yes("button")])
    r = a.execute_tool("extract_zip", {"zip_path": "Downloads/n.zip", "destination": "Documents"}, Task(), ch)
    assert r.ok and (dest / "notes.txt").read_text() == "new"
    assert fake_recycle == [str(dest / "notes.txt")]                   # old version went to the Recycle Bin


def test_move_copy_rename_and_undo(make_assistant, home):
    from conftest import FakeChannel
    from nova.brain import Task
    a = make_assistant()
    dl = home / "Downloads"
    (dl / "essay.docx").write_text("e")
    (dl / "pic.png").write_text("p")
    ch = FakeChannel()
    r = a.execute_tool("move_files", {"paths": [str(dl / "essay.docx"), str(dl / "pic.png")],
                                      "destination": "Documents/School"}, Task(), ch)
    assert r.ok and not ch.confirms
    assert (home / "Documents" / "School" / "essay.docx").exists() and not (dl / "essay.docx").exists()
    r = a.execute_tool("undo_last_change", {}, Task(), FakeChannel([yes()]))
    assert r.ok and (dl / "essay.docx").exists() and not (home / "Documents" / "School").exists()

    r = a.execute_tool("rename_item", {"path": str(dl / "essay.docx"), "new_name": "History.docx"}, Task(), ch)
    assert r.ok and (dl / "History.docx").exists()
    r = a.execute_tool("copy_files", {"paths": [str(dl / "pic.png")], "destination": "Desktop"}, Task(), ch)
    assert r.ok and (home / "Desktop" / "pic.png").exists() and (dl / "pic.png").exists()


def test_move_overwrite_is_high(make_assistant, home):
    from conftest import FakeChannel
    from nova.brain import Task
    (home / "Downloads" / "a.txt").write_text("new")
    (home / "Documents" / "a.txt").write_text("old")
    ch = FakeChannel([no()])
    r = make_assistant().execute_tool("move_files", {"paths": ["Downloads/a.txt"], "destination": "Documents"},
                                      Task(), ch)
    assert ch.confirms[0].tier == Tier.HIGH and "REPLACED" in ch.confirms[0].warnings[0]
    assert not r.ok and (home / "Documents" / "a.txt").read_text() == "old"


def test_bulk_move_asks(make_assistant, home):
    from conftest import FakeChannel
    from nova.brain import Task
    paths = []
    for i in range(25):
        p = home / "Downloads" / f"f{i}.txt"
        p.write_text("x")
        paths.append(str(p))
    ch = FakeChannel([no()])
    make_assistant().execute_tool("move_files", {"paths": paths, "destination": "Documents"}, Task(), ch)
    assert ch.confirms[0].tier == Tier.MEDIUM


def test_delete_needs_click_and_uses_recycle_bin(make_assistant, home, fake_recycle):
    from conftest import FakeChannel
    from nova.brain import Task
    f = home / "Downloads" / "old_installer.zip"
    f.write_text("x")
    a = make_assistant()
    ch = FakeChannel([yes("voice"), yes("voice")])
    r = a.execute_tool("delete_files", {"paths": [str(f)]}, Task(), ch)
    assert not r.ok and f.exists() and ch.confirms[0].mode == "button"
    r = a.execute_tool("delete_files", {"paths": [str(f)]}, Task(), FakeChannel([yes("button")]))
    assert r.ok and not f.exists() and fake_recycle == [str(f)]


def test_cannot_delete_main_folder_or_outside(make_assistant, home, tmp_path):
    from conftest import FakeChannel
    from nova.brain import Task
    a = make_assistant()
    for target in [str(home / "Documents"), "/etc/passwd", str(tmp_path / "data" / "trust.json")]:
        r = a.execute_tool("delete_files", {"paths": [target]}, Task(), FakeChannel([yes()]))
        assert not r.ok


def test_rename_into_program_refused(make_assistant, home):
    from conftest import FakeChannel
    from nova.brain import Task
    (home / "Downloads" / "notes.txt").write_text("x")
    r = make_assistant().execute_tool("rename_item", {"path": "Downloads/notes.txt", "new_name": "notes.exe"},
                                      Task(), FakeChannel())
    assert not r.ok and "disguise" in r.text


@pytest.mark.parametrize("name", ["setup.exe", "script.bat", "macro.docm", "page.html", "x.ps1", "noext"])
def test_open_file_refuses_programs(make_assistant, home, name):
    from conftest import FakeChannel
    from nova.brain import Task
    (home / "Downloads" / name).write_text("x")
    r = make_assistant().execute_tool("open_file", {"path": f"Downloads/{name}"}, Task(), FakeChannel())
    assert not r.ok


def test_find_files_quick_command(make_assistant, home):
    (home / "Documents" / "History Essay.docx").write_text("x")
    (home / "Downloads" / "photos.zip").write_text("x")
    a = make_assistant()
    assert "History Essay.docx" in run(a, "find my history essay").last
    out = run(a, "where is the zip i downloaded").last
    assert "photos.zip" in out and "History" not in out


def test_undo_journal_tampering_cant_escape_sandbox(make_assistant, home, tmp_path):
    from conftest import FakeChannel
    from nova.brain import Task
    a = make_assistant()
    a.journal.record("evil", created=["/etc/important"])
    r = a.execute_tool("undo_last_change", {}, Task(), FakeChannel([yes()]))
    assert not r.ok
