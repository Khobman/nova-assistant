"""Download Nova's free offline speech models safely.

Two models, both run 100% on your PC:
  * Vosk small English (~40 MB) - a tiny, fast model that only listens for the
    word "Nova". Cheap enough to run all the time.
  * Whisper (OpenAI's open speech model, CTranslate2 format by Systran) - much
    more accurate; it transcribes what you say after "Nova".
      small.en  ~490 MB  most accurate (recommended for most PCs)
      base.en   ~150 MB  faster, a bit less accurate

Safety: downloads come only from the official sites over https, every file is
checked against a SHA-256 fingerprint pinned in this file (so a tampered or
swapped file is rejected), sizes are capped, and installs are atomic (a
half-finished download never looks installed).
"""
from __future__ import annotations
import hashlib
import os
import shutil
import tempfile
from urllib.parse import urlsplit

from ..security.files import ScopeError, extract_zip_safely, inspect_zip

# ---------------------------------------------------------------- Vosk (wake word)
MODEL_NAME = "vosk-model-small-en-us-0.15"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MAX_DOWNLOAD = 120 * 1024 * 1024
ALLOWED_HOSTS = {"alphacephei.com"}     # the official Vosk project site

# ---------------------------------------------------------------- Whisper (commands)
WHISPER_REPO = "https://huggingface.co/Systran/faster-whisper-{name}/resolve/{rev}/{file}"
WHISPER_MODELS = {
    "small.en": {
        "rev": "d1d751a5f8271d482d14ca55d9e2deeebbae577f",
        "label": "Accurate (small, ~490 MB)",
        "files": {
            "config.json": (2657, "666a9605530ac1f61fa8177f3702b4dacec9966749e42610839fcc32661d5fae"),
            "model.bin": (483545366, "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a"),
            "tokenizer.json": (2128466, "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df"),
            "vocabulary.txt": (422309, "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf"),
        },
    },
    "base.en": {
        "rev": "3d3d5dee26484f91867d81cb899cfcf72b96be6c",
        "label": "Fast (base, ~150 MB)",
        "files": {
            "config.json": (2227, "f3bc3821e9fc76a27bae538e11ae5b677dcdd352b4600429ce7951d398569aeb"),
            "model.bin": (145216508, "2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef"),
            "tokenizer.json": (2128466, "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df"),
            "vocabulary.txt": (422309, "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf"),
        },
    },
}
DEFAULT_WHISPER = "small.en"
SPEECH_MODES = {
    "auto": "Balanced: fast, double-checks when unsure (recommended)",
    "small.en": "Accurate only (about 2 s per sentence)",
    "base.en": "Fast only (under 1 s, a little less accurate)",
}


def mode_models(mode: str) -> list[str]:
    """Which Whisper models a mode needs (first = required, rest = optional extras)."""
    return {"auto": ["base.en", "small.en"], "small.en": ["small.en"], "base.en": ["base.en"]}.get(mode, ["base.en"])


# ================================================================ source checks
def check_source(url: str) -> bool:
    """The Vosk model can only come from the official Vosk site over https.

    (The normal link checker blocks .zip links on purpose - so web pages can't make
    Nova download things - so this one fixed, built-in address gets its own exact check.)
    """
    u = urlsplit(url)
    return (u.scheme == "https" and (u.hostname or "").lower() in ALLOWED_HOSTS and u.port in (None, 443)
            and not u.username and not u.password and u.path.startswith("/vosk/models/") and u.path.endswith(".zip"))


def check_hf_source(url: str) -> bool:
    """Whisper files come from Hugging Face (which redirects to its own CDN, *.hf.co)."""
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    ok_host = host == "huggingface.co" or host.endswith(".huggingface.co") or host.endswith(".hf.co")
    return u.scheme == "https" and ok_host and u.port in (None, 443) and not u.username and not u.password


# ================================================================ Vosk
def model_dir(data_path: str) -> str:
    return os.path.join(data_path, "models", MODEL_NAME)


def is_installed(data_path: str) -> bool:
    d = model_dir(data_path)
    return os.path.isfile(os.path.join(d, "am", "final.mdl")) and os.path.isdir(os.path.join(d, "conf"))


