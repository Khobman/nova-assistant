"""File sandbox and safe ZIP handling.

FileScope decides which paths Nova may touch:
  * Only inside your personal folders (Downloads, Documents, Desktop,
    Pictures, Music, Videos) plus extra folders you approve.
  * Never Nova's own settings/log folder or program folder (so a task -
    or a malicious web page talking to the AI - can't edit Nova's safety rules).
  * Paths are fully resolved first (symlinks/junctions followed), so tricks
    like "Downloads\\..\\..\\Windows" or a shortcut-folder pointing at
    C:\\Windows are caught.
  * Odd Windows path forms are refused: network shares, alternate data
    streams (file.txt:hidden), device names (CON, NUL...), trailing dots.

Safe ZIP extraction blocks: "zip slip" (../ paths), absolute paths, symlink
entries, zip bombs (huge size / extreme compression), too many files, and
password-protected archives. It never runs anything it extracts.
"""
from __future__ import annotations
import ntpath
import os
import re
import stat
import sys
import zipfile
from dataclasses import dataclass, field

RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
FOLDER_ALIASES = ("downloads", "documents", "desktop", "pictures", "music", "videos")

# Opening these with their default app would RUN code, so open_file refuses them.
EXECUTABLE_EXTS = frozenset({
    ".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".com", ".scr", ".pif", ".ps1", ".psm1",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".jar", ".dll", ".cpl", ".lnk",
    ".url", ".reg", ".inf", ".msc", ".sys", ".drv", ".ocx", ".gadget", ".application",
    ".appref-ms", ".py", ".pyw", ".sh", ".iso", ".img", ".vhd", ".vhdx", ".library-ms",
    ".settingcontent-ms", ".chm", ".docm", ".xlsm", ".pptm", ".dotm", ".xlam", ".html", ".htm",
    ".svg", ".xml", ".mht", ".mhtml",
})

MAX_ZIP_ENTRIES = 10_000
MAX_ZIP_TOTAL = 2 * 1024 ** 3        # 2 GB uncompressed
MAX_ZIP_RATIO = 200                   # per-file compression ratio (bomb check)


class ScopeError(Exception):
    """A path is outside what Nova may touch. Message is user-friendly."""


def _is_win(platform: str) -> bool:
    return platform == "win32"


