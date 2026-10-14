"""Real-hardware checks for Windows CI (not part of the normal test run).

  python tests/ci_windows_real.py speech   - Windows' own voice speaks commands into WAV files, then Nova's
                                             real pipeline (segmenter -> 'Nova' gate -> Whisper -> parser)
                                             must understand them
  python tests/ci_windows_real.py apps     - app control on a real Notepad window
"""
import os
import sys
import tempfile
import time
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DATA = os.environ.get("NOVA_CI_DATA", os.path.join(tempfile.gettempdir(), "nova-ci"))

PHRASES = [
    ("Nova, open YouTube.", "media_site", "youtube"),
    ("Nova, open Spotify.", "open_app", "spotify"),
    ("Nova, open Google Classroom on my school account.", "open_site", "google classroom"),
    ("Nova, search for lo-fi music on YouTube.", "youtube_search", None),
    ("Nova, search Drake on Spotify.", "search_in", None),
    ("Nova, what windows are open?", "list_windows", None),
    ("Nova, next song.", "media", "next"),
    ("Nova, turn the volume up.", "media", "volume_up"),
    ("Nova, play God's Plan by Drake.", "spotify_play", None),
    ("Nova, play my liked songs.", "spotify_play", None),
    ("Nova, play the second video.", "pick_on_page", None),
    ("Nova, watch Stranger Things on Netflix.", "stream_play", "stranger things"),
    ("Nova, skip the ad.", "video_control", "skip_ad"),
    ("Nova, turn on shuffle.", "spotify_control", "shuffle_on"),
    ("Nova, set a timer for ten minutes.", "set_timer", None),
    ("Nova, remind me to call mom in twenty minutes.", "set_reminder", None),
    ("Nova, what's on my screen?", "look_at_screen", None),
    ("Nova, what's the weather tomorrow?", "weather", None),
]


def say_to_wav(text: str, path: str) -> None:
    """Windows' built-in voice speaks straight into a 16 kHz mono WAV file."""
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    fmt = win32com.client.Dispatch("SAPI.SpAudioFormat")
    fmt.Type = 18                                      # SAFT16kHz16BitMono
    stream = win32com.client.Dispatch("SAPI.SpFileStream")
    stream.Format = fmt
    stream.Open(path, 3)                               # create for writing
    voice = win32com.client.Dispatch("SAPI.SpVoice")
    voice.AudioOutputStream = stream
    voice.Rate = 0
    voice.Speak(text)
    stream.Close()


def to_16k_mono(path: str) -> bytes:
    with wave.open(path) as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    assert width == 2, width
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    if rate != 16000:
        n = int(len(a) * 16000 / rate)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
    return a.astype(np.int16).tobytes()


def speech() -> int:
    from nova.config import DEFAULT_CONFIG
    from nova.parser import parse
    from nova.voice import models
    from nova.voice.handsfree import HandsFree
    from nova.voice.segmenter import Segmenter
    from nova.voice.stt import SpeechRecognizer, Transcriber, build_prompt
    from vosk import Model, SetLogLevel

    os.makedirs(DATA, exist_ok=True)
    t0 = time.time()
    models.download_all(DATA, "auto")
    print(f"models ready in {time.time() - t0:.0f}s")
    SetLogLevel(-1)
    gate = Model(models.model_dir(DATA))
    quick = {"open_site", "open_app", "search", "youtube_search", "search_in", "media", "settings", "switch",
             "list_windows", "chat", "undo", "extract_latest_zip", "open_folder", "find_files",
                 "media_site", "spotify_play", "spotify_control", "youtube_play", "stream_play", "pick_on_page",
                 "video_control", "correction", "teach", "set_timer", "set_reminder", "set_alarm", "list_reminders",
                 "cancel_reminder", "remember", "recall", "forget_memory", "look_at_screen", "weather", "now_playing"}

    def is_simple(text):
        from nova.voice.handsfree import split_wake
        found, rest = split_wake(text)
        return parse(rest if found else text, DEFAULT_CONFIG).kind in quick
    tr = SpeechRecognizer(Transcriber(models.whisper_dir(DATA, "base.en")),
                          Transcriber(models.whisper_dir(DATA, "small.en")), "auto", is_simple)
    assert tr.load(), tr.error
    cfg = DEFAULT_CONFIG
    prompt = build_prompt(list(cfg["sites"]) + list(cfg["apps"]))
    failures = 0
    for i, (text, kind, target) in enumerate(PHRASES):
        wav = os.path.join(DATA, f"p{i}.wav")
        say_to_wav(text, wav)
        pcm = to_16k_mono(wav)
        a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        print(f"   audio: {len(a) / 16000:.1f}s, loudness {np.sqrt(np.mean(a * a)) if len(a) else 0:.0f}")
        with wave.open(os.path.join(DATA, f"p{i}_16k.wav"), "wb") as w:     # for the packaged-app self-test
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(pcm)
        # put it in a realistic stream: quiet room noise, the sentence, quiet again
        rng = np.random.default_rng(i)
        noise = lambda s: rng.normal(0, 80, int(16000 * s)).astype(np.int16).tobytes()  # noqa: E731
        seg = Segmenter()
        utts = []
        stream = noise(1.0) + pcm + noise(1.2)
        for j in range(0, len(stream), 3200):
            utts += seg.feed(stream[j:j + 3200])
        got = []
        hf = HandsFree(None, on_command=got.append, transcriber=tr, prompt=lambda: prompt,
                       on_heard=lambda t, ok: print(f"   heard: {t!r}"))
        t1 = time.time()
        for u in utts:
            hf._handle_audio(u, gate)
        dt = time.time() - t1
        cmd = got[0] if got else ""
        intent = parse(cmd, cfg) if cmd else None
        ok = bool(intent) and intent.kind == kind and (target is None or intent.target == target)
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {text!r} -> {cmd!r} -> {intent.kind if intent else None} "
              f"{intent.target if intent else ''}  ({len(utts)} utterance(s), {dt:.1f}s, {tr.last_model} model)")
    print(f"{len(PHRASES) - failures}/{len(PHRASES)} understood")
    return 1 if failures > 1 else 0           # allow one slip from the robotic test voice


