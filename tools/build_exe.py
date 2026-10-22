"""Builds dist\\Nova\\Nova.exe with PyInstaller - the one build recipe used by build.bat, CI and releases."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLLECT_ALL = ["customtkinter", "vosk", "_sounddevice_data", "faster_whisper", "ctranslate2", "tokenizers", "av",
               "playwright", "uiautomation", "ddgs", "primp", "lxml", "kokoro_onnx", "espeakng_loader",
               "phonemizer", "onnxruntime", "pystray", "cryptography"]
HIDDEN = ["pyttsx3.drivers", "pyttsx3.drivers.sapi5", "win32com.client", "pythoncom"]
EXCLUDE = ["speech_recognition", "matplotlib"]


def args() -> list[str]:
    out = ["--noconfirm", "--onedir", "--windowed", "--name", "Nova", "--icon", os.path.join("assets", "nova.ico"),
           "--add-data", f"assets{os.pathsep}assets", "--collect-submodules", "comtypes"]
    for m in COLLECT_ALL:
        out += ["--collect-all", m]
    for m in HIDDEN:
        out += ["--hidden-import", m]
    for m in EXCLUDE:
        out += ["--exclude-module", m]
    return out + ["main.py"]


if __name__ == "__main__":
    os.chdir(ROOT)
    import PyInstaller.__main__
    PyInstaller.__main__.run(args())
    sys.exit(0)
