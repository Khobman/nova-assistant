import pytest

from nova.security import validators as v
from nova.security.policy import Tier

KNOWN = {"www.youtube.com", "classroom.google.com", "mail.google.com", "www.google.com", "open.spotify.com"}


def url(u, blocked=()):
    return v.validate_url(u, KNOWN, list(blocked))


# ---------------------------------------------------------------- URLs
@pytest.mark.parametrize("u", [
    "https://www.youtube.com",
    "https://classroom.google.com/u/1/h",
    "https://en.wikipedia.org/wiki/Python",
    "https://www.bbc.co.uk/news",
])
def test_good_urls(u):
    r = url(u)
    assert r.allowed and r.raise_to is None and not r.warnings


@pytest.mark.parametrize("u,why", [
    ("http://www.youtube.com", "https"),
    ("file:///C:/Windows/System32", "https"),
    ("javascript:alert(1)", "https"),
    ("https://user@evil.com", "@"),
    ("https://www.google.com@evil.com/login", "@"),
    ("https://example.com:8080/", "port"),
    ("https://xn--yutube-wqf.com", "punycode"),
    ("https://yоutube.com", "punycode"),             # Cyrillic 'о'
    ("https://192.168.1.1/admin", "normal web address"),
    ("https://localhost/", "normal web address"),
    ("https://printer.local/", "local"),
    ("https://evil.com/setup.exe", "download"),
    ("https://evil.com/update.msi?x=1", "download"),
    ("https://evil.com/payload.ps1", "download"),
    ("https://evil.com/a.zip", "download"),
    ("-https://evil.com", "odd"),
    ("https://evil.com/\x00", "odd"),
    ("https://a.com/" + "a" * 2100, "long"),
])
def test_bad_urls_blocked(u, why):
    r = url(u)
    assert not r.allowed
    assert why in r.reason.lower()


@pytest.mark.parametrize("u", [
    "https://youtub3.com",            # 1 letter off
    "https://yuotube.com",            # swapped letters
    "https://youtube-login.com",      # brand inside another domain
    "https://youtube.com.evil.ru",    # brand as subdomain
    "https://googie.com",
    "https://spotlfy.com",
])
def test_lookalikes_need_confirmation(u):
    r = url(u)
    assert r.allowed and r.raise_to == Tier.MEDIUM
    assert "NOT the real site" in r.warnings[0]


def test_shortener_needs_confirmation():
    r = url("https://bit.ly/abc123")
    assert r.allowed and r.raise_to == Tier.MEDIUM


def test_blocked_domain_and_subdomains():
    assert not url("https://www.badsite.com/x", ["badsite.com"]).allowed
    assert not url("https://badsite.com", ["badsite.com"]).allowed
    assert url("https://notbadsite.com", ["badsite.com"]).allowed


# ---------------------------------------------------------------- app launches
@pytest.mark.parametrize("launch", [
    "spotify:", "discord:", "steam://", "ms-settings:",
    "calc.exe", "notepad.exe", "explorer.exe",
    r"C:\Program Files\Spotify\Spotify.exe",
    "C:/Users/me/AppData/Roaming/Spotify/Spotify.exe",
])
def test_good_launch_targets(launch):
    assert v.validate_launch_target(launch).allowed


@pytest.mark.parametrize("launch,why", [
    ("cmd.exe", "never allowed"),
    (r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "never allowed"),
    (r"C:\Windows\System32\reg.exe", "never allowed"),
    (r"C:\Python312\python.exe", "never allowed"),
    (r"C:\Windows\System32\mshta.exe", "never allowed"),
    (r"C:\Windows\System32\rundll32.exe", "never allowed"),
    ("notepad.exe & del C:\\*", "unsafe characters"),
    ("calc.exe | evil", "unsafe characters"),
    ('"C:\\a.exe" --evil', "unsafe characters"),
    ("C:\\%TEMP%\\a.exe", "unsafe characters"),
    ("script.bat", ".exe"),
    ("evil.vbs", ".exe"),
    (r"C:\Users\me\Desktop\Game.lnk", ".exe"),
    ("chrome.exe", "full path"),               # bare non-builtin name
    (r"\\server\share\app.exe", "network"),
    (r"C:\Users\me\Downloads\free_robux.exe", "temporary/download"),
    (r"C:\Users\me\AppData\Local\Temp\x.exe", "temporary/download"),
    (r"C:\Windows\Temp\x.exe", "temporary/download"),
    (r"C:\Users\Public\x.exe", "temporary/download"),
    ("file:", "blocked"),
    ("ms-msdt:", "blocked"),
    ("search-ms:", "blocked"),
    ("javascript:", "blocked"),
    ("ms-settings:privacy-microphone", "extra text"),
    ("spotify:track:123", "extra text"),
    ("", "no launch"),
])
def test_bad_launch_targets(launch, why):
    r = v.validate_launch_target(launch)
    assert not r.allowed
    assert why in r.reason.lower()


# ---------------------------------------------------------------- browser & profiles
@pytest.mark.parametrize("name,ok", [
    ("Default", True), ("Profile 1", True), ("Profile 12", True), ("School", True),
    ("--disable-web-security", False), ("Default --flag", False), ("", False),
    ("../../evil", False), ("a" * 50, False), (None, False),
])
def test_profile_names(name, ok):
    assert v.validate_profile_name(name) is ok


@pytest.mark.parametrize("path,ok", [
    ("C:/Program Files/Google/Chrome/Application/chrome.exe", True),
    (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", True),
    (r"C:\Users\me\AppData\Local\Google\Chrome\Application\chrome.exe", True),
    (r"C:\Windows\System32\cmd.exe", False),
    (r"C:\Users\me\Downloads\chrome.exe", False),
    (r"D:\chrome.exe", False),
    ("", False),
])
def test_browser_paths(path, ok):
    assert v.validate_browser_path(path).allowed is ok


# ---------------------------------------------------------------- search text
def test_queries():
    assert v.validate_query("best pizza & wings near me").allowed   # & is fine: it gets URL-encoded
    assert not v.validate_query("").allowed
    assert not v.validate_query("x" * 201).allowed
    assert not v.validate_query("hello\x07").allowed
    assert not v.validate_query("abc\u202Eexe.txt").allowed           # right-to-left override trick
