"""Small shared helpers (kept import-light to avoid cycles inside the executor)."""
from __future__ import annotations

import os


def NEXTGEN_ENABLED() -> bool:
    try:
        from app.core import config
        base = bool(getattr(config, "NEXTGEN_ENABLED", True))
    except Exception:
        base = True
    env = (os.environ.get("M_AGENT_NEXTGEN", "") or "").strip().lower()
    if env in ("0", "false", "off", "no"):
        return False
    return base
