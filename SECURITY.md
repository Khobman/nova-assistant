# Nova Security Design (v0.2)

This file explains what Nova protects against, how, and what it does **not**
protect against. Read it before adding features: every new feature must fit
the rules in "Adding a feature safely".

## Threat model — what could go wrong

| # | Threat | Example |
|---|--------|---------|
| T1 | Nova damages the PC by itself | A bug runs a delete command or a system tool |
| T2 | Command injection | `open notepad & del C:\*` turns text into a real command |
| T3 | Tampered settings | Something edits `config.json` to add a "helper" app that is really malware, or turns a safety limit off |
| T4 | Phishing / bad links | `youtub3.com`, `youtube.com.evil.ru`, shortened links, download links |
| T5 | Swapped programs | An approved app's .exe is replaced with something else |
| T6 | Someone else's voice | A YouTube video or another person says "open …" and "yes" |
| T7 | Runaway loops / probing | A bug or attacker fires many requests to find a gap |
| T8 | Too much power | Nova runs as Administrator, so everything it opens has full control |
| T9 | Hidden activity | Something happens and there's no trustworthy record of it |
| T10 | Browser flag injection | A profile name or URL like `--disable-web-security` changes Chrome's behaviour |

## Defences

### 1. Capabilities and risk tiers (`nova/security/policy.py`) — T1, T7
Every action is a registered capability with a tier: SAFE, LOW, MEDIUM, HIGH or
FORBIDDEN. **Unregistered = refused** (fail closed). Dangerous capabilities
(delete files, run commands, change system settings, install software, send
messages, payments, typing passwords) are pre-registered as FORBIDDEN so they
can't be added later by accident.

### 2. One gate for everything (`nova/security/guard.py`) — all
Every request passes the same checks in the same order: admin mode → kill
switch → capability → account → validators → rate limits → confirmation rules.

### 3. No shell, ever (`nova/actions.py`) — T2, T10
Programs are started with an argument **list**, never through CMD/PowerShell,
so text can't become a command. Chrome gets `--` before the URL, so nothing in
a URL can be read as a browser option. The final URL, profile name and browser
path are re-checked right before use (defence in depth).

### 4. Strict validators (`nova/security/validators.py`) — T2, T4, T5, T10
- **Links:** https only; no `user@host` tricks; no unusual ports; no raw IPs,
  `localhost` or `.local`; no punycode/non-ASCII lookalike letters; no links to
  download files (`.exe`, `.msi`, `.bat`, `.zip`, …); your blocked-domain list
  (with subdomains). Lookalikes of your saved sites (`youtub3.com`,
  `youtube-login.com`) and link shorteners are allowed **only after a warning
  and your yes**.
- **Apps:** only `.exe` files or simple app links (`spotify:`); 90 system and
  scripting tools are banned even if added to the config (cmd, PowerShell,
  regedit, diskpart, mshta, rundll32, Python…); dangerous link types are banned
  (`ms-msdt:`, `search-ms:`, `file:`…); bare names only for Windows built-ins,
  which are always run from the Windows folder (stops fake `calc.exe` files);
  no programs from Temp, Downloads, Public or network shares.
- **Searches:** length limit; hidden control and right-to-left-override
  characters refused; text is URL-encoded.
- **Profiles / browser:** profile names must look like real Chrome profile
  folders; the browser must be Chrome, Edge or Brave in Program Files/AppData.

### 5. Settings tamper protection (`nova/security/integrity.py`) — T3
Nova keeps its own record of the settings **you** approved (`trust.json`).
New or changed apps, sites, accounts, browser path and any safety setting
changes are **quarantined** — not used — until you approve them in Nova's
review dialog. Rejecting puts `config.json` back. Removing things never needs
approval (it can only make Nova do less). On first run only Nova's built-in
defaults are trusted. A corrupt `trust.json` falls back to the defaults.

`config.json` itself is type-checked: bad entries are dropped with a warning,
numbers are clamped (max 30 actions/minute no matter what), files over 256 KB
are ignored, and "confirm unknown sites" cannot be switched off.

### 6. Program fingerprints — T5
The first time an approved app (full .exe path) is opened, Nova stores its
SHA-256 fingerprint. If the file later changes, Nova warns you and asks first.
(After a normal app update you'll see this once, then it's re-saved.)

### 7. Confirmations that can't be faked — T6
- MEDIUM actions need a yes. If the request came **by voice**, a spoken "yes"
  is not accepted — click Yes or type yes.
- HIGH actions (none yet) will require a **click** on Yes.
- Each question has an ID: a yes for an old/different question is ignored.
- Questions expire after 45 seconds, and any new request cancels them.
- Before running, the action is re-checked (settings or pause may have changed).

### 8. Rate limits and anomaly auto-pause (`nova/security/monitor.py`) — T7
12 actions/minute by default (hard max 30); the same action 3× in 10 s is
refused; **3 security blocks within a minute pause Nova automatically**
(typos and "I don't know that app" don't count).

### 9. Admin lock & single instance (`nova/security/environment.py`) — T8, T7
If Nova is run as Administrator it shows a red banner and refuses every action.
Only one copy can run at a time.

### 10. Tamper-evident activity log (`nova/security/audit.py`) — T9
`%APPDATA%\Nova\logs\activity.log` records every action, block, confirmation,
pause and settings decision. Each line contains a hash of the previous one,
so the **Log** button can tell you if a line was edited or deleted. The log
rotates at 1 MB (3 old files kept). Set `log_command_text: false` to stop it
recording what you typed/said.

### 11. Kill switch
**Pause actions** button or **Esc** blocks everything instantly and cancels any
pending question.

## What Nova does NOT protect against (honest limits)

- **Malware already running on your PC as you.** It could edit both
  `config.json` and `trust.json`, or attack Windows directly. Keep Windows
  Defender on and Windows updated — that's the real defence here.
- **Websites themselves.** Nova checks the link before opening it; after that,
  Chrome's own protections (Safe Browsing) take over. Keep Chrome updated.
- **What you do in the apps** Nova opens — it only opens them.
- **Voice spoofing for LOW actions.** Anyone near your mic can ask Nova to open
  a saved site or app (harmless, but possible). Only MEDIUM+ needs a typed/click yes.
- **The speech service** — voice audio goes to Google's free speech API in this
  version. Typing never leaves your PC. (Offline speech is on the roadmap.)

## Adding a feature safely (rules for future work)

1. **Register a capability** in `policy.py` with an honest tier. If it changes
   files, settings, accounts, money or sends anything — it's HIGH or FORBIDDEN.
2. **Write a validator** for every piece of input it takes. Allowlist what's
   allowed instead of blocklisting what isn't.
3. **Never use `shell=True`, `os.system`, `eval`, or build command strings.**
4. **Everything goes through `SecurityGuard.evaluate()`** — no side doors.
5. **Settings it adds must go through the trust store** if they could make
   Nova do something new.
6. **Log it** through `AuditLog`.
7. **Add tests** to `tests/test_security.py` showing both the allowed and the
   blocked cases. Run `python -m pytest` before every commit.
8. **AI/LLM features:** a language model may only *suggest* an `Intent`. It
   must never call actions directly, and text from web pages, files or emails
   must never be treated as commands (prompt injection).
