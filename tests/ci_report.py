"""CI helper: turn the tail of a log file into GitHub annotations (readable through the API)."""
import sys

path, title = sys.argv[1], sys.argv[2]
try:
    lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
except OSError:
    lines = ["(no log)"]
keep = [l for l in lines if any(k in l for k in ("FAILED", "Error", "error", "PASS", "FAIL", "Traceback", "assert",
                                                  "passed", "failed", "heard", "->", "ok"))][-60:]
text = "\n".join(keep or lines[-60:])
for i in range(0, len(text), 3500):
    chunk = text[i:i + 3500].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::warning title={title} {i // 3500 + 1}::{chunk}")
