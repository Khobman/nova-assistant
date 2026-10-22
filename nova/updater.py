"""Updates: Nova checks for a newer version and installs it when you click Install.

Where updates come from: the public github.com/Khobman/nova-releases repo, which holds ONLY the installers (the
code stays private). Each release has:
    latest.json      {"version", "installer", "size", "sha256", "notes", "published"}
    latest.json.sig  an Ed25519 signature of latest.json's exact bytes

Why it's safe:
  * The signature must match the public key built into Nova. The private key lives only in the release
    pipeline's secrets - so a fake or tampered release (even one uploaded to that repo) is refused.
  * The installer is downloaded only from that repo's release for the signed version, over https from GitHub's
    servers (checked on every redirect), and must match the signed size and SHA-256 exactly.
  * Only newer versions are offered (an old signed release can't be replayed to downgrade you).
  * Installing happens only when YOU click Install - never by the AI, voice, or a web page.
"""
from __future__ import annotations
import base64
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from urllib.parse import urlsplit

from .version import __version__

RELEASES_REPO = "Khobman/nova-releases"
MANIFEST_URL = f"https://github.com/{RELEASES_REPO}/releases/latest/download/latest.json"
INSTALLER_URL = "https://github.com/" + RELEASES_REPO + "/releases/download/v{version}/{name}"
# Ed25519 public key (raw, base64). The matching private key is the NOVA_SIGNING_KEY release secret.
PUBLIC_KEY = "roJMhr7tmlRzNRPyMHMuLsCUq+WyfOF6RxqyB+OyiCE="
INSTALLER_RE = re.compile(r"^Nova-Setup-\d+\.\d+(?:\.\d+)?\.exe$")
MAX_MANIFEST = 64 * 1024
MAX_INSTALLER = 900 * 1024 * 1024


class UpdateError(Exception):
    pass


@dataclass
class Update:
    version: str
    installer: str
    size: int
    sha256: str
    notes: str = ""
    published: str = ""

    @property
    def url(self) -> str:
        return INSTALLER_URL.format(version=self.version, name=self.installer)


def parse_version(v: str) -> tuple[int, ...]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", (v or "").strip())
    if not m:
        raise UpdateError(f"Unexpected version '{v}'.")
    return tuple(int(x or 0) for x in m.groups())


def newer(a: str, b: str) -> bool:
    """Is version a newer than version b?"""
    return parse_version(a) > parse_version(b)


def source_ok(url: str) -> bool:
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or u.username or u.password or u.port not in (None, 443):
        return False
    if host == "github.com":
        return u.path.startswith(f"/{RELEASES_REPO}/releases/")
    return host in ("objects.githubusercontent.com", "release-assets.githubusercontent.com")


def verify_manifest(raw: bytes, signature_b64: str, public_key: str = None) -> Update:
    """Check the signature, then read the manifest. Raises UpdateError if anything is off."""
    key = public_key or PUBLIC_KEY
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(key))
        pub.verify(base64.b64decode(signature_b64.strip()), raw)
    except InvalidSignature:
        raise UpdateError("The update's signature didn't match, so I ignored it.")
    except Exception as e:
        raise UpdateError(f"I couldn't check the update's signature ({type(e).__name__}).")
    try:
        data = json.loads(raw.decode("utf-8"))
        up = Update(str(data["version"]), str(data["installer"]), int(data["size"]), str(data["sha256"]).lower(),
                    str(data.get("notes", ""))[:4000], str(data.get("published", ""))[:40])
    except (ValueError, KeyError, TypeError):
        raise UpdateError("The update information was damaged.")
    parse_version(up.version)
    if not INSTALLER_RE.fullmatch(up.installer) or up.installer != f"Nova-Setup-{up.version}.exe":
        raise UpdateError("The update's installer name looked wrong.")
    if not re.fullmatch(r"[0-9a-f]{64}", up.sha256) or not 1_000_000 < up.size < MAX_INSTALLER:
        raise UpdateError("The update information was damaged.")
    return up


