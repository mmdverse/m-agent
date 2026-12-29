"""NextGen boot sequence: schema, secret migration, legacy replay, crash recovery.

Called once from the FastAPI lifespan. Every step is idempotent and reports what it
did so nothing happens silently.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from app.core import config
from app.nextgen import store
from app.nextgen.planner import Planner
from app.nextgen.security import migrate_provider_keys
from app.nextgen.workers import get_workers

logger = logging.getLogger("magent.nextgen.boot")
DB = str(config.DB_PATH)


def replay_legacy_messages(batch: int = 2000) -> dict[str, Any]:
    """Copy `messages` into the event log until parity. Safe to re-run."""
    from app.nextgen.eventlog import get_log
    from app.database.models import SessionLocal, Message
    log = get_log(DB)
    inserted = skipped = total = 0
    with SessionLocal() as db:
        q = db.query(Message).order_by(Message.created_at, Message.id).yield_per(batch)
        chunk: list[dict[str, Any]] = []
        for m in q:
            chunk.append({"id": m.id, "conversation_id": m.conversation_id, "role": m.role,
                          "content": m.content, "run_id": m.run_id, "created_at": m.created_at})
            total += 1
            if len(chunk) >= batch:
                res = log.migrate_messages(chunk)
                inserted += res["inserted"]
                skipped += res["skipped"]
                chunk = []
        if chunk:
            res = log.migrate_messages(chunk)
            inserted += res["inserted"]
            skipped += res["skipped"]
    result = {"messages": total, "inserted": inserted, "skipped": skipped}
    logger.info("nextgen_event_replay %s", result)
    return result


def recover_stale_tasks() -> dict[str, Any]:
    """A task must never stay `running` forever after a crash (audit R1/F10)."""
    from app.database.models import SessionLocal, Task
    interrupted = []
    with SessionLocal() as db:
        for t in db.query(Task).filter(Task.status.in_(("running", "queued"))).all():
            if t.finished_at:
                continue
            t.status = "interrupted"
            t.error = (t.error or "")[:1500] + " | interrupted by process restart"
            interrupted.append(t.id)
        if interrupted:
            db.commit()
    steps = Planner(DB).mark_stale_running()
    return {"tasks": interrupted, "steps": steps}


def boot(*, start_workers: bool = True, migrate: bool = True) -> dict[str, Any]:
    store.init(DB)
    out: dict[str, Any] = {"migrate": bool(migrate)}
    # 1) secrets at rest
    try:
        from app.database.models import SessionLocal
        with SessionLocal() as db:
            out["provider_keys"] = migrate_provider_keys(db)
    except Exception as e:
        out["provider_keys"] = {"error": f"{type(e).__name__}: {e}"}
    # 2) crash recovery
    try:
        out["recovery"] = recover_stale_tasks()
    except Exception as e:
        out["recovery"] = {"error": f"{type(e).__name__}: {e}"}
    # 3) self-repair bookkeeping: interrupted jobs + turns waiting to be resumed
    try:
        from app.nextgen import repair_runner, selfrestart
        out["repairs"] = repair_runner.recover_interrupted(DB)
        out["repair_resume"] = selfrestart.consume_on_boot(DB)
    except Exception as e:
        out["repairs"] = {"error": f"{type(e).__name__}: {e}"}

    # 4) workers
    try:
        w = get_workers(DB)
        w.queue.enqueue("recover_tasks", dedupe_key=f"recover:{store.now()[:13]}")
        out["workers"] = w.start() if start_workers else {"started": False}
    except Exception as e:
        out["workers"] = {"error": f"{type(e).__name__}: {e}"}
    try:
        # Durable boot record: queryable at /api/nextgen/status regardless of log setup.
        con = store.connect(DB)
        try:
            con.execute(
                "INSERT INTO nextgen_meta(key, value, updated_at) VALUES('boot:last', ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (store.dumps({**out, "at": store.now()}), store.now()))
        finally:
            con.close()
    except Exception:
        logger.exception("nextgen_boot_record_failed")
    logger.info("nextgen_boot %s", json.dumps(out, default=str)[:600])
    return out
