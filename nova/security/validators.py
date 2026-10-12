"""Checks for each kind of input. Each returns a Verdict.

A Verdict can:
  - block outright (allowed=False)
  - allow, but raise the risk tier (e.g. a lookalike domain needs your yes)
  - allow with a warning shown to you
"""
from __future__ import annotations
import hashlib
import ntpath
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .policy import Tier

# ------------------------------------------------------------------ constants
BANNED_EXECUTABLES = frozenset({
    "cmd", "powershell", "powershell_ise", "pwsh", "wscript", "cscript", "mshta", "rundll32",
    "regsvr32", "reg", "regedit", "regedt32", "bcdedit", "diskpart", "format", "del", "erase",
    "rmdir", "rd", "shutdown", "taskkill", "tskill", "schtasks", "at", "sc", "net", "net1",
    "netsh", "wmic", "cipher", "vssadmin", "wbadmin", "takeown", "icacls", "cacls", "attrib",
    "certutil", "bitsadmin", "msiexec", "bash", "wsl", "wslhost", "conhost", "wt",
    "windowsterminal", "mmc", "gpedit", "secpol", "compmgmt", "devmgmt", "diskmgmt",
    "services", "taskmgr", "msconfig", "control", "runas", "psexec", "installutil", "msbuild",
    "regasm", "regsvcs", "cmstp", "forfiles", "pcalua", "syncappvpublishingserver",
    "msdt", "hh", "odbcconf", "mavinject", "fodhelper", "computerdefaults", "eventvwr",
    "sdclt", "wusa", "dism", "sfc", "chkdsk", "defrag", "fsutil", "manage-bde", "reagentc",
    "python", "pythonw", "py", "node", "java", "javaw", "ruby", "perl", "php",
})

# Windows programs that are safe to start by name only (no path).
WINDOWS_BUILTINS = frozenset({
    "calc.exe", "notepad.exe", "explorer.exe", "mspaint.exe", "snippingtool.exe",
    "write.exe", "magnify.exe", "osk.exe", "charmap.exe",
})

BANNED_PROTOCOLS = frozenset({
    "file", "javascript", "data", "vbscript", "about", "blob", "ms-msdt", "search-ms",
    "search", "ms-search", "ms-officecmd", "ms-excel", "ms-word", "ms-powerpoint",
    "ms-access", "ms-publisher", "ms-visio", "ms-project", "ms-infopath", "ms-appinstaller",
    "ms-cxh", "ms-cxh-full", "ms-gamingoverlay", "mshelp", "help", "hcp", "its", "mk",
    "res", "shell", "smb", "ftp", "ssh", "telnet", "ldap", "jar", "ms-its",
    "microsoft-edge", "ms-windows-store", "ms-settings-privacy",
})

# Folders where malware usually lives / that anyone can write to.
RISKY_DIR_PARTS = (
    "\\temp\\", "\\tmp\\", "\\downloads\\", "\\$recycle.bin\\", "\\users\\public\\",
    "\\appdata\\local\\temp\\", "\\windows\\temp\\", "\\inetcache\\",
    "\\start menu\\programs\\startup\\",
)

DOWNLOAD_EXTENSIONS = frozenset({
    ".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".com", ".scr", ".pif", ".ps1",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".jar", ".dll", ".cpl",
    ".lnk", ".url", ".reg", ".inf", ".iso", ".img", ".vhd", ".zip", ".rar", ".7z",
    ".apk", ".dmg", ".pkg", ".deb", ".sh",
})

URL_SHORTENERS = frozenset({
    "bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "ow.ly", "cutt.ly", "rb.gy",
    "shorturl.at", "buff.ly", "rebrand.ly", "tiny.cc", "lnkd.in", "s.id", "v.gd",
    "t.ly", "bl.ink", "short.io", "qrco.de",
})

# Second-level suffixes so "bbc.co.uk" counts as one registrable domain.
_MULTI_SUFFIXES = {"co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "co.nz", "co.jp",
                   "com.br", "co.in", "on.ca", "qc.ca", "bc.ca", "ab.ca"}

PROFILE_RE = re.compile(r"^(Default|Guest Profile|Profile \d{1,3}|[A-Za-z0-9][A-Za-z0-9 _-]{0,39})$")
BROWSER_EXES = frozenset({"chrome.exe", "msedge.exe", "brave.exe"})
SHELL_CHARS = re.compile(r"[&|;<>^`$%\"*?\n\r\t]")
MAX_URL_LEN = 2000
MAX_QUERY_LEN = 200


@dataclass
class Verdict:
    allowed: bool = True
    reason: str = ""
    raise_to: Tier | None = None
    warnings: list[str] = field(default_factory=list)

    @staticmethod
    def block(reason: str) -> "Verdict":
        return Verdict(False, reason)


# ------------------------------------------------------------------ helpers
def registrable_domain(host: str) -> str:
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _MULTI_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _normalize_win_path(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(path.replace("/", "\\")))