def _client():
    import httpx

    def hop(response):
        if not source_ok(str(response.url)):
            raise UpdateError("The download went somewhere unexpected, so I stopped.")
    return httpx.Client(follow_redirects=True, timeout=30, event_hooks={"response": [hop]})


def _get(client, url: str, limit: int) -> bytes:
    if not source_ok(url):
        raise UpdateError("Unexpected update address.")
    with client.stream("GET", url) as r:
        if r.status_code == 404:
            raise UpdateError("No releases are published yet.")
        if r.status_code != 200:
            raise UpdateError(f"GitHub answered with error {r.status_code}.")
        out = bytearray()
        for chunk in r.iter_bytes():
            out += chunk
            if len(out) > limit:
                raise UpdateError("The update information was unexpectedly large.")
        return bytes(out)


def check(current: str = __version__, client=None) -> Update | None:
    """The newest signed release if it's newer than this Nova, else None. Raises UpdateError."""
    own = client is None
    client = client or _client()
    try:
        raw = _get(client, MANIFEST_URL, MAX_MANIFEST)
        sig = _get(client, MANIFEST_URL + ".sig", 4096).decode("ascii", "replace")
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError(f"I couldn't reach GitHub ({type(e).__name__}). Check your internet.") from e
    finally:
        if own:
            client.close()
    up = verify_manifest(raw, sig)
    return up if newer(up.version, current) else None


def updates_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    d = os.path.join(base, "Nova", "updates")
    os.makedirs(d, exist_ok=True)
    return d


def download(up: Update, progress=lambda frac: None, cancel=None, client=None) -> str:
    """Download the installer and check it byte for byte. Returns its path."""
    folder = updates_dir()
    for old in os.listdir(folder):                       # keep only what we're about to use
        if old.endswith((".exe", ".part")):
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    final = os.path.join(folder, up.installer)
    part = final + ".part"
    own = client is None
    client = client or _client()
    h, got = hashlib.sha256(), 0
    try:
        with open(part, "wb") as out, client.stream("GET", up.url) as r:
            if r.status_code != 200:
                raise UpdateError(f"Download failed (error {r.status_code}).")
            for chunk in r.iter_bytes(1 << 20):
                if cancel is not None and cancel.is_set():
                    raise UpdateError("Download cancelled.")
                got += len(chunk)
                if got > up.size:
                    raise UpdateError("The download was bigger than the signed size, so I deleted it.")
                h.update(chunk)
                out.write(chunk)
                progress(got / up.size)
        if got != up.size or h.hexdigest() != up.sha256:
            raise UpdateError("The download didn't match its signed fingerprint, so I deleted it.")
        os.replace(part, final)
        return final
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError(f"The download stopped ({type(e).__name__}). Try again.") from e
    finally:
        if own:
            client.close()
        if os.path.exists(part):
            os.remove(part)


def verify_file(path: str, up: Update) -> bool:
    if not os.path.isfile(path) or os.path.getsize(path) != up.size:
        return False
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == up.sha256


def install(path: str, up: Update) -> None:
    """Start the (re-verified) installer. It closes Nova, updates it, and opens the new version."""
    import subprocess
    from .proc import clean_launch
    if os.path.dirname(os.path.abspath(path)) != os.path.abspath(updates_dir()) or not verify_file(path, up):
        raise UpdateError("The installer changed after it was checked, so I won't run it.")
    with clean_launch():
        subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                         close_fds=True)


def installed_copy() -> bool:
    """Is this the installed Nova (vs. a build folder or running from source)?"""
    import sys
    if not getattr(sys, "frozen", False):
        return False
    root = os.environ.get("LOCALAPPDATA", "")
    return bool(root) and os.path.abspath(sys.executable).lower().startswith(
        os.path.join(os.path.abspath(root), "programs", "nova").lower())
