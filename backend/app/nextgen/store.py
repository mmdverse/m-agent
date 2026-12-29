"""NextGen storage layer: append-only event log, plans, artifacts, memory, workers.

Design rules enforced here:
  * Additive, idempotent migrations only. Never drops or rewrites existing data.
  * The existing `messages` table stays intact (frontend/API contract). The event
    log mirrors it and becomes the source of truth for context assembly.
  * Everything is plain SQLite; no new dependency. FTS5 is used when available
    and its absence is reported explicitly (never silently degraded).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 3

_DDL = [
    # ---------------- event log (append-only, source of truth) -------------
    """CREATE TABLE IF NOT EXISTS events (
        event_id TEXT PRIMARY KEY,
        conversation_id TEXT,
        run_id TEXT,
        seq INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        role TEXT,
        content TEXT,
        payload TEXT,
        metadata TEXT,
        source_message_id TEXT,
        created_at TEXT NOT NULL
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_events_conv_seq ON events(conversation_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type, created_at)",
    # Partial index: many events have no legacy source message, and '' must not collide.
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_events_source_msg ON events(source_message_id)"
    " WHERE source_message_id IS NOT NULL AND source_message_id != ''",
    "DROP INDEX IF EXISTS idx_events_source_msg_full",

    # ---------------- rolling summaries ------------------------------------
    """CREATE TABLE IF NOT EXISTS summaries (
        summary_id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL,
        upto_seq INTEGER NOT NULL,
        version INTEGER NOT NULL,
        text TEXT NOT NULL,
        tokens INTEGER NOT NULL DEFAULT 0,
        model TEXT,
        created_at TEXT NOT NULL
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_summaries_conv ON summaries(conversation_id, version)",

    # ---------------- long-term memory -------------------------------------
    """CREATE TABLE IF NOT EXISTS mem_items (
        mem_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT 'project',
        project_id TEXT,
        user_id TEXT,
        subject TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL,
        importance REAL NOT NULL DEFAULT 0.5,
        confidence REAL NOT NULL DEFAULT 0.6,
        source_event_id TEXT,
        source_kind TEXT,
        conversation_id TEXT,
        status TEXT NOT NULL DEFAULT 'active',
        superseded_by TEXT,
        embedding BLOB,
        embed_model TEXT,
        meta TEXT,
        fingerprint TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_mem_scope ON mem_items(scope, project_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_mem_kind ON mem_items(kind, status)",
    "CREATE INDEX IF NOT EXISTS idx_mem_subject ON mem_items(subject, scope, project_id)",
    "CREATE INDEX IF NOT EXISTS idx_mem_updated ON mem_items(updated_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_mem_fingerprint ON mem_items(fingerprint)",

    # ---------------- artifacts --------------------------------------------
    """CREATE TABLE IF NOT EXISTS artifacts (
        artifact_id TEXT PRIMARY KEY,
        run_id TEXT,
        conversation_id TEXT,
        source_step TEXT,
        tool TEXT,
        path TEXT NOT NULL,
        mime TEXT,
        summary TEXT,
        size INTEGER NOT NULL DEFAULT 0,
        sha256 TEXT,
        lines INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_artifacts_conv ON artifacts(conversation_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_artifacts_run ON artifacts(run_id)",

    # ---------------- persistent plans -------------------------------------
    """CREATE TABLE IF NOT EXISTS plans (
        plan_id TEXT PRIMARY KEY,
        run_id TEXT,
        conversation_id TEXT,
        revision INTEGER NOT NULL DEFAULT 1,
        objective TEXT,
        status TEXT NOT NULL DEFAULT 'active',
        plan TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_plans_run ON plans(run_id)",

    """CREATE TABLE IF NOT EXISTS plan_revisions (
        rev_id TEXT PRIMARY KEY,
        plan_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        reason TEXT,
        diff TEXT,
        created_at TEXT NOT NULL
    )""",

    # ---------------- idempotency of side effects --------------------------
    """CREATE TABLE IF NOT EXISTS side_effects (
        idem_key TEXT PRIMARY KEY,
        step_id TEXT,
        run_id TEXT,
        tool TEXT,
        args_hash TEXT,
        status TEXT NOT NULL DEFAULT 'running',
        result TEXT,
        created_at TEXT NOT NULL,
        completed_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_side_effects_step ON side_effects(step_id)",

    # ---------------- background worker jobs -------------------------------
    """CREATE TABLE IF NOT EXISTS worker_jobs (
        job_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        dedupe_key TEXT,
        conversation_id TEXT,
        run_id TEXT,
        payload TEXT,
        status TEXT NOT NULL DEFAULT 'queued',
        attempts INTEGER NOT NULL DEFAULT 0,
        result TEXT,
        error TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_worker_dedupe ON worker_jobs(dedupe_key)",
    "CREATE INDEX IF NOT EXISTS idx_worker_status ON worker_jobs(status, created_at)",

    # ---------------- turn segments (progressive trace) --------------------
    """CREATE TABLE IF NOT EXISTS turn_segments (
        segment_id TEXT PRIMARY KEY,
        conversation_id TEXT,
        run_id TEXT NOT NULL,
        step_id TEXT,
        seq INTEGER NOT NULL,
        kind TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'ok',
        title TEXT,
        body TEXT,
        tool TEXT,
        duration_ms REAL,
        tokens INTEGER,
        payload TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_seg_run_seq ON turn_segments(run_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_seg_conv ON turn_segments(conversation_id, created_at)",

    # ---------------- self-repair ------------------------------------------
    """CREATE TABLE IF NOT EXISTS repair_runs (
        repair_id TEXT PRIMARY KEY,
        run_id TEXT,
        conversation_id TEXT,
        fingerprint TEXT NOT NULL,
        klass TEXT NOT NULL,
        status TEXT NOT NULL,
        diagnosis TEXT,
        attempts TEXT,
        snapshot_dir TEXT,
        evidence TEXT,
        duration_ms REAL,
        created_at TEXT NOT NULL,
        updated_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_repair_fp ON repair_runs(fingerprint, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_repair_run ON repair_runs(run_id)",

    # ---------------- self-repair: memory + durable jobs -------------------
    """CREATE TABLE IF NOT EXISTS repair_lessons (
        fingerprint TEXT NOT NULL,
        klass TEXT,
        action_kind TEXT NOT NULL,
        params TEXT,
        ok INTEGER NOT NULL DEFAULT 0,
        fail INTEGER NOT NULL DEFAULT 0,
        last_status TEXT,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (fingerprint, action_kind)
    )""",
    """CREATE TABLE IF NOT EXISTS repair_jobs (
        repair_id TEXT PRIMARY KEY,
        run_id TEXT,
        conversation_id TEXT,
        parent_run_id TEXT,
        state TEXT NOT NULL,
        reason TEXT,
        result TEXT,
        resume_requested INTEGER NOT NULL DEFAULT 0,
        restart_requested INTEGER NOT NULL DEFAULT 0,
        restart_paths TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_repair_jobs_state ON repair_jobs(state, created_at)",

    # ---------------- observability ---------------------------------------
    """CREATE TABLE IF NOT EXISTS turn_traces (
        trace_id TEXT PRIMARY KEY,
        conversation_id TEXT,
        run_id TEXT,
        step_id TEXT,
        model TEXT,
        provider TEXT,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        context_tokens INTEGER NOT NULL DEFAULT 0,
        tool_calls INTEGER NOT NULL DEFAULT 0,
        retries INTEGER NOT NULL DEFAULT 0,
        recovery_events INTEGER NOT NULL DEFAULT 0,
        build_ms REAL NOT NULL DEFAULT 0,
        model_ms REAL NOT NULL DEFAULT 0,
        total_ms REAL NOT NULL DEFAULT 0,
        blocks TEXT,
        dropped TEXT,
        notes TEXT,
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_traces_conv ON turn_traces(conversation_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_traces_run ON turn_traces(run_id)",

    # ---------------- policy audit ----------------------------------------
    """CREATE TABLE IF NOT EXISTS policy_audit (
        audit_id TEXT PRIMARY KEY,
        ts TEXT NOT NULL,
        run_id TEXT,
        conversation_id TEXT,
        tier TEXT,
        rule TEXT,
        action TEXT,
        decision TEXT,
        detail TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_policy_audit_ts ON policy_audit(ts)",

    # ---------------- read-path indexes on the legacy tables ---------------
    "CREATE INDEX IF NOT EXISTS idx_ng_messages_conv ON messages(conversation_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_ng_messages_run ON messages(run_id)",

    # ---------------- schema bookkeeping ----------------------------------
    """CREATE TABLE IF NOT EXISTS nextgen_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
]

_FTS = [
    """CREATE VIRTUAL TABLE IF NOT EXISTS mem_fts USING fts5(
        mem_id UNINDEXED, subject, content, tokenize='unicode61 remove_diacritics 2'
    )""",
]

_lock = threading.RLock()
_initialized: set[str] = set()
_capabilities: dict[str, Any] = {}


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id(prefix: str = "") -> str:
    return (prefix + uuid.uuid4().hex[:16]) if prefix else uuid.uuid4().hex[:16]


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    return con


def init(db_path: str | Path) -> dict[str, Any]:
    """Idempotent schema creation. Safe to call on every boot and concurrently."""
    key = str(db_path)
    with _lock:
        if key in _initialized:
            return {"ok": True, "cached": True, "fts5": _capabilities.get("fts5", False)}
        con = connect(db_path)
        try:
            try:
                # older builds created a full UNIQUE index that rejected '' twice
                cols = [r[1] for r in con.execute("PRAGMA index_list('events')")]
                for idx in cols:
                    sql = con.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
                                      (idx,)).fetchone()
                    if sql and sql[0] and "source_message_id" in sql[0] and "WHERE" not in sql[0]:
                        con.execute(f"DROP INDEX IF EXISTS {idx}")
            except sqlite3.OperationalError:
                pass
            skipped: list[str] = []
            for ddl in _DDL:
                try:
                    con.execute(ddl)
                except sqlite3.OperationalError as e:
                    # e.g. an index on `messages` before the legacy schema exists
                    if "no such table" in str(e).lower():
                        skipped.append(ddl.split(" ON ")[-1].split("(")[0].strip())
                        continue
                    raise
            fts5 = True
            try:
                for ddl in _FTS:
                    con.execute(ddl)
            except sqlite3.OperationalError as e:  # FTS5 not compiled in
                fts5 = False
                _capabilities["fts5_error"] = str(e)
            con.execute(
                "INSERT INTO nextgen_meta(key, value, updated_at) VALUES('schema_version', ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (str(SCHEMA_VERSION), now()),
            )
            row = con.execute("SELECT value FROM nextgen_meta WHERE key='fts5'").fetchone()
            if row is None:
                con.execute("INSERT INTO nextgen_meta(key, value, updated_at) VALUES('fts5', ?, ?)",
                            ("1" if fts5 else "0", now()))
            _capabilities["fts5"] = fts5
            _capabilities["skipped_indexes"] = skipped
        finally:
            con.close()
        _initialized.add(key)
        return {"ok": True, "schema_version": SCHEMA_VERSION, "fts5": fts5,
                "fts5_error": _capabilities.get("fts5_error", "")}


def capabilities(db_path: str | Path) -> dict[str, Any]:
    init(db_path)
    return {"fts5": bool(_capabilities.get("fts5")), "schema_version": SCHEMA_VERSION,
            "fts5_error": _capabilities.get("fts5_error", "")}


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def loads(raw: Any, default: Any = None) -> Any:
    if raw in (None, "", b""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]
