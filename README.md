# Nova — Personal Desktop Assistant

A Windows assistant you can type to or talk to hands-free. It opens any app on
your PC, searches inside apps and sites, navigates websites, presses buttons
inside apps, researches questions with sources, manages your files, and
carries out multi-step tasks — telling you what it's doing and asking before
anything risky. It sets timers, reminders and alarms, remembers what you tell it, looks at your screen when
you ask, and talks back in a natural voice. **Everything is free and runs on your PC**: the AI brain and
screen reading (Ollama), speech recognition (Whisper) and the voice (Kokoro) are all offline.

Press **F1** (or **Help**) in the app for the full guide.

## What it can do

| | Say or type | Needs the AI brain? |
|---|---|---|
| Look at your screen | "what does this error mean?", "summarize this page", "explain this question" | Needs the free screen model |
| Timers, reminders, alarms | "pizza timer for 12 minutes", "remind me to call mom in 20 minutes", "wake me up at 7", "how much time is left" | No |
| Memory | "remember that my math test is on Friday", "call me Khub", "when is my math test?", "what do you remember about me" | No |
| Weather | "what's the weather", "will it rain tomorrow", "do I need a jacket" | No |
| What's playing | "what song is this?" | No |
| Spotify: songs, artists, albums, playlists | "play God's Plan by Drake", "play Kendrick Lamar", "play my liked songs", "play my Current playlist" | No |
| Spotify buttons | "like this song", "turn on shuffle", "repeat this song" | No |
| YouTube without links | "play how black holes form on YouTube", "play the second video", "the one by Veritasium" | No |
| Netflix / Disney+ / Prime Video | "watch Stranger Things on Netflix" | No |
| Video controls | "skip the ad", "full screen", "turn on captions", "skip intro", "next episode" | No |
| Open any app in your Start menu | "open photoshop", "launch OBS", "play minecraft" | No |
| Open sites in the right account | "open classroom on my school account" | No |
| Search inside apps and sites | "search drake on spotify", "look up earbuds on amazon", "show me pictures of red pandas" | No |
| Music and volume | "pause", "next song", "turn the volume up" | No |
| Windows Settings pages | "open bluetooth settings" (Nova opens it; you change things) | No |
| Navigate websites | "go to wikipedia and summarize the article on volcanoes", "find a video about black holes on youtube and play it" | Yes |
| Use buttons inside apps | "open spotify and search for lofi" | Yes |
| Research with sources | "what causes the northern lights?" | Summary needs AI |
| Files | "find my history essay", "extract the zip I just downloaded", "undo that" | Simple ones: no |
| Hands-free | "Nova, open Spotify" | No (needs the free speech models) |

## Install

Download the newest **Nova-Setup-x.y.z.exe** from **[github.com/Khobman/nova-releases/releases](https://github.com/Khobman/nova-releases/releases)**
and run it. No administrator rights needed. After that Nova updates itself: it checks once a day and shows a
banner when a new version is ready (or Settings → Updates → Check now). Every update is signed, and Nova
refuses anything that doesn't carry its signature. Your settings, memories and reminders are kept.

## Build it yourself (Windows)

1. Install **Python 3.10+** from python.org (tick **"Add python.exe to PATH"**).
2. Double-click **`build.bat`**. It installs packages, runs the tests, builds, then self-checks the build.
3. The app is **`dist\Nova\Nova.exe`**. Don't run Nova "as administrator" — it locks itself.

Releasing a new version is described in **[RELEASING.md](RELEASING.md)**. All versions: **[CHANGELOG.md](CHANGELOG.md)**.

## One-time setup (Settings, top right)

1. **Accounts** — pick which Chrome profile is School and which is Personal.
2. **AI brain** — install [Ollama](https://ollama.com), then click *Install model* (qwen2.5:7b, about 4.7 GB).
   Nova starts Ollama by itself if it isn't running.
3. **Listening** — click *Download* (about 530 MB once: a tiny "Nova" listener + Whisper).
4. **Voice** — click *Download natural voice* (197 MB), then pick a voice. ▶ Listen previews each one.
5. **Screen** — click *Install* (qwen3-vl:4b-instruct, about 3.3 GB) so Nova can look at your screen.

## Talking to Nova

- **Talk shortcut:** press **Ctrl+Alt+Space** in any app and speak — no "Nova" needed. Change it in Settings → Listening.
- **Hands-free:** switch it on at the top and start with **"Nova, …"** in one breath ("Nova, open YouTube").
- **Keep talking:** after Nova answers something you said, keep going for a few seconds without "Nova".
- **Interrupt:** "Nova, stop" cuts Nova off mid-sentence; "Nova, …" asks something else.
- In the window: the mic button or **Ctrl+Space**. What Nova heard appears under the star.

## Timers, reminders and alarms

They go off with a chime and a card in the corner of your screen (say "stop" or "snooze", or click). Closing
the window keeps Nova running by the clock (tray), so they still go off; anything missed while Nova was
closed is shown when it starts. Settings → Startup can start Nova with Windows. Reminders only show and say
their text — they never run commands.

## Your screen

"What's on my screen?" takes a screenshot of the window you're using (not Nova's) and the vision model in
Ollama on your PC answers. Nothing is saved or uploaded; password managers and sign-in windows are never
captured. Say "the whole screen" to include everything.

## Fixing what Nova hears

Say **"I meant …"** after a mishearing ("I meant Spotify") — Nova redoes the command and remembers the fix.
Teach it directly: **"when I say Mia I mean Maya"**. Names you play (songs, artists, shows) are learned
automatically and given to Whisper as hints, so it spells them right next time. Sound-alike matching means
"billy eyelash" still finds Billie Eilish. Stored in `%APPDATA%\Nova\vocab.json`.

## Spotify

Nova uses the Spotify app and presses its real buttons (it starts Spotify with accessibility switched on so
it can see them). If Spotify was already open the normal way, Nova asks once to restart it.

## Nova's browser

YouTube, Netflix, Disney+ and Prime Video (and website tasks) happen in **Nova's own browser window** (your installed Chrome, or Edge, with a separate
Nova profile). Your normal Chrome can't be driven while it's open, and keeping them apart is safer.
Sign in to the sites you want in Nova's window once (Setup has buttons for YouTube and Netflix); it remembers.
Nova never types passwords. Say "open youtube on my personal account" to use your normal Chrome instead.

