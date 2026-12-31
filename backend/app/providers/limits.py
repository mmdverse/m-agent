"""Provider availability ledger — "which shop is closed for now".

When a provider hits a quota/credit/plan limit (ProviderLimitError), retrying it
immediately cannot succeed. This ledger records a cooldown so the router can
route around that provider for a while, without ANY mechanism that would slow
or stop providers that are healthy. State survives restarts (small JSON file,
atomic writes). A successful call clears the entry (self-healing).
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from app.core import config

_LOCK = threading.Lock()
# User decision: most providers here have PER-MINUTE request limits, not daily
# totals — never hold a provider hostage longer than that ourselves. 5 minutes,
# then we try again; if the service still rejects, that is the service's call
# (and any real success clears the entry even earlier).
DEFAULT_COOLDOWN_S = 300


def _file() -> Path:
    # resolved on every call so a changed DATA_DIR (tests, launcher) is honoured
    return Path(config.DATA_DIR) / "provider_limits.json"


def _load() -> dict[str, Any]:
    try:
        return json.loads(_file().read_text())
    except Exception:
        return {}


def _save(state: dict[str, Any]) -> None:
    try:
        _file().parent.mkdir(parents=True, exist_ok=True)
        tmp = _file().with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1))
        os.replace(tmp, _file())
    except Exception as e:
        # ledger is best-effort; never break a turn over bookkeeping — but record it
        from app.monitoring.swallowed import note as _note
        _note("provider_limits.save", e)


def mark_limited(provider_id: str, reason: str = "", cooldown_s: int = DEFAULT_COOLDOWN_S) -> None:
    """Record that this provider is exhausted until now + cooldown."""
    if not provider_id:
        return
    with _LOCK:
        state = _load()
        state[str(provider_id)] = {
            "until": time.time() + max(60, int(cooldown_s)),
            "reason": str(reason or "")[:300],
            "at": time.time(),
        }
        _save(state)


def clear(provider_id: str) -> None:
    """A real success wipes the entry — providers heal themselves."""
    if not provider_id:
        return
    with _LOCK:
        state = _load()
        if str(provider_id) in state:
            del state[str(provider_id)]
            _save(state)


def is_limited(provider_id: str) -> dict[str, Any] | None:
    """Active limit entry for this provider, or None if usable right now."""
    if not provider_id:
        return None
    with _LOCK:
        state = _load()
        entry = state.get(str(provider_id))
    if not entry:
        return None
    try:
        if time.time() >= float(entry.get("until", 0)):
            return None  # cooldown expired (lazy expiry; save happens on next mutation)
        return entry
    except Exception:
        return None


def limited_ids() -> set[str]:
    with _LOCK:
        state = _load()
    now = time.time()
    return {pid for pid, e in state.items()
            if isinstance(e, dict) and now < float(e.get("until", 0))}


def status() -> dict[str, Any]:
    """For /api/system/health and the launcher dashboard — active cooldowns only."""
    with _LOCK:
        state = _load()
    now = time.time()
    out = {}
    for pid, e in state.items():
        if isinstance(e, dict) and now < float(e.get("until", 0)):
            out[pid] = {"reason": e.get("reason", ""),
                        "minutes_left": round((float(e["until"]) - now) / 60, 1)}
    return out
