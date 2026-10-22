# Changelog

Every version is tagged in this repo (`git checkout v0.5` gets that exact version). From 0.7.0 on, each
version is also built, signed and published automatically, and Nova offers it as an update.

The format: one `## [version]` section per release. The release pipeline uses the text of the newest
section as the release notes Nova shows you, so keep it short and in plain words.

## [0.7.0] - 2026-10-21
- **Installer.** Nova installs like a normal Windows app: Start menu and desktop shortcuts, an uninstaller,
  and an optional "start when I sign in". No administrator rights needed; your settings are kept.
- **Updates.** Nova checks for new versions once a day (or press Check now in Settings → Updates) and installs
  them with one click. Every update is digitally signed; Nova refuses anything that doesn't match its key.
- **Much better listening.** Nova now uses your real microphone, not a virtual one like SteelSeries Sonar (which
  was sending it silence). A neural speech detector ignores music and background noise, quiet voices are
  levelled up, "Nova" is recognised in all the ways Whisper writes it, and made-up or looping transcripts are
  thrown away. Settings → Listening has a mic picker with a live level meter and a "Test my voice" button.
- **Signing in to sites works.** Settings → Nova's browser opens a normal Chrome window to sign in (Google
  refused sign-in in the window Nova controls). Mid-task, Nova can hand you that window and carry on afterwards.
- **Better website navigation.** Nova can click things by name ("Add to cart"), pick from dropdowns, search the
  whole page for a button, sees which section each button belongs to, deals with pop-ups first, declines cookie
  banners for you (the private option), waits for slow pages, and changes approach when it's stuck.
- Every version is now tagged in the repo, and this changelog lists them all.

## [0.6] - 2026-10-13
- Natural offline voice (Kokoro) with 8 voices and previews.
- Talk shortcut (Ctrl+Alt+Space), follow-up listening without "Nova", interrupting with "Nova, stop".
- Timers, reminders and alarms with a corner card, snooze and missed-reminder catch-up.
- Memory ("remember that…", "call me…"), weather, "what song is this?".
- Screen awareness with a local vision model ("what does this error mean?").
- Redesign: live clock, greeting, timer and music pills, a Settings window, tray icon, start with Windows.
- Fix: programs Nova starts no longer load Nova's own copies of system DLLs.

## [0.5.1] - 2026-10-13
- Nova starts Ollama by itself when it's installed but not running, and re-checks every 30 seconds.

## [0.5] - 2026-10-13
- Spotify: play songs, artists, albums, playlists and your library; like, shuffle and repeat.
- YouTube without links ("play the second video", "the one by…"), Netflix / Disney+ / Prime Video by title,
  video controls (skip ad, captions, fullscreen, skip intro).
- Personal vocabulary: "I meant …", "when I say X I mean Y", learned names, sound-alike matching.
- Gold star app icon.

## [0.4] - 2026-10-12
- Whisper speech recognition (fast + accurate double-check), much better hands-free voice.
- Opens anything in the Start menu; searches inside apps and sites.
- Nova's own browser for website tasks; pressing buttons inside desktop apps.
- New night-sky design with the animated star.

## [0.3.3] - 2026-10-12
- Fix: the voice model download was blocked by its own safety check.

## [0.3.2] - 2026-10-12
- Account picker (school / personal Chrome profiles), wrong-account fixes, "Nova" as the wake word.

## [0.3] - 2026-10-12
- Local AI brain (Ollama) for multi-step tasks, research with sources, file management, hands-free voice,
  Help guide.

## [0.2] - 2026-10-12
- Security hardening: risk tiers, one action gate, settings tamper protection, activity log.

## [0.1] - 2026-10-12
- First prototype: window, voice, accounts, basic safety.