def voice() -> int:
    """Nova's natural voice says commands; Nova's own ears (Whisper) must understand them."""
    from nova.config import DEFAULT_CONFIG
    from nova.parser import parse
    from nova.voice import models
    from nova.voice.stt import Transcriber, build_prompt
    from nova.voice.tts import NeuralSpeaker
    os.makedirs(DATA, exist_ok=True)
    t0 = time.time()
    models.download_kokoro(DATA)
    print(f"voice model ready in {time.time() - t0:.0f}s")
    sp = NeuralSpeaker(models.kokoro_dir(DATA), "george")
    sp._ready.wait(120)
    assert sp.neural, sp.error
    ears = Transcriber(models.whisper_dir(DATA, "small.en"))
    assert ears.load(), ears.error
    prompt = build_prompt(list(DEFAULT_CONFIG["sites"]) + list(DEFAULT_CONFIG["apps"]))
    fails = 0
    for text, kind in [("Set a timer for ten minutes.", "set_timer"), ("Play Blinding Lights by The Weeknd.", "spotify_play"),
                       ("What does this error mean?", "look_at_screen"), ("Remind me to stretch in an hour.", "set_reminder")]:
        for v in ("george", "heart"):
            t1 = time.time()
            audio, sr = sp.synth(text, v)
            synth = time.time() - t1
            a16 = np.interp(np.linspace(0, len(audio) - 1, int(len(audio) * 16000 / sr)), np.arange(len(audio)), audio)
            pcm = (np.clip(a16, -1, 1) * 32767).astype(np.int16).tobytes()
            heard = ears.transcribe(pcm, prompt)
            got = parse(heard, DEFAULT_CONFIG).kind
            ok = got == kind
            fails += not ok
            print(f"{'PASS' if ok else 'FAIL'}  [{v}] {text!r} -> made {len(audio) / sr:.1f}s audio in {synth:.2f}s -> "
                  f"heard {heard!r} -> {got}")
    sp.stop()
    return 1 if fails > 1 else 0


def apps() -> int:
    import subprocess
    from nova.desktop import DesktopSession
    from nova import winctl
    p = subprocess.Popen(["notepad.exe"])
    try:
        time.sleep(3)
        s = DesktopSession(own_pid=-1)
        snap = s.look("notepad")
        print("window:", snap["title"], snap["process"], "items:", len(snap["items"]))
        for it in snap["items"][:15]:
            print("  ", it)
        edit = next((i for i in snap["items"] if i["editable"]), None)
        assert edit, "no editable box found in Notepad"
        s.type(edit["id"], "Hello from Nova CI")
        time.sleep(1)
        snap2 = s.look("notepad")
        print("after typing, title:", snap2["title"])
        wins = winctl.list_windows()
        assert any("notepad" in w.process for w in wins)
        # safety: the console running this script must be refused
        bad = [w for w in wins if w.process in ("cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe")]
        for w in bad[:1]:
            try:
                s.look(w.title)
                print("FAIL: console window was not refused")
                return 1
            except Exception as e:
                print("console refused:", e)
        print("PASS app control")
        return 0
    finally:
        subprocess.run(["taskkill", "/F", "/PID", str(p.pid)], capture_output=True)


if __name__ == "__main__":
    sys.exit({"speech": speech, "apps": apps, "voice": voice}[sys.argv[1]]())
