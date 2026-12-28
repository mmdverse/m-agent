"""Idempotent, forward-only migration runner (no Alembic native deps required on Termux)."""
from __future__ import annotations
import sqlite3
from sqlalchemy import inspect, text
from app.core.config import DB_PATH
from app.database.models import Base, SchemaMigration, engine, SessionLocal

MIGRATIONS = [
    (1, "initial_schema", "Base tables created by SQLAlchemy metadata"),
    (2, "indexes_and_wal", "Indexes and WAL enabled; foreign keys enforced"),
    (3, "ultimate_capabilities", "Additive tables: connections, deployments, media_assets"),
    (4, "capability_indexes", "Indexes for deployments and media assets"),
    (5, "core_brain", "Per-model system prompt overlay, decision and evaluation records"),
    (6, "internet_gateway", "Saved web sources, citations and integrity checksums"),
    (7, "nextgen_core", "Event log, memory engine, artifacts, plans, traces, policy audit"),
]


def init_db() -> dict:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        applied = set()
        for row in db.query(SchemaMigration.version).all():
            applied.add(row[0])
        result = []
        for version, name, note in MIGRATIONS:
            if version in applied:
                continue
            if version >= 2:
                # Ensure newer columns added in future releases are present without data loss.
                _ensure_columns()
            db.add(SchemaMigration(version=version, name=name))
            db.commit()
            if name == "nextgen_core":
                try:
                    from app.nextgen import store as _ng_store
                    _ng = _ng_store.init(DB_PATH)
                    result.append("nextgen_core:" + ("ok" if _ng.get("ok") else "failed"))
                except Exception as e:  # visible, never silent
                    result.append(f"nextgen_core_error:{type(e).__name__}")
            result.append(name)
    return {"created_or_applied": result, "db_path": str(DB_PATH), "tables": len(inspect(engine).get_table_names())}


def _ensure_columns() -> None:
    """Additive column checks for forward compatibility of existing user databases."""
    with sqlite3.connect(DB_PATH) as conn:
        expected = {
            "providers": {"last_tested_at": "TEXT"},
            "models": {"latency_ms": "REAL", "priority": "INTEGER DEFAULT 50"},
            "tasks": {"fallback_reason": "TEXT DEFAULT ''", "artifacts": "TEXT DEFAULT '[]'"},
            "models": {"system_prompt": "TEXT DEFAULT ''"},
        }
        for table, cols in expected.items():
            exists = conn.execute(f"PRAGMA table_info({table})").fetchall()
            names = {r[1] for r in exists}
            if not names:
                continue
            for col, ddl in cols.items():
                if col not in names:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        conn.commit()


def backup_db(dest_path: str) -> str:
    import shutil
    from pathlib import Path
    dst = Path(dest_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    # SQLite online backup API avoids inconsistent file copies
    src = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    out = sqlite3.connect(dst)
    src.backup(out)
    out.close()
    src.close()
    return str(dst)


def db_size_bytes() -> int:
    return DB_PATH.stat().st_size if DB_PATH.exists() else 0
