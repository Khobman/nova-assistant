# Nova — Personal Desktop Assistant (v0.3)

A local Windows assistant you can type to or talk to hands-free. It opens apps
and sites, researches questions with sources, manages your files, and carries
out multi-step tasks — telling you what it's doing and asking before anything
risky. **Everything is free**: the AI brain runs on your own PC.

Press **F1** (or click **Help**) in the app for the full guide of what it can do.

## What it can do

| | Examples | Needs the AI brain? |
|---|---|---|
| Open apps & switch windows | "open spotify", "switch to chrome" | No |
| Open sites in the right account | "open google classroom on my school account" | No |
| Search | "search for pizza near me", "play lofi on youtube" | No |
| Research with sources | "what causes the northern lights?" | Summary needs AI (without it you get top results + links) |
| Find & unzip files | "find my history essay", "extract the zip I just downloaded" | No |
| Multi-step file tasks | "find the zip I downloaded, extract it and put the files in Documents/School" | Yes |
| Move, copy, rename, delete (Recycle Bin), undo | "move my screenshots to Pictures", "undo that" | Free-form: yes |
| Hands-free | "Nova, open Spotify" | No (needs the free voice model) |

## Build the .exe (Windows)

1. Install **Python 3.10+** from python.org (tick **"Add python.exe to PATH"**).
2. Double-click **`build.bat`**. It installs packages, runs all the security tests, then builds.
3. Your app is at **`dist\Nova.exe`**.

`run_dev.bat` runs Nova from source (quick testing); `run_tests.bat` runs the tests.
Don't run Nova "as administrator" — it locks itself for safety if you do.

## Set up the free AI brain (one time, optional but recommended)

1. Install **Ollama** from [ollama.com](https://ollama.com) (free, no account).
2. Open Command Prompt and run: `ollama pull qwen2.5:7b` (about 4.7 GB, one time).
3. In Nova: **Help → Setup → Check again**. The sidebar shows "AI brain ✓".

Pick the model for your PC's memory (set `"model"` under `"ai"` in Settings, then approve):

| Model | Your PC | |
|---|---|---|
| `qwen2.5:3b` | 8 GB RAM | fastest |
| `qwen2.5:7b` | 16 GB RAM | default |
| `qwen2.5:14b` | 32 GB RAM or gaming GPU | smartest |

Nova only talks to the AI on your own PC (127.0.0.1) — nothing is sent to a paid service.

## Hands-free voice

**Help → Setup → Download voice model** (free, ~40 MB, offline), then flip **Hands-free** in the sidebar.
Say **"Nova, …"** ("Hey Nova" works too). When Nova asks you something, just answer. Say **"Nova stop"** to cancel.
Listening happens on your PC; nothing is recorded.

## Where your stuff lives

`%APPDATA%\Nova` (paste into File Explorer's address bar):
`config.json` (settings — **Settings** button), `trust.json` (what you approved), `undo.json`,
`logs\activity.log` (**Log** button checks it hasn't been tampered with), `models\` (voice model).

## Accounts, apps, folders

Edit via **Settings**, save, click **Reload**, then **Approve** in the review dialog.

```json
"accounts": {
  "personal": {"chrome_profile": "Default",   "aliases": ["personal", "my", "home", "main"]},
  "school":   {"chrome_profile": "Profile 1", "aliases": ["school", "student", "class", "edu"]}
},
"apps":  { "minecraft": {"launch": "C:/Program Files (x86)/Minecraft Launcher/MinecraftLauncher.exe", "aliases": ["mc"]} },
"sites": { "khan academy": {"url": "https://www.khanacademy.org", "default_account": "school", "aliases": ["khan"]} },
"files": { "extra_folders": ["D:/School"] }
```

**Easiest:** Help → Setup → **1. Your accounts** lists your Chrome profiles (with their emails) — pick School and Personal and click Save.
Searches and links without a named account open in `browser.default_account` (personal by default).
**Why approve?** Nova ignores settings changes it didn't see you make, so a sneaky program can't add a fake app,
point the AI somewhere else, or loosen a safety limit. If you didn't make the changes: **Reject & undo**, then run a virus scan.

## Safety at a glance

Full design and threat model: **[SECURITY.md](SECURITY.md)**.

- Every action has a risk level: **just does it** (logged, undoable) → **asks first** → **needs your click** (delete/replace) → **never**.
- Never runs programs or commands, installs software, sends messages, buys things, types passwords, or changes system settings.
- Files: only your personal folders; deletes and replaced files go to the **Recycle Bin**; **"undo that"** reverses the last change.
- Web pages can't boss the AI around: after reading the web, file changes need your typed or clicked OK.
- Blocks dangerous/lookalike links, malicious ZIPs (zip slip, zip bombs), and links to your local network.
- **Stop** / **Esc** / "Nova stop" cancels a task; **Pause** blocks everything; auto-pauses after repeated risky requests.
- Settings tamper protection, admin lock, single instance, tamper-evident activity log.

## Project layout

```
main.py                    entry point
nova/brain.py              every request -> execute_tool() (the one action path)
nova/parser.py             quick commands that work without AI
nova/agent/llm.py          free local AI (Ollama), local-only
nova/agent/agent.py        multi-step task loop + system prompt
nova/tools/                every ability: apps.py, web.py, files.py, talk.py
nova/security/             policy (tiers), guard, validators, files (sandbox+zip),
                           net (safe web), integrity, monitor, audit, environment
nova/voice/                speaking, push-to-talk, hands-free wake word, model download
nova/gui/                  main window, Help guide, dialogs, widgets
tests/                     233 tests incl. prompt-injection attacks - run before every commit
```

## Version history

Every version is saved at **github.com/Khobman/nova-assistant/commits/main**.

## Roadmap

1. **Browser control** (click, fill forms) with *sending* and *buying* as click-only actions.
2. **In-app settings screen** with approve-on-save (no more JSON).
3. **Routines** — "school mode" opens Classroom + Docs + a focus playlist.
4. **Reminders, timers, calendar.**
5. **System tray + global hotkey**; volume/media keys.
6. **Better voices** (Piper), custom wake word.
7. **Installer** and **code signing** so Windows trusts the .exe.
