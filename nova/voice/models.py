"""Download the free offline speech model (Vosk small English, ~40 MB) safely."""
from __future__ import annotations
import os
import shutil
import tempfile

from ..security.files import ScopeError, extract_zip_safely, inspect_zip

MODEL_NAME = "vosk-model-small-en-us-0.15"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MAX_DOWNLOAD = 120 * 1024 * 1024
ALLOWED_HOSTS = {"alphacephei.com"}     # the official Vosk project site


def check_source(url: str) -> bool:
    """The model can only come from the official Vosk site over https.

    (The normal link checker blocks .zip links on purpose - so web pages can't make
    Nova download things - so this one fixed, built-in address gets its own exact check.)
    """
    from urllib.parse import urlsplit
    u = urlsplit(url)
    return (u.scheme == "https" and (u.hostname or "").lower() in ALLOWED_HOSTS and u.port in (None, 443)
            and not u.username and not u.password and u.path.startswith("/vosk/models/") and u.path.endswith(".zip"))


def model_dir(data_path: str) -> str:
    return os.path.join(data_path, "models", MODEL_NAME)


def is_installed(data_path: str) -> bool:
    d = model_dir(data_path)
    return os.path.isfile(os.path.join(d, "am", "final.mdl")) and os.path.isdir(os.path.join(d, "conf"))


def download(data_path: str, progress=lambda frac: None, cancel=None) -> str:
    """Download + safely extract the model. Returns the model folder. Raises RuntimeError with a friendly message."""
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
