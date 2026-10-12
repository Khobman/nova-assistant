# Nova — Personal Desktop Assistant (Prototype v0.1)

A local Windows assistant with a dark, modern GUI and a voice. Type or speak commands like:

- `open youtube on my personal account`
- `open google classroom on my school account`
- `open spotify`
- `search for how to solve quadratic equations`
- `play lofi beats on youtube`
- `go to wikipedia.org` (asks you first, since it's not in the saved list)
- `help`, `what time is it`

## Build the .exe (Windows)

1. Install **Python 3.10+** from python.org (tick **"Add python.exe to PATH"** during install).
2. Unzip this folder somewhere (e.g. `Documents\nova-assistant`).
3. Double-click **`build.bat`**. It takes a few minutes.
4. Your app is at **`dist\Nova.exe`**. Pin it to the taskbar if you like.

To test changes without rebuilding, double-click `run_dev.bat`.

> If `pip install` fails on **PyAudio**, run `pip install pipwin` then `pipwin install pyaudio`, or just remove
> PyAudio from `requirements.txt`. Nova still works by typing; only the mic button needs it.

## Set up your two accounts (one-time)

Nova keeps your personal and school Google accounts apart by using **separate Chrome profiles**.

1. In Chrome, make sure you have one profile signed into your personal account and another signed into your school account.
2. In each profile, go to `chrome://version` and look at **Profile Path**. The last folder is the profile name, e.g. `Default` or `Profile 1`.
3. Open `config.json` (Nova's **Settings** button opens it) and put those names in:

```json
"accounts": {
  "personal": {"chrome_profile": "Default",   "aliases": ["personal", "my", "home", "main"]},
  "school":   {"chrome_profile": "Profile 1", "aliases": ["school", "student", "class", "edu"]}
}
```

Restart Nova after editing. Sites also have a `default_account`, so `open classroom` goes to school automatically.

## Adding apps and sites

Everything Nova can open is listed in `config.json`. To add an app, find its .exe path (right-click the shortcut → *Open file location*):

```json
"apps": {
  "minecraft": {"launch": "C:/Program Files (x86)/Minecraft Launcher/MinecraftLauncher.exe", "aliases": ["mc"]}
}
```

Many apps also support a link-style launch (`spotify:`, `discord:`, `steam:`).

## Safety features

| Protection | What it does |
|---|---|
| Allowlist only | Nova can only open apps and sites listed in `config.json`. |
| No command line | Commands never go through CMD/PowerShell, so text can't become a harmful command. |
| No file access | The prototype can't delete, move, edit or download anything. |
| Banned system tools | `cmd`, `powershell`, `regedit`, `diskpart`, `shutdown`, scripts (`.bat`, `.vbs`) etc. are refused — even if added to the config. |
| Secure links only | Only `https://` links; `file:`, `javascript:` and disguised links are blocked. You can add `blocked_domains`. |
| Ask first | Unknown websites need your Yes. Set `confirm_before_opening_apps: true` to confirm apps too. |
| Rate limit | Max 12 actions per minute, so a runaway loop can't spam your PC. |
| Kill switch | **Pause actions** button (or **Esc**) blocks everything instantly. |
| Activity log | Every request, including blocked ones, is saved to `logs\actions.log`. |

## Project layout

```
main.py            entry point
nova/gui.py        window, chat bubbles, animated orb, mic button
nova/brain.py      handles a request: parse -> safety check -> act -> reply
nova/parser.py     understands commands (rule-based for now)
nova/safety.py     all safety rules
nova/actions.py    actually opens apps/sites
nova/voice.py      text-to-speech and microphone
nova/config.py     settings + defaults
tests/test_core.py run: python tests/test_core.py
```

## Roadmap to the "perfect" version

1. **Smarter understanding** — plug a local LLM (Ollama + Llama/Qwen) into `parser.py` so it understands any phrasing. It must output the same `Intent` objects, so safety stays in charge.
2. **Wake word** — "Hey Nova" hands-free (openWakeWord / Porcupine).
3. **Offline speech** — swap Google speech for Vosk or Whisper in `voice.py`.
4. **Nicer voices** — Piper TTS for natural offline voices.
5. **Settings screen** — edit apps/sites/accounts inside the GUI instead of `config.json`.
6. **Routines** — "school mode" opens Classroom + Docs + a focus playlist in one command.
7. **Auto-discover apps** — scan the Start Menu so you don't add apps by hand.
8. **System tray + global hotkey** — Nova lives in the tray; Ctrl+Space to summon.
9. **Window control** — minimise/close apps, volume, media keys (each added to the safety allowlist).
10. **Installer** — Inno Setup installer with Start Menu shortcut and auto-start option.