def download(data_path: str, progress=lambda frac: None, cancel=None) -> str:
    """Download + safely extract the Vosk model. Returns the model folder. Raises RuntimeError with a friendly message."""
    if is_installed(data_path):
        return model_dir(data_path)
    if not check_source(MODEL_URL):
        raise RuntimeError("Model link failed the safety check.")
    import httpx
    models = os.path.join(data_path, "models")
    os.makedirs(models, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".zip", dir=models)
    try:
        with os.fdopen(fd, "wb") as out, httpx.stream("GET", MODEL_URL, follow_redirects=True, timeout=30) as r:
            if r.status_code != 200:
                raise RuntimeError(f"Download failed (error {r.status_code}).")
            if not check_source(str(r.url)):
                raise RuntimeError("The download was redirected somewhere unexpected, so I stopped.")
            total = int(r.headers.get("content-length") or 0)
            got = 0
            for chunk in r.iter_bytes():
                if cancel is not None and cancel.is_set():
                    raise RuntimeError("Download cancelled.")
                got += len(chunk)
                if got > MAX_DOWNLOAD:
                    raise RuntimeError("Download was much bigger than expected, so I stopped.")
                out.write(chunk)
                if total:
                    progress(min(got / total, 1.0))
        try:
            rep = inspect_zip(tmp)
        except ScopeError as e:
            raise RuntimeError(f"The downloaded file failed the safety check: {e}")
        if rep.top_level != {MODEL_NAME}:
            raise RuntimeError("The downloaded file doesn't look like the voice model.")
        if rep.executables:
            raise RuntimeError("The download unexpectedly contained programs, so I deleted it.")
        stage = tempfile.mkdtemp(dir=models)
        try:
            extract_zip_safely(tmp, stage, rep)
            final = model_dir(data_path)
            if os.path.exists(final):
                shutil.rmtree(final)
            os.replace(os.path.join(stage, MODEL_NAME), final)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        if not is_installed(data_path):
            raise RuntimeError("The voice model didn't install correctly.")
        return model_dir(data_path)
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"Couldn't download the voice model ({type(e).__name__}). Check your internet.")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ================================================================ Whisper
def whisper_dir(data_path: str, name: str = DEFAULT_WHISPER) -> str:
    return os.path.join(data_path, "models", f"whisper-{name}")


def whisper_installed(data_path: str, name: str = DEFAULT_WHISPER) -> bool:
    spec = WHISPER_MODELS.get(name)
    if not spec:
        return False
    d = whisper_dir(data_path, name)
    # A marker is written only after every file passed its fingerprint check.
    if not os.path.isfile(os.path.join(d, ".verified")):
        return False
    return all(os.path.isfile(os.path.join(d, f)) and os.path.getsize(os.path.join(d, f)) == size
               for f, (size, _) in spec["files"].items())


def download_whisper(data_path: str, name: str = DEFAULT_WHISPER, progress=lambda frac: None, cancel=None) -> str:
    """Download and verify a Whisper model. Returns its folder. Raises RuntimeError with a friendly message."""
    spec = WHISPER_MODELS.get(name)
    if not spec:
        raise RuntimeError(f"Unknown speech model '{name}'.")
    if whisper_installed(data_path, name):
        return whisper_dir(data_path, name)
    import httpx
    models = os.path.join(data_path, "models")
    os.makedirs(models, exist_ok=True)
    stage = tempfile.mkdtemp(prefix=".whisper-", dir=models)
    total = sum(size for size, _ in spec["files"].values())
    done = 0

    def hop_check(response):
        if not check_hf_source(str(response.url)):
            raise RuntimeError("The download was redirected somewhere unexpected, so I stopped.")

    try:
        with httpx.Client(follow_redirects=True, timeout=60, event_hooks={"response": [hop_check]}) as client:
            for fname, (size, sha) in spec["files"].items():
                url = WHISPER_REPO.format(name=name, rev=spec["rev"], file=fname)
                if not check_hf_source(url):
                    raise RuntimeError("Model link failed the safety check.")
                h = hashlib.sha256()
                got = 0
                with open(os.path.join(stage, fname), "wb") as out, client.stream("GET", url) as r:
                    if r.status_code != 200:
                        raise RuntimeError(f"Download failed (error {r.status_code}).")
                    for chunk in r.iter_bytes(1 << 20):
                        if cancel is not None and cancel.is_set():
                            raise RuntimeError("Download cancelled.")
                        got += len(chunk)
                        if got > size:
                            raise RuntimeError("A model file was bigger than expected, so I stopped.")
                        h.update(chunk)
                        out.write(chunk)
                        progress(min((done + got) / total, 1.0))
                if got != size or h.hexdigest() != sha:
                    raise RuntimeError(f"{fname} didn't match its safety fingerprint, so I deleted it.")
                done += size
        with open(os.path.join(stage, ".verified"), "w") as f:
            f.write(spec["rev"])
        final = whisper_dir(data_path, name)
        if os.path.exists(final):
            shutil.rmtree(final)
        os.replace(stage, final)
        return final
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"Couldn't download the speech model ({type(e).__name__}). Check your internet.")
    finally:
        shutil.rmtree(stage, ignore_errors=True)


