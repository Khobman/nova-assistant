"""Makes latest.json + latest.json.sig for a release (run by the release pipeline).

    NOVA_SIGNING_KEY=<base64 private key> python tools/release_manifest.py dist/Nova-Setup-0.7.0.exe dist/

Refuses to sign if the key doesn't match the public key built into Nova (so a release can never go out that
installed copies would reject).
"""
import base64
import datetime
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def notes_for(version: str) -> str:
    text = open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()
    m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    if not m:
        raise SystemExit(f"CHANGELOG.md has no section for {version} - add one before releasing.")
    return m.group(1).strip()


def main(installer: str, out_dir: str) -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from nova import updater
    from nova.version import __version__ as version
    name = os.path.basename(installer)
    if name != f"Nova-Setup-{version}.exe":
        raise SystemExit(f"Installer is {name}, expected Nova-Setup-{version}.exe")
    h = hashlib.sha256()
    with open(installer, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    manifest = {"version": version, "installer": name, "size": os.path.getsize(installer), "sha256": h.hexdigest(),
                "notes": notes_for(version), "published": datetime.datetime.now(datetime.timezone.utc).strftime(
                    "%Y-%m-%d")}
    raw = json.dumps(manifest, indent=1).encode("utf-8")
    secret = os.environ.get("NOVA_SIGNING_KEY", "").strip()
    if not secret:
        raise SystemExit("NOVA_SIGNING_KEY isn't set - add it as a GitHub Actions secret.")
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(secret))
    sig = base64.b64encode(key.sign(raw)).decode()
    updater.verify_manifest(raw, sig)               # same check installed copies do
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "latest.json"), "wb") as f:
        f.write(raw)
    with open(os.path.join(out_dir, "latest.json.sig"), "w") as f:
        f.write(sig + "\n")
    with open(os.path.join(out_dir, "release-notes.md"), "w", encoding="utf-8") as f:
        f.write(manifest["notes"] + "\n")
    print(json.dumps({k: v for k, v in manifest.items() if k != "notes"}))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
