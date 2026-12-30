"""C-8 — no silent failures: a central counter for swallowed errors.

Plain explanation: a dripping basement pipe nobody knows about. This little
ledger records every drip: `except Exception: pass` stays pass (behaviour is
NEVER changed), but first it notes WHO dripped. /api/health shows the total
and the last few drips, so nothing fails silently anymore.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

_LOCK = threading.Lock()
_TOTAL = 0
_LAST: deque[dict[str, Any]] = deque(maxlen=10)


def note(where: str, exc: BaseException | None = None, detail: str = "") -> None:
    """Record one swallowed exception. NEVER raises, NEVER changes behaviour."""
    global _TOTAL
    try:
        entry = {"where": str(where)[:120], "at": round(time.time(), 3),
                 "error": (f"{type(exc).__name__}: {exc}" if exc else str(detail))[:220]}
        with _LOCK:
            globals()["_TOTAL"] = _TOTAL + 1
            _LAST.append(entry)
    except Exception:
        pass  # the ledger itself must never become a failure source


def status() -> dict[str, Any]:
    with _LOCK:
        return {"total": _TOTAL, "last": list(_LAST)}


def reset() -> None:
    """Test hygiene only."""
    global _TOTAL
    with _LOCK:
        globals()["_TOTAL"] = 0
        _LAST.clear()
