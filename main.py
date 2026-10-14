"""Nova - personal desktop assistant. Run this, or the built Nova.exe.

    Nova.exe --selftest report.json [--speech-model DIR --wav FILE]
checks that every part was packaged correctly (used by the automated build checks).
"""
import json
import sys


def selftest(out_path: str, argv: list[str]) -> int:
    report = {}

    def check(name, fn):
        try:
            report[name] = {"ok": True, "info": fn()}
        except Exception as e:  # report, don't crash
            report[name] = {"ok": False, "info": f"{type(e).__name__}: {e}"[:300]}

    check("gui", lambda: __import__("customtkinter").__version__)
    check("tts", lambda: bool(__import__("pyttsx3")))
    check("vosk", lambda: bool(__import__("vosk")))
    check("microphone_lib", lambda: __import__("sounddevice").__version__)
    check("whisper", lambda: __import__("faster_whisper").__version__)
    check("browser_control", lambda: bool(__import__("playwright.sync_api", fromlist=["sync_playwright"])))
    check("search", lambda: bool(__import__("ddgs")))
    check("tray", lambda: bool(__import__("pystray")))
    check("screenshots", lambda: bool(__import__("PIL.ImageGrab", fromlist=["grab"])))

    def natural_voice():
        import os
        import espeakng_loader
        import onnxruntime
        from kokoro_onnx.tokenizer import Tokenizer
        assert os.path.isdir(espeakng_loader.get_data_path()), "espeak data missing"
        phon = Tokenizer().phonemize("Hello there", "en-gb")
        if not phon:
            raise RuntimeError("no phonemes")
        return f"onnxruntime {onnxruntime.__version__}, {phon}"

    check("natural_voice", natural_voice)

    def uia():
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            return auto.GetRootControl().ClassName

    check("app_control", uia)

    def start_menu():
        from nova.catalog import AppCatalog
        return len(AppCatalog().apps())

    check("start_menu", start_menu)

    if "--speech-model" in argv and "--wav" in argv:
        def transcribe():
            import wave
            from nova.voice.stt import Transcriber
            with wave.open(argv[argv.index("--wav") + 1]) as w:
                pcm = w.readframes(w.getnframes())
            t = Transcriber(argv[argv.index("--speech-model") + 1])
            text = t.transcribe(pcm, "Nova, open YouTube.")
            if not text:
                raise RuntimeError(t.error or "no text")
            return text
        check("transcribe", transcribe)

    if "--voice-model" in argv:
        def speak():
            from nova.voice.tts import NeuralSpeaker
            sp = NeuralSpeaker(argv[argv.index("--voice-model") + 1])
            sp._ready.wait(60)
            if not sp.neural:
                raise RuntimeError(sp.error or "voice didn't load")
            audio, sr = sp.synth("Timer set for ten minutes.")
            sp.stop()
            return f"{len(audio) / sr:.2f}s of audio"
        check("synthesize", speak)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    return 0 if all(v["ok"] for v in report.values()) else 1


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2], sys.argv))
    from nova.gui import run
    run(start_hidden="--tray" in sys.argv)
