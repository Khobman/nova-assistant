"""Starting other programs cleanly from the packaged Nova.exe.

The packaged app tells Windows to look for DLLs in its own folder (SetDllDirectory). Windows passes that setting
on to every program Nova starts - so Ollama, Chrome or Spotify could end up loading Nova's copies of system
libraries (and Nova's folder stays locked while they run). Every launch goes through clean_launch(), which
switches that off just for the moment the program starts.
"""
from __future__ import annotations
import contextlib
import sys
import threading

_LOCK = threading.Lock()


@contextlib.contextmanager
def clean_launch():
    frozen_dir = getattr(sys, "_MEIPASS", None)
    if sys.platform != "win32" or not getattr(sys, "frozen", False) or not frozen_dir:
        yield
        return
    import ctypes
    k32 = ctypes.windll.kernel32
    with _LOCK:
        k32.SetDllDirectoryW(None)
        try:
            yield
        finally:
            k32.SetDllDirectoryW(frozen_dir)
