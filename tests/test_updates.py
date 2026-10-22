"""v0.7: signed updates - nothing unsigned, tampered, older, or from elsewhere is ever installed."""
import base64
import hashlib
import json
import os

import pytest

from nova import updater
from nova.updater import Update, UpdateError


def keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw,
                                                       serialization.PublicFormat.Raw)).decode()
    return k, pub


def manifest(version="0.7.1", data=b"x" * 2_000_000, **over):
    m = {"version": version, "installer": f"Nova-Setup-{version}.exe", "size": len(data),
         "sha256": hashlib.sha256(data).hexdigest(), "notes": "- Better voice", "published": "2026-10-21"}
    m.update(over)
    return json.dumps(m).encode()


def sign(k, raw):
    return base64.b64encode(k.sign(raw)).decode()


def test_versions():
    assert updater.newer("0.7.1", "0.7.0") and updater.newer("0.10", "0.9.9") and updater.newer("1.0", "0.99")
    assert not updater.newer("0.6", "0.7.0") and not updater.newer("0.7.0", "0.7")
    with pytest.raises(UpdateError):
        updater.parse_version("0.7.0-beta; rm -rf")


def test_built_in_key_is_a_real_key():
    assert len(base64.b64decode(updater.PUBLIC_KEY)) == 32


def test_only_github_release_addresses():
    ok = updater.source_ok
    assert ok("https://github.com/Khobman/nova-releases/releases/latest/download/latest.json")
    assert ok("https://release-assets.githubusercontent.com/github-production-release-asset/1/2")
    assert ok("https://objects.githubusercontent.com/x")
    assert not ok("http://github.com/Khobman/nova-releases/releases/latest/download/latest.json")      # no https
    assert not ok("https://github.com/someone-else/nova-releases/releases/download/v1/x.exe")         # other repo
    assert not ok("https://github.com/Khobman/nova-assistant/archive/main.zip")                        # not releases
    assert not ok("https://github.com.evil.example/Khobman/nova-releases/releases/x")
    assert not ok("https://user:pw@github.com/Khobman/nova-releases/releases/x")


def test_signed_manifest_is_accepted_and_anything_else_refused():
    k, pub = keypair()
    raw = manifest()
    up = updater.verify_manifest(raw, sign(k, raw), pub)
    assert up.version == "0.7.1" and up.url.endswith("/releases/download/v0.7.1/Nova-Setup-0.7.1.exe")
    tampered = raw.replace(b'"0.7.1"', b'"0.7.2"', 1)
    with pytest.raises(UpdateError, match="signature"):
        updater.verify_manifest(tampered, sign(k, raw), pub)
    other, _ = keypair()
    with pytest.raises(UpdateError, match="signature"):
        updater.verify_manifest(raw, sign(other, raw), pub)              # signed by someone else's key
    with pytest.raises(UpdateError):
        updater.verify_manifest(raw, "not-base64!!", pub)


def test_signed_but_odd_manifests_are_refused():
    k, pub = keypair()
    for raw in (manifest(installer="evil.exe"), manifest(installer="Nova-Setup-0.7.1.exe.bat"),
                manifest(installer="../Nova-Setup-0.7.1.exe"), manifest(sha256="abc"), manifest(size=10)):
        with pytest.raises(UpdateError):
            updater.verify_manifest(raw, sign(k, raw), pub)


class FakeResp:
    def __init__(self, body, status=200, url="https://github.com/Khobman/nova-releases/releases/x"):
        self.body, self.status_code, self.url = body, status, url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_bytes(self, n=65536):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]


class FakeClient:
    def __init__(self, files):
        self.files, self.urls = files, []

    def stream(self, method, url):
        self.urls.append(url)
        if url not in self.files:
            return FakeResp(b"", 404)
        return FakeResp(self.files[url])

    def close(self):
        pass


