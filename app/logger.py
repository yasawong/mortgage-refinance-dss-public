"""Text-file activity log (requirement 5b: the system reads and writes a text file).

Every import, CRUD action, analysis, backup and error is appended to logs/app.log.
The GUI log viewer reads the same file back. When the file passes MAX_LOG_BYTES it is renamed to
app.log.1 (replacing the older one) and a new app.log starts, so the log never grows without limit.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime

from .config import LOG_DIR, LOG_PATH

MAX_LOG_BYTES = 1_000_000   # about 8,000 lines


def _rotate_if_large() -> None:
    try:
        if LOG_PATH.stat().st_size > MAX_LOG_BYTES:
            LOG_PATH.replace(LOG_PATH.with_name(LOG_PATH.name + ".1"))
    except FileNotFoundError:
        pass


def log_event(category: str, message: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} | {category:<8} | {message}".replace("\n", " ")
    _rotate_if_large()
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def read_log(last_n: int = 300, category: str | None = None) -> list[str]:
    if not LOG_PATH.exists():
        return []
    with open(LOG_PATH, encoding="utf-8") as f:   # keeps only the last lines in memory
        lines = deque((ln.rstrip("\n") for ln in f if not category or f"| {category}" in ln), maxlen=last_n)
    return list(lines)


def summarize_log() -> dict[str, int]:
    """Count log lines per category, e.g. {'CRUD': 12, 'ANALYSIS': 4}."""
    counts: dict[str, int] = {}
    for ln in read_log(last_n=10**9):
        parts = ln.split("|")
        if len(parts) >= 3:
            key = parts[1].strip()
            counts[key] = counts.get(key, 0) + 1
    return counts