## Where your stuff lives

`%APPDATA%\Nova`: `config.json` (settings), `trust.json` (what you approved), `undo.json`,
`reminders.json`, `memory.json` (Settings → Memory shows and deletes it),
`logs\activity.log` (⋯ → Activity log checks it hasn't been tampered with), `models\` (speech models),
`browser\` (Nova's browser profile).

**Why approve settings changes?** Nova ignores changes it didn't see you make, so a sneaky program can't add a
fake app, point the AI somewhere else, or loosen a safety limit. If you didn't make them: **Reject & undo**.

## Safety at a glance

Full design and threat model: **[SECURITY.md](SECURITY.md)**.

- Risk levels: **just does it** (logged, undoable) → **asks first** → **needs your click** → **never**.
- **Send, Post, Buy, Pay, Delete, Install** buttons (on websites and in apps) and **Enter in chat apps** only happen after you **click Allow**.
- Never runs commands or scripts, installs software, types passwords or card numbers, or changes system settings.
- Never controls terminals, PowerShell, File Explorer, the Run box, Start menu, code editors, Task Manager, Settings, or password managers.
- Web pages and app text can't boss the AI around: after reading them, anything Nova types or changes asks first.
- Files: only your personal folders; deletes go to the **Recycle Bin**; **"undo that"** reverses the last change.
- Blocks lookalike links, malicious ZIPs, downloads in Nova's browser, and anything on your local network.
- **Stop** / **Esc** / "Nova, stop" cancels; **Pause** blocks everything; auto-pause after repeated risky requests.

## Project layout

```
main.py                 entry point (+ --selftest for build checks)
nova/brain.py           every request -> execute_tool() (the one action path)
nova/parser.py          instant commands (no AI) ; nova/understand.py  forgiving name matching
nova/catalog.py         Start menu apps          ; nova/browser.py     Nova's browser (Playwright)
nova/desktop.py         app control (UI Automation) with its hard limits
nova/media/             Spotify, YouTube, Netflix control + result matching ; nova/vocab.py  learned words
nova/agent/             local AI (Ollama) + multi-step task loop
nova/tools/             every ability: apps, search, browse, desktop, web, files, talk
nova/security/          tiers, guard, validators, file sandbox, safe web, integrity, audit
nova/voice/             Whisper speech-to-text, Kokoro voice, "Nova" listener, sentence detection, downloads
nova/reminders.py       timers/reminders/alarms + time phrases ; nova/memory.py  what you asked Nova to remember
nova/screen.py          screenshots ; nova/agent/vision.py  the local screen model ; nova/hotkey.py  talk shortcut
nova/gui/               main window, the star, Settings, alert cards, tray, Help guide, dialogs
tests/                  430+ tests incl. a real browser and prompt-injection attacks
```

## Version history

Every version is tagged in this repo (`git checkout v0.5` gets that version) and listed in
[CHANGELOG.md](CHANGELOG.md).

## Roadmap

1. **Routines** — "gaming mode", "study mode", "goodnight", and your own.
2. **Google Classroom and Calendar** — "what's due this week?", heads-up the night before.
3. **Morning brief**, phone control, Razer Chroma lighting, smart file search.
4. Code signing (so Windows SmartScreen recognises Nova's installer).
