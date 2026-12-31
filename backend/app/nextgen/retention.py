"""The nightly sweeper that connects the "memory_retention_days" key to its lock.

Plain explanation: the settings page has a key that says "throw away memories
older than N days" — but nothing ever read that number, so nothing was ever
thrown away (a key that turns but opens no door). This module IS the door:

  * reads the real setting from the Setting table (default 365, mirror of
    api/settings.py DEFAULTS); days <= 0 disables the sweeper entirely
  * deletes VERBATIM history older than the cutoff: `events` rows and
    `turn_traces` rows (pure observability). A single bounded pass per run —
    anything left waits for tomorrow, never a one-shot mass deletion
  * NEVER touches the "extracted ink": rolling summaries, memory items, plans,
    segments, policy_audit, repair state
  * records the last run + counts in nextgen_meta so the dashboard shows real
    state and restarts do not re-run it immediately
"""
from __future__ import annotations

import calendar
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.nextgen import store

META_KEY = "retention:last_run"
DEFAULT_DAYS = 365
MAX_ROWS_PER_PASS = 10_000


def _cutoff_iso(days: int) -> str:
    dt = datetime.now(timezone.utc) - timedelta(days=int(days))
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _retention_days(db_path: str) -> int:
    try:
        from app.database.models import Setting, SessionLocal
        with SessionLocal() as db:
            rec = db.get(Setting, "memory_retention_days")
            if rec is None:
                return DEFAULT_DAYS
            raw = rec.value.get("value") if isinstance(rec.value, dict) else rec.value
            return int(raw)
    except Exception:
        return DEFAULT_DAYS


def last_run(db_path: str) -> dict[str, Any]:
    con = store.connect(db_path)
    try:
        row = con.execute("SELECT value, updated_at FROM nextgen_meta WHERE key=?", (META_KEY,)).fetchone()
        if not row:
            return {"at": None, "result": None}
        import json
        return {"at": row["updated_at"], "result": store.loads(row["value"], {})}
    finally:
        con.close()


def _prune_table(con, table: str, cutoff: str, limit: int) -> int:
    cur = con.execute(
        f"DELETE FROM {table} WHERE rowid IN "
        f"(SELECT rowid FROM {table} WHERE created_at < ? LIMIT ?)",
        (cutoff, limit))
    return int(cur.rowcount or 0)


def run_once(db_path: str, *, days: int | None = None, max_rows: int = MAX_ROWS_PER_PASS) -> dict[str, Any]:
    d = _retention_days(db_path) if days is None else int(days)
    if d <= 0:
        return {"ran": False, "reason": "disabled (memory_retention_days <= 0)", "days": d}
    cutoff = _cutoff_iso(d)
    con = store.connect(db_path)
    counts: dict[str, Any] = {}
    try:
        counts["events"] = _prune_table(con, "events", cutoff, max_rows)
        counts["turn_traces"] = _prune_table(con, "turn_traces", cutoff, max_rows)
        con.execute("INSERT INTO nextgen_meta(key, value, updated_at) VALUES(?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (META_KEY, store.dumps({"cutoff": cutoff, **counts}), store.now()))
        con.commit()
    finally:
        con.close()
    counts.update({"ran": True, "days": d, "cutoff": cutoff, "at": store.now()})
    return counts


def due(db_path: str, *, every_s: float = 24 * 3600) -> bool:
    """Cheap check (one indexed read): has the sweeper's daily slot come?"""
    con = store.connect(db_path)
    try:
        row = con.execute("SELECT updated_at FROM nextgen_meta WHERE key=?", (META_KEY,)).fetchone()
        if not row:
            return True
        try:
            # store.now() is UTC — parse with timegm, NOT mktime (a local-TZ
            # machine, e.g. Tehran, would skew the daily slot by hours).
            then = calendar.timegm(time.strptime(row["updated_at"], "%Y-%m-%dT%H:%M:%SZ"))
        except Exception:
            return True
        return (time.time() - then) >= every_s
    finally:
        con.close()