# ------------------------------------------------------------------ URLs
def validate_url(url: str, known_domains: set[str], blocked_domains: list[str]) -> Verdict:
    if not isinstance(url, str) or not url:
        return Verdict.block("That link is empty.")
    if len(url) > MAX_URL_LEN:
        return Verdict.block("That link is suspiciously long.")
    if url.startswith("-") or any(ord(c) < 33 for c in url):
        return Verdict.block("That link has hidden or odd characters.")
    try:
        p = urlparse(url)
        port = p.port
    except ValueError:
        return Verdict.block("That link looks broken.")
    if p.scheme != "https":
        return Verdict.block("I only open secure https links.")
    if p.username or p.password or "@" in p.netloc:
        return Verdict.block("That link hides its real destination (an '@' trick), so I won't open it.")
    if port not in (None, 443):
        return Verdict.block("That link uses an unusual port, so I won't open it.")
    host = (p.hostname or "").lower().rstrip(".")
    if not host.isascii() or "xn--" in host:
        return Verdict.block("That web address uses lookalike letters (punycode), a common phishing trick.")
    if not re.fullmatch(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", host):
        return Verdict.block("That isn't a normal web address (raw IPs and local addresses aren't allowed).")
    if host in ("localhost",) or host.endswith((".local", ".internal", ".lan")):
        return Verdict.block("I don't open local network addresses.")

    for bad in blocked_domains:
        bad = bad.lower().strip(".")
        if bad and (host == bad or host.endswith("." + bad)):
            return Verdict.block(f"{host} is on your blocked list.")

    ext = os.path.splitext(p.path.lower())[1]
    if ext in DOWNLOAD_EXTENSIONS:
        return Verdict.block(f"That link downloads a {ext} file. I never open download links.")

    v = Verdict()
    reg = registrable_domain(host)
    known_regs = {registrable_domain(d) for d in known_domains}
    if reg in URL_SHORTENERS:
        v.raise_to = Tier.MEDIUM
        v.warnings.append("This is a shortened link, so I can't see where it really goes.")
    elif reg not in known_regs:
        label = reg.split(".")[0]
        for known in known_regs:
            k_label = known.split(".")[0]
            if len(k_label) >= 4 and (
                (label != k_label and _edit_distance(label, k_label) <= 2)
                or (k_label in host and reg != known)
            ):
                v.raise_to = Tier.MEDIUM
                v.warnings.append(f"Careful: {host} looks like {known} but it is NOT the real site.")
                break
    return v


# ------------------------------------------------------------------ apps
def validate_launch_target(launch: str) -> Verdict:
    """Static checks on an app's "launch" setting (no file access)."""
    if not isinstance(launch, str) or not launch.strip():
        return Verdict.block("This app has no launch setting.")
    if SHELL_CHARS.search(launch):
        return Verdict.block("That app's launch setting has unsafe characters.")
    low = launch.lower()

    proto = re.fullmatch(r"([a-z][a-z0-9+.-]{1,30}):(//)?", low)
    if proto:
        if proto.group(1) in BANNED_PROTOCOLS:
            return Verdict.block("That link type is blocked for safety.")
        return Verdict()
    if ":" in low and not re.match(r"^[a-z]:[\\/]", low):
        return Verdict.block("Protocol launches can't include extra text after the ':'.")

    if low.startswith(("\\\\", "//")):
        return Verdict.block("I won't run programs from network shares.")
    exe = ntpath.basename(launch.replace("/", "\\")).lower()
    stem, ext = os.path.splitext(exe)
    if ext != ".exe":
        return Verdict.block("I can only launch .exe programs (no scripts, shortcuts or documents).")
    if stem in BANNED_EXECUTABLES:
        return Verdict.block(f"{exe} is a system/scripting tool I'm never allowed to run.")

    if not re.match(r"^[a-z]:[\\/]", low):  # bare name like calc.exe
        if exe not in WINDOWS_BUILTINS:
            return Verdict.block(
                "Please give the full path to this program (e.g. C:/Program Files/App/app.exe). "
                "Bare names could be hijacked by a fake program.")
        return Verdict()

    norm = _normalize_win_path(launch)
    for part in RISKY_DIR_PARTS:
        if part in norm:
            return Verdict.block("That program is in a temporary/download folder, where malware often hides.")
    return Verdict()


def file_sha256(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


# ------------------------------------------------------------------ browser / profiles
def validate_profile_name(name: str) -> bool:
    return isinstance(name, str) and bool(PROFILE_RE.fullmatch(name)) and "--" not in name


def validate_browser_path(path: str) -> Verdict:
    if not isinstance(path, str) or not path:
        return Verdict.block("No browser path set.")
    exe = ntpath.basename(path.replace("/", "\\")).lower()
    if exe not in BROWSER_EXES:
        return Verdict.block(f"The browser setting must point to Chrome, Edge or Brave, not {exe}.")
    norm = _normalize_win_path(path)
    allowed_roots = ("c:\\program files\\", "c:\\program files (x86)\\", "\\appdata\\local\\")
    if not (norm.startswith(allowed_roots[:2]) or allowed_roots[2] in norm):
        return Verdict.block("The browser must be installed in Program Files or your AppData folder.")
    for part in RISKY_DIR_PARTS:
        if part in norm:
            return Verdict.block("The browser path is in a risky folder.")
    return Verdict()


# ------------------------------------------------------------------ text
def validate_query(q: str) -> Verdict:
    if not isinstance(q, str) or not q.strip():
        return Verdict.block("What should I search for?")
    if len(q) > MAX_QUERY_LEN:
        return Verdict.block("That search is too long.")
    if any(ord(c) < 32 or 0x202A <= ord(c) <= 0x202E or 0x2066 <= ord(c) <= 0x2069 for c in q):
        return Verdict.block("That search has hidden control characters.")
    return Verdict()