def known_folders(home: str | None = None) -> dict[str, str]:
    """Real locations of your personal folders (handles OneDrive redirection on Windows)."""
    home = home or os.path.expanduser("~")
    out = {name: os.path.join(home, name.capitalize()) for name in FOLDER_ALIASES}
    if sys.platform == "win32":
        try:
            import ctypes
            import uuid
            from ctypes import wintypes
            ids = {
                "downloads": "374DE290-123F-4565-9164-39C4925E467B",
                "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
                "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
                "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
                "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
                "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
            }

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                            ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

            fn = ctypes.windll.shell32.SHGetKnownFolderPath
            for name, gid in ids.items():
                u = uuid.UUID(gid)
                g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
                p = ctypes.c_wchar_p()
                if fn(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
                    out[name] = p.value
                    ctypes.windll.ole32.CoTaskMemFree(p)
        except Exception:
            pass
    return out


@dataclass
class FileScope:
    roots: dict[str, str]                     # alias -> folder
    protected: list[str] = field(default_factory=list)
    platform: str = sys.platform

    def __post_init__(self):
        self._real_roots = {k: self._real(v) for k, v in self.roots.items()}
        self._real_protected = [self._real(p) for p in self.protected if p]

    # ---------------- helpers ----------------
    def _norm(self, p: str) -> str:
        return os.path.normcase(p) if not _is_win(self.platform) else ntpath.normcase(p)

    @staticmethod
    def _real(p: str) -> str:
        return os.path.realpath(os.path.abspath(os.path.expanduser(p)))

    def _inside(self, path: str, root: str) -> bool:
        a, b = self._norm(path), self._norm(root)
        try:
            return os.path.commonpath([a, b]) == b
        except ValueError:          # different drives
            return False

    def describe_roots(self) -> str:
        return ", ".join(f"{k.capitalize()} ({v})" for k, v in self.roots.items())

    # ---------------- main check ----------------
    def resolve(self, path: str, *, must_exist: bool = False, allow_root: bool = True) -> str:
        """Return the real absolute path, or raise ScopeError."""
        if not isinstance(path, str) or not path.strip():
            raise ScopeError("No file or folder was given.")
        raw = path.strip().strip('"').strip("'")
        if len(raw) > 1000 or "\x00" in raw or any(ord(c) < 32 for c in raw):
            raise ScopeError("That path has hidden or invalid characters.")
        if raw.startswith(("\\\\", "//")):
            raise ScopeError("I don't touch network locations.")
        if "%" in raw or "$" in raw:
            raise ScopeError("Paths with variables (% or $) aren't allowed.")

        drive, rest = ntpath.splitdrive(raw) if _is_win(self.platform) else ("", raw)
        if ":" in rest:
            raise ScopeError("That path uses a hidden data-stream trick (':'), so I won't touch it.")
        parts = [p for p in re.split(r"[\\/]+", rest) if p]
        for part in parts:
            stem = part.split(".")[0].lower()
            if stem in RESERVED_NAMES:
                raise ScopeError(f"'{part}' is a reserved Windows device name.")
            if part not in (".", "..") and part != part.rstrip(" ."):
                raise ScopeError("File names can't end with a dot or space.")

        expanded = os.path.expanduser(raw)
        if not (os.path.isabs(expanded) or (drive and _is_win(self.platform))):
            # Relative: must start with a folder alias like "Downloads/..."
            first = parts[0].lower() if parts else ""
            if first not in self.roots:
                raise ScopeError(f"Please say which folder: {', '.join(k.capitalize() for k in self.roots)}.")
            expanded = os.path.join(self.roots[first], *parts[1:])

        real = self._real(expanded)
        for prot in self._real_protected:
            if self._inside(real, prot) or self._inside(prot, real):
                raise ScopeError("That's Nova's own settings or program folder, which I'm not allowed to change.")
        root = next((r for r in self._real_roots.values() if self._inside(real, r)), None)
        if root is None:
            raise ScopeError(f"I can only work inside your personal folders: {self.describe_roots()}.")
        if not allow_root and self._norm(real) == self._norm(root):
            raise ScopeError("I won't move, rename or delete one of your main folders itself.")
        if must_exist and not os.path.exists(real):
            raise ScopeError(f"I can't find '{path}'.")
        return real

    def alias_for(self, real: str) -> str:
        for k, r in self._real_roots.items():
            if self._inside(real, r):
                rel = os.path.relpath(real, r)
                return k.capitalize() if rel == "." else os.path.join(k.capitalize(), rel)
        return real


def validate_extra_folder(path: str, home: str | None = None, protected: list[str] = ()) -> str | None:
    """Return an error message if a user-added folder is too broad or a system folder."""
    if not isinstance(path, str) or not path.strip():
        return "Empty folder."
    raw = path.strip().replace("/", "\\").lower()
    if re.fullmatch(r"[a-z]:\\?", raw) or raw in ("\\", ""):
        return "A whole drive is too broad."
    real = os.path.realpath(os.path.expanduser(path))
    home = os.path.realpath(home or os.path.expanduser("~"))
    low = ntpath.normcase(real).replace("/", "\\")
    if real in (os.path.abspath(os.sep),) or re.fullmatch(r"[a-z]:\\?", low):
        return "A whole drive is too broad."
    if os.path.normcase(real) == os.path.normcase(home):
        return "Your whole user folder is too broad (it contains app data and settings)."
    for bad in ("\\windows", "\\program files", "\\programdata", "\\appdata", "\\$recycle.bin",
                "\\system volume information", "/etc", "/usr", "/bin", "/sys", "/proc"):
        if bad in low or bad in real:
            return "System and app-data folders can't be added."
    for p in protected:
        pr = os.path.realpath(p)
        try:
            if os.path.commonpath([real, pr]) in (real, pr):
                return "That folder contains Nova's own files."
        except ValueError:
            pass
    return None


def unique_path(path: str) -> str:
    """'report.pdf' -> 'report (2).pdf' if taken."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    if os.path.isdir(path):
        base, ext = path, ""
    for i in range(2, 1000):
        cand = f"{base} ({i}){ext}"
        if not os.path.exists(cand):
            return cand
    raise ScopeError("Too many files with that name already.")


# ---------------------------------------------------------------- ZIP
@dataclass
class ZipReport:
    path: str
    entries: int = 0
    total_size: int = 0
    names: list[str] = field(default_factory=list)
    executables: list[str] = field(default_factory=list)
    top_level: set[str] = field(default_factory=set)


def _safe_member_name(name: str) -> str | None:
    """Return a cleaned relative path for a zip member, or None if it's dangerous."""
    n = name.replace("\\", "/")
    if not n or n.startswith("/") or re.match(r"^[A-Za-z]:", n) or "\x00" in n:
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    for p in parts:
        if ":" in p or p.split(".")[0].lower() in RESERVED_NAMES or p != p.rstrip(" ."):
            return None
    return "/".join(parts)


def inspect_zip(path: str) -> ZipReport:
    """Check a ZIP without extracting. Raises ScopeError on anything dangerous."""
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise ScopeError("That file isn't a valid ZIP (or it's damaged).")
    rep = ZipReport(path)
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ScopeError(f"That ZIP has over {MAX_ZIP_ENTRIES:,} files, which looks suspicious.")
        for info in infos:
            if info.flag_bits & 0x1:
                raise ScopeError("That ZIP is password-protected. Please extract it yourself.")
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ScopeError("That ZIP contains link entries that could point outside the folder, so I won't extract it.")
            clean = _safe_member_name(info.filename)
            if clean is None:
                raise ScopeError(f"That ZIP contains a dangerous path ({info.filename[:60]!r}), so I won't extract it.")
            if info.file_size > 10 * 1024 ** 2 and info.compress_size and info.file_size / info.compress_size > MAX_ZIP_RATIO:
                raise ScopeError("That ZIP looks like a 'zip bomb' (it would expand enormously), so I won't extract it.")
            rep.total_size += info.file_size
            if rep.total_size > MAX_ZIP_TOTAL:
                raise ScopeError("That ZIP would expand to more than 2 GB, which is too big for me to do safely.")
            if not clean:
                continue
            rep.entries += 1
            rep.names.append(clean)
            rep.top_level.add(clean.split("/")[0])
            if os.path.splitext(clean.lower())[1] in EXECUTABLE_EXTS and not info.is_dir():
                rep.executables.append(clean)
    return rep


def extract_zip_safely(path: str, dest: str, report: ZipReport, overwrite: bool = False,
                       cancel=None) -> list[str]:
    """Extract into dest. Returns created paths (top level first). Never follows member paths outside dest."""
    os.makedirs(dest, exist_ok=True)
    real_dest = os.path.realpath(dest)
    created: list[str] = []
    written = 0
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if cancel is not None and cancel.is_set():
                raise ScopeError("Stopped.")
            clean = _safe_member_name(info.filename)
            if not clean:
                continue
            target = os.path.realpath(os.path.join(real_dest, *clean.split("/")))
            if os.path.commonpath([target, real_dest]) != real_dest:
                raise ScopeError("Blocked a file that tried to escape the folder.")
            if info.is_dir():
                if not os.path.isdir(target):
                    os.makedirs(target, exist_ok=True)
                    created.append(target)
                continue
            if os.path.exists(target) and not overwrite:
                raise ScopeError(f"'{clean}' already exists, and you didn't approve overwriting.")
            parent = os.path.dirname(target)
            if not os.path.isdir(parent):
                os.makedirs(parent, exist_ok=True)
                created.append(parent)
            with zf.open(info) as src, open(target, "wb") as out:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > report.total_size + 1024 or written > MAX_ZIP_TOTAL:
                        raise ScopeError("The ZIP produced more data than it claimed - stopped (possible zip bomb).")
                    out.write(chunk)
            created.append(target)
    return created
