"""Checks about how Nova itself is running."""
from __future__ import annotations
import os
import sys


def is_elevated() -> bool:
    """True if running as Administrator (Windows) or root (other OS).

    Anything Nova launches inherits its permissions, so an elevated Nova would
    start apps with full control of the PC. Nova refuses actions in that state.
    """
    try:
        if sys.platform == "win32":
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0
    except Exception:
        return False


class SingleInstance:
    """Keeps a second copy of Nova from running (two copies = two sets of rate limits)."""

    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "nova.lock")
        self._fh = None

    def acquire(self) -> bool:
        try:
            self._fh = open(self.path, "a+")
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if self._fh:
                self._fh.close()
                self._fh = None
            return False

    def release(self) -> None:
        if self._fh:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None
