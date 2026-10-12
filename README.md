# Nova — Personal Desktop Assistant (v0.2)

A local Windows assistant with a dark, modern GUI and a voice. Type or speak commands like:

- `open youtube on my personal account`
- `open google classroom on my school account`
- `open spotify`
- `search for how to solve quadratic equations`
- `play lofi beats on youtube`
- `go to wikipedia.org` (asks you first, since it's not in the saved list)
- `help`, `what time is it`

## Build the .exe (Windows)

1. Install **Python 3.10+** from python.org (tick **"Add python.exe to PATH"**).
2. Double-click **`build.bat`**. It installs packages, runs the security tests, then builds.
3. Your app is at **`dist\Nova.exe`**.

Other scripts: `run_dev.bat` runs Nova from source (quick testing), `run_tests.bat` runs the tests.

> If **PyAudio** fails to install, remove it from `requirements.txt`. Nova still works by typing; only the mic needs it.
> Don't run Nova "as administrator" — it locks itself for safety if you do.

## Where your stuff lives

Your settings, approvals and logs are in **`%APPDATA%\Nova`** (paste that into File Explorer's address bar):

- `config.json` — apps, sites, accounts, settings (the **Settings** button opens it)
- `trust.json` — what you've approved (don't edit by hand)
- `logs\activity.log` — everything Nova did or refused (the **Log** button checks it hasn't been tampered with, then opens it)

## Set up your two accounts (one-time)

Nova keeps personal and school Google accounts apart using **separate Chrome profiles**.

1. In each Chrome profile, go to `chrome://version` and look at **Profile Path**. The last folder is the profile name, e.g. `Default` or `Profile 1`.
2. Click **Settings** in Nova, put those names in, save:

```json
"accounts": {
  "personal": {"chrome_profile": "Default",   "aliases": ["personal", "my", "home", "main"]},
  "school":   {"chrome_profile": "Profile 1", "aliases": ["school", "student", "class", "edu"]}
}
```

3. Click **Reload**. Nova shows a **review dialog** listing what changed — click **Approve** (see "Why approve?" below).

## Adding apps and sites

Add them in `config.json`, then **Reload** and **Approve**. Use the app's full path (right-click its shortcut → *Open file location*):

```json
"apps": {
  "minecraft": {"launch": "C:/Program Files (x86)/Minecraft Launcher/MinecraftLauncher.exe", "aliases": ["mc"]}
},
"sites": {
  "khan academy": {"url": "https://www.khanacademy.org", "default_account": "school", "aliases": ["khan"]}
}
```

**Why approve?** Anything could edit a text file on your PC. Nova ignores new or changed entries until *you* approve them inside Nova — so a sneaky program can't add a fake "app" or switch safety off. If you see the review dialog and *didn't* make the changes, click **Reject & undo** and run a virus scan.

## Safety at a glance

Full details and the threat model are in **[SECURITY.md](SECURITY.md)**. In short:

- Only opens apps/sites you approved; never runs CMD/PowerShell or 90 other system tools; can't touch your files.
- Blocks dangerous links (non-https, download links, IP addresses, disguised links) and **warns about lookalikes** like `youtub3.com`.
- Unknown sites need your yes — and if you asked **by voice**, you must click or type yes (so a video can't approve it).
- Warns you if an app's program file changes.
- Rate limits, and **auto-pauses** if it blocks several risky requests in a row.
- **Pause** button / **Esc** = instant kill switch.
- Locks itself if run as Administrator. Only one copy runs at a time.
- Tamper-evident activity log.

## Project layout

```
main.py                  entry point
nova/gui.py              window, chat, orb, review dialog
nova/brain.py            request -> security check -> action -> reply
nova/parser.py           understands commands (rule-based for now)
nova/actions.py          opens apps/sites (no shell, re-checks everything)
nova/voice.py            text-to-speech and microphone
nova/config.py           settings: defaults, validation, limits
nova/security/
    policy.py            capabilities + risk tiers (register new features here)
    guard.py             the single gate every action passes through
    validators.py        link / app / browser / search checks
    integrity.py         settings tamper protection + program fingerprints
    monitor.py           rate limits, repeat guard, auto-pause
    audit.py             tamper-evident log
    environment.py       admin check, single instance
tests/                   132 tests - run before every commit
```

## Version history

This folder is a git repository. Each version is a commit, and releases are tagged (`v0.1`, `v0.2`).
Open the folder in **GitHub Desktop** → **History** tab to see every version and what changed.

## Roadmap

1. **Smarter understanding** — local LLM (Ollama) that only *suggests* intents; the security gate still decides.
2. **In-app settings screen** with approve-on-save (no more editing JSON).
3. **Wake word** ("Hey Nova") and **offline speech** (Vosk/Whisper), nicer voices (Piper).
4. **Routines** — "school mode" opens Classroom + Docs + a focus playlist.
5. **Auto-discover apps** from the Start Menu (each still needs approval).
6. **System tray + global hotkey**.
7. **Window/media control** — volume, play/pause, minimise (new capabilities with tiers).
8. **Installer** (Inno Setup) and **code signing** so Windows trusts the .exe.