def test_check_offers_only_newer_signed_versions(monkeypatch):
    k, pub = keypair()
    monkeypatch.setattr(updater, "PUBLIC_KEY", pub)
    raw = manifest("0.7.1")
    client = FakeClient({updater.MANIFEST_URL: raw, updater.MANIFEST_URL + ".sig": sign(k, raw).encode()})
    assert updater.check("0.7.0", client).version == "0.7.1"
    assert updater.check("0.7.1", client) is None                     # same version: nothing
    assert updater.check("0.8.0", client) is None                     # an older signed release can't downgrade you
    with pytest.raises(UpdateError, match="No releases"):
        updater.check("0.7.0", FakeClient({}))


def test_download_must_match_signed_fingerprint(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    data = b"MZ" + os.urandom(1_500_000)
    up = Update("0.7.1", "Nova-Setup-0.7.1.exe", len(data), hashlib.sha256(data).hexdigest())
    path = updater.download(up, client=FakeClient({up.url: data}))
    assert open(path, "rb").read() == data and updater.verify_file(path, up)
    swapped = b"MZ" + os.urandom(1_500_000)
    with pytest.raises(UpdateError, match="fingerprint"):
        updater.download(up, client=FakeClient({up.url: swapped}))
    with pytest.raises(UpdateError, match="bigger"):
        updater.download(up, client=FakeClient({up.url: data + b"extra"}))
    assert not [f for f in os.listdir(updater.updates_dir()) if f.endswith(".part")]


def test_install_rechecks_the_file(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    data = b"MZ" + os.urandom(1_200_000)
    up = Update("0.7.1", "Nova-Setup-0.7.1.exe", len(data), hashlib.sha256(data).hexdigest())
    path = os.path.join(updater.updates_dir(), up.installer)
    with open(path, "wb") as f:
        f.write(data[:-1] + b"!")                           # changed after the check
    with pytest.raises(UpdateError, match="changed"):
        updater.install(path, up)
    other = tmp_path / "Nova-Setup-0.7.1.exe"
    other.write_bytes(data)
    with pytest.raises(UpdateError):
        updater.install(str(other), up)                     # not in Nova's own updates folder


def test_release_notes_come_from_the_changelog():
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
    from release_manifest import notes_for
    from nova.version import __version__
    assert "Installer" in notes_for(__version__)
    with pytest.raises(SystemExit):
        notes_for("9.9.9")


def test_release_manifest_round_trip(monkeypatch, tmp_path):
    """What the pipeline signs is exactly what installed copies accept."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
    import release_manifest
    from cryptography.hazmat.primitives import serialization
    from nova.version import __version__
    k, pub = keypair()
    monkeypatch.setattr(updater, "PUBLIC_KEY", pub)
    priv = base64.b64encode(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                            serialization.NoEncryption())).decode()
    monkeypatch.setenv("NOVA_SIGNING_KEY", priv)
    inst = tmp_path / f"Nova-Setup-{__version__}.exe"
    inst.write_bytes(b"MZ" + os.urandom(1_100_000))
    release_manifest.main(str(inst), str(tmp_path / "out"))
    raw = (tmp_path / "out" / "latest.json").read_bytes()
    up = updater.verify_manifest(raw, (tmp_path / "out" / "latest.json.sig").read_text())
    assert up.version == __version__ and up.size == inst.stat().st_size
    # a key that doesn't match the one built into Nova is refused at release time
    other, _ = keypair()
    monkeypatch.setenv("NOVA_SIGNING_KEY", base64.b64encode(other.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())).decode())
    with pytest.raises(UpdateError):
        release_manifest.main(str(inst), str(tmp_path / "out2"))


def test_update_command_opens_settings_never_installs(make_assistant):
    from conftest import FakeChannel
    a = make_assistant()
    ch = FakeChannel()
    a.run("update yourself", ch)
    assert ch.messages[-1][0] == "updates" and "needs your click" in ch.last
    assert "install_update" not in a.toolbox.tools                     # the AI has no way to install software
