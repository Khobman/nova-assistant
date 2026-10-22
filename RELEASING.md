# Releasing a new version of Nova

1. Make the changes and add a section at the top of `CHANGELOG.md`:
   ```
   ## [0.7.1] - 2026-10-22
   - Short, plain-words list of what changed (Nova shows this as "What's new").
   ```
2. Set the same number in `nova/version.py`.
3. Merge to `main`. The **release** workflow then, by itself:
   tests → builds `Nova.exe` → self-checks it → builds `Nova-Setup-0.7.1.exe` (Inno Setup) →
   signs `latest.json` → tags the commit `v0.7.1` → publishes the release here and in
   **Khobman/nova-releases**. Installed copies of Nova offer it within a day (or on "Check now").

Nothing happens if the version in `nova/version.py` is already tagged, so ordinary pushes don't release.

## One-time setup (already done once)

Repository secrets (Settings → Secrets and variables → Actions):

| Secret | What it is |
|---|---|
| `NOVA_SIGNING_KEY` | The private update-signing key (Ed25519, base64). Its public half is in `nova/updater.py`. Keep a backup somewhere safe - without it, new releases can't be signed for installed copies. |
| `NOVA_RELEASES_TOKEN` | A fine-grained GitHub token with **Contents: Read and write** on `Khobman/nova-releases` only. Lets the workflow publish there. Renew it before it expires. |

The installer script is `installer/nova.iss`; the build recipe is `tools/build_exe.py` (also used by `build.bat` and CI).
