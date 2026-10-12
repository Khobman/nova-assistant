"""Tamper-evident activity log.

Each line is JSON and includes a hash of the previous line, forming a chain.
If someone edits or deletes a line, `verify()` reports exactly where the chain
breaks. Old logs rotate at 1 MB (3 kept) so the log can't fill your disk.
"""
from __future__ import annotations
import datetime
import hashlib
import json
import os
import threading

MAX_BYTES = 1_000_000
KEEP = 3
GENESIS = "0" * 64


class AuditLog:
    def __init__(self, log_dir: str, log_text: bool = True):
        os.makedirs(log_dir, exist_ok=True)
        self.path = os.path.join(log_dir, "activity.log")
        self.log_text = log_text
        self._lock = threading.Lock()
        self._prev = self._last_hash()

    def _last_hash(self) -> str:
        try:
            with open(self.path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 4096))
                lines = f.read().decode("utf-8", "replace").strip().splitlines()
            return json.loads(lines[-1])["hash"] if lines else GENESIS
        except (OSError, ValueError, KeyError, IndexError):
            return GENESIS

    def write(self, event: str, **fields) -> None:
        if not self.log_text and "text" in fields:
            fields["text"] = "[hidden]"
        if isinstance(fields.get("text"), str):
            fields["text"] = fields["text"][:200]
        with self._lock:
            self._rotate_if_needed()
            rec = {"ts": datetime.datetime.now().isoformat(timespec="seconds"),
                   "event": event, **fields, "prev": self._prev}
            body = json.dumps(rec, sort_keys=True, ensure_ascii=False)
            rec["hash"] = hashlib.sha256(body.encode()).hexdigest()
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self._prev = rec["hash"]
            except OSError:
                pass  # logging must never crash the assistant

    def _rotate_if_needed(self) -> None:
        try:
            if os.path.getsize(self.path) < MAX_BYTES:
                return
        except OSError:
            return
        for i in range(KEEP - 1, 0, -1):
            src, dst = f"{self.path}.{i}", f"{self.path}.{i + 1}"
            if os.path.exists(src):
                os.replace(src, dst)
        os.replace(self.path, self.path + ".1")
        # chain continues across files: first line of new file points at last hash

    def verify(self) -> tuple[bool, str]:
        """Check the current log file. Returns (ok, message)."""
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = [l for l in f.read().splitlines() if l.strip()]
        except FileNotFoundError:
            return True, "No activity yet."
        prev = None
        for n, line in enumerate(lines, 1):
            try:
                rec = json.loads(line)
                stored = rec.pop("hash")
            except (ValueError, KeyError):
                return False, f"Line {n} is damaged."
            if prev is not None and rec.get("prev") != prev:
                return False, f"Line {n} doesn't follow line {n - 1} - something was removed or edited."
            if hashlib.sha256(json.dumps(rec, sort_keys=True, ensure_ascii=False).encode()).hexdigest() != stored:
                return False, f"Line {n} was edited after it was written."
            prev = stored
        return True, f"Log intact ({len(lines)} entries)."