# ================================================================ Kokoro (Nova's natural voice)
# An open, Apache-licensed neural voice (Kokoro-82M, ONNX export by the kokoro-onnx project). Runs on the CPU.
KOKORO_DIR = "kokoro-v1.0"
KOKORO_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/{file}"
KOKORO_FILES = {
    "kokoro-v1.0.fp16.onnx": (177464787, "c1610a859f3bdea01107e73e50100685af38fff88f5cd8e5c56df109ec880204"),
    "voices-v1.0.bin": (28214398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
}
KOKORO_MB = 197


def check_github_release_source(url: str) -> bool:
    """GitHub release files: github.com, which redirects to GitHub's own download servers."""
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    ok_host = host in ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
    return u.scheme == "https" and ok_host and u.port in (None, 443) and not u.username and not u.password


def kokoro_dir(data_path: str) -> str:
    return os.path.join(data_path, "models", KOKORO_DIR)


def kokoro_installed(data_path: str) -> bool:
    d = kokoro_dir(data_path)
    if not os.path.isfile(os.path.join(d, ".verified")):
        return False
    return all(os.path.isfile(os.path.join(d, f)) and os.path.getsize(os.path.join(d, f)) == size
               for f, (size, _) in KOKORO_FILES.items())


def download_pinned(files: dict, url_for, final_dir: str, source_ok, progress=lambda frac: None, cancel=None,
                    what: str = "model") -> str:
    """Download files with fixed sizes + SHA-256 fingerprints into final_dir (atomically). Raises RuntimeError."""
    import httpx
    parent = os.path.dirname(final_dir)
    os.makedirs(parent, exist_ok=True)
    stage = tempfile.mkdtemp(prefix=".dl-", dir=parent)
    total = sum(size for size, _ in files.values())
    done = 0

    def hop_check(response):
        if not source_ok(str(response.url)):
            raise RuntimeError("The download was redirected somewhere unexpected, so I stopped.")

    try:
        with httpx.Client(follow_redirects=True, timeout=60, event_hooks={"response": [hop_check]}) as client:
            for fname, (size, sha) in files.items():
                url = url_for(fname)
                if not source_ok(url):
                    raise RuntimeError(f"The {what} link failed the safety check.")
                h = hashlib.sha256()
                got = 0
                with open(os.path.join(stage, fname), "wb") as out, client.stream("GET", url) as r:
                    if r.status_code != 200:
                        raise RuntimeError(f"Download failed (error {r.status_code}).")
                    for chunk in r.iter_bytes(1 << 20):
                        if cancel is not None and cancel.is_set():
                            raise RuntimeError("Download cancelled.")
                        got += len(chunk)
                        if got > size:
                            raise RuntimeError(f"A {what} file was bigger than expected, so I stopped.")
                        h.update(chunk)
                        out.write(chunk)
                        progress(min((done + got) / total, 1.0))
                if got != size or h.hexdigest() != sha:
                    raise RuntimeError(f"{fname} didn't match its safety fingerprint, so I deleted it.")
                done += size
        with open(os.path.join(stage, ".verified"), "w") as f:
            f.write("ok")
        if os.path.exists(final_dir):
            shutil.rmtree(final_dir)
        os.replace(stage, final_dir)
        return final_dir
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"Couldn't download the {what} ({type(e).__name__}). Check your internet.")
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def download_kokoro(data_path: str, progress=lambda frac: None, cancel=None) -> str:
    if kokoro_installed(data_path):
        return kokoro_dir(data_path)
    return download_pinned(KOKORO_FILES, lambda f: KOKORO_BASE.format(file=f), kokoro_dir(data_path),
                           check_github_release_source, progress, cancel, what="voice")


def voice_ready(data_path: str, mode: str = "auto") -> bool:
    """Whisper is all hands-free needs now ("Nova" is heard by Whisper itself; the old Vosk model is optional)."""
    need = mode_models(mode)[0] if mode in SPEECH_MODES else mode
    return whisper_installed(data_path, need)


def missing_models(data_path: str, mode: str = "auto") -> list[str]:
    names = mode_models(mode) if mode in SPEECH_MODES else [mode]
    return [n for n in names if not whisper_installed(data_path, n)]


def download_all(data_path: str, mode: str = "auto", progress=lambda frac, label: None, cancel=None):
    """Everything a mode needs: the "Nova" listener, then the Whisper model(s). Progress is (fraction, label)."""
    todo = missing_models(data_path, mode)
    sizes = {"wake": 40, "base.en": 150, "small.en": 490}
    total = sum(sizes.get(t, 100) for t in todo) or 1
    done = 0
    labels = {"wake": "Wake word", "base.en": "Fast speech model", "small.en": "Accurate speech model"}
    for item in todo:
        start, share = done / total, sizes.get(item, 100) / total
        cb = (lambda s, sh, lab: (lambda f: progress(s + f * sh, lab)))(start, share, labels.get(item, item))
        if item == "wake":
            download(data_path, cb, cancel)
        else:
            download_whisper(data_path, item, cb, cancel)
        done += sizes.get(item, 100)
    progress(1.0, "Done")
