"""Durable repair jobs: a repair is a job, not an HTTP request.

Why: the thing being repaired is often the network path the user is talking through.
A repair must survive a closed tab, a dropped WebSocket, a provider outage and even a
process restart of m-agent itself.

Lifecycle (persisted in `repair_jobs`, one row per repair):

    queued ─► running ─► verified ─► restored ─► done
                 │           │
                 │           ├─► restart_pending ─► (boot) done   [backend source changed]
                 │           └─► done                              [data/config fix]
                 └─► failed / needs_model / interrupted

Every phase transition is written before it happens, so nothing is ever half-applied:
the engine snapshots files and checkpoints each attempt, and a crash leaves the job in
`running` which the boot sequence turns into `interrupted` (with the original run still
resumable) instead of a silent loss.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

from app.nextgen import repair as repair_mod
from app.nextgen import segments, selfrestart, store

logger = logging.getLogger("magent.nextgen.repair_runner")

TERMINAL = ("done", "failed", "needs_model", "refused")
BACKEND_EXT = (".py",)


# ------------------------------------------------------------------ storage
def _row(db: str, repair_id: str) -> dict[str, Any] | None:
    try:
        con = store.connect(db)
        try:
            r = con.execute("SELECT * FROM repair_jobs WHERE repair_id=?", (repair_id,)).fetchone()
        finally:
            con.close()
    except Exception:
        return None
    if not r:
        return None
    d = {k: r[k] for k in r.keys()}
    for key in ("restart_paths", "result"):
        d[key] = store.loads(d.get(key), None) if d.get(key) else None
    return d


def _set(db: str, repair_id: str, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = [store.dumps(v) if isinstance(v, (dict, list)) else v for v in fields.values()]
    con = store.connect(db)
    try:
        con.execute(f"UPDATE repair_jobs SET {cols}, updated_at=? WHERE repair_id=?",
                    (*vals, store.now(), repair_id))
    finally:
        con.close()


def create(db: str, *, run_id: str, conversation_id: str = "", parent_run_id: str = "",
           reason: str = "", repair_id: str = "") -> str:
    store.init(db)
    repair_id = repair_id or store.new_id("rep-")
    con = store.connect(db)
    try:
        con.execute(
            "INSERT OR REPLACE INTO repair_jobs(repair_id, run_id, conversation_id,"
            " parent_run_id, state, reason, result, resume_requested, restart_requested,"
            " restart_paths, attempts, error, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (repair_id, run_id, conversation_id, parent_run_id, "queued", reason[:500],
             "", 0, 0, "", 0, "", store.now(), store.now()))
    finally:
        con.close()
    return repair_id


def get(db: str, repair_id: str) -> dict[str, Any] | None:
    return _row(db, repair_id)


def list_jobs(db: str, limit: int = 50, state: str = "") -> list[dict[str, Any]]:
    store.init(db)
    con = store.connect(db)
    try:
        if state:
            rows = con.execute("SELECT * FROM repair_jobs WHERE state=? ORDER BY created_at DESC"
                               " LIMIT ?", (state, int(limit))).fetchall()
        else:
            rows = con.execute("SELECT * FROM repair_jobs ORDER BY created_at DESC LIMIT ?",
                               (int(limit),)).fetchall()
    finally:
        con.close()
    return [_row(db, r["repair_id"]) or {} for r in rows]


def recover_interrupted(db: str) -> dict[str, Any]:
    """Boot: a job that was running when the process died is interrupted, not lost."""
    store.init(db)
    con = store.connect(db)
    try:
        rows = con.execute("SELECT repair_id FROM repair_jobs WHERE state IN"
                           " ('queued','running')").fetchall()
        for r in rows:
            con.execute("UPDATE repair_jobs SET state='interrupted', error=?, updated_at=?"
                        " WHERE repair_id=?",
                        ("interrupted by process restart", store.now(), r["repair_id"]))
    finally:
        con.close()
    return {"interrupted": [r["repair_id"] for r in rows]}


# -------------------------------------------------------------------- engine
def build_engine(db: str, *, allow_self: bool = True, patch: bool = True,
                 conversation_id: str = "") -> repair_mod.RepairEngine:
    from app.core import config
    import sys
    applier = repair_mod.FsApplier(workspace=config.WORKSPACE_DIR, self_root=config.ROOT,
                                   allow_self=allow_self, python=sys.executable)
    provider: Callable[..., str | None] | None = None
    if patch:
        from app.nextgen.repair_model import RepairChannel
        channel = RepairChannel(db, preferred_model_id=os.getenv("M_AGENT_REPAIR_MODEL", ""))

        def provider(failure, action):  # noqa: ANN001 - engine callback shape
            path = action.params.get("path") or ""
            if not path:
                return None
            try:
                content = applier.read(path)
            except Exception:
                return None
            text = channel.propose_patch(
                path=path, content=content,
                failure_text=(failure.evidence.text() if failure.evidence else failure.signature),
                failure_kind=failure.klass, conversation_id=conversation_id)
            if text and channel.last_model:
                logger.info("repair_patch_from model=%s file=%s", channel.last_model, path)
            return text

    return repair_mod.RepairEngine(db, applier, workspace=config.WORKSPACE_DIR,
                                   python=sys.executable, patch_provider=provider)


def execute(db: str, repair_id: str, *, allow_self: bool = True, patch: bool = True,
            reproduce: bool = True, auto_restart: bool = True) -> dict[str, Any]:
    """Run one repair job to a terminal state. Safe to call from a worker thread."""
    job = _row(db, repair_id)
    if not job:
        return {"ok": False, "error": "repair job not found", "repair_id": repair_id}
    run_id = job.get("run_id") or ""
    # The failure lives in the parent turn; segments belong to this repair turn.
    evidence_run = job.get("parent_run_id") or run_id
    conversation_id = job.get("conversation_id") or ""
    _set(db, repair_id, state="running", attempts=int(job.get("attempts") or 0) + 1)
    try:
        engine = build_engine(db, allow_self=allow_self, patch=patch,
                              conversation_id=conversation_id)
        evidence = engine.capture(evidence_run)
        result = engine.run(evidence, run_id=run_id, conversation_id=conversation_id,
                            reproduce=reproduce, emit_segments=True)
        payload = result.to_dict()
        touched = [f for a in result.attempts for f in (a.files or [])]
        state = "verified" if result.status in ("REPAIRED", "IMPROVED") else (
            "needs_model" if result.status == "NEEDS_MODEL" else "failed")
        _set(db, repair_id, state=state, result=payload,
             restart_paths=store.dumps(touched))

        out: dict[str, Any] = {"ok": True, "repair_id": repair_id, "status": result.status,
                               "state": state, "attempts": len(result.attempts),
                               "klass": result.klass,
                               "attempt_kinds": [a.kind for a in result.attempts],
                               "next_step": result.next_step or result.diagnosis,
                               "touched": touched, "restart": None, "resume": None}

        if state != "verified":
            _seg(run_id, conversation_id, "repair", "error",
                 f"repair {result.status}: {result.klass}",
                 result.next_step or result.diagnosis)
            _set(db, repair_id, state="done" if state == "failed" else state)
            return out

        # A green fix: does it need a reload, and does the original turn come back?
        needs_backend_restart = bool(selfrestart.backend_files(touched))
        frontend = selfrestart.touches_frontend(touched)
        if frontend:
            build = selfrestart.rebuild_frontend()
            out["frontend_build"] = build
            _seg(run_id, conversation_id, "repair",
                 "ok" if build.get("ok") else "error",
                 "frontend rebuilt" if build.get("ok") else "frontend build failed",
                 str(build.get("output") or build.get("skipped") or build.get("error") or "")[:400])
        if needs_backend_restart and auto_restart:
            smoke = selfrestart.smoke(tests=[])
            out["smoke"] = smoke
            if not smoke["ok"]:
                engine.rollback(result)
                _set(db, repair_id, state="failed",
                     result=store.dumps({**payload, "rolled_back": result.rolled_back,
                                         "smoke_failed": smoke}))
                _seg(run_id, conversation_id, "repair", "error",
                     "fix failed the smoke gate — rolled back, no restart",
                     str(smoke["checks"])[:600])
                out.update({"ok": False, "state": "failed", "reason": "smoke_gate"})
                return out
            rr = selfrestart.request_restart(db, repair_id=repair_id, run_id=run_id,
                                             conversation_id=conversation_id, paths=touched,
                                             resume=True, reason=f"depair {result.klass}")
            out["restart"] = rr
            _set(db, repair_id, state="restart_pending")
            _seg(run_id, conversation_id, "repair", "ok",
                 "backend source fixed — restarting to load it, then the turn resumes",
                 json.dumps(rr, ensure_ascii=False)[:600])
            return out

        # Data/config fix: the running process is fine, so the turn can resume at once.
        # The resume itself must happen on the event loop (asyncio), never in this
        # worker thread — the async wrapper does it and reports back here.
        _set(db, repair_id, state="done", resume_requested=1)
        out["resume_requested"] = bool(evidence_run)
        out["resume_target"] = evidence_run
        _seg(run_id, conversation_id, "repair", "ok",
             "repaired; resuming the interrupted turn",
             f"resume queued for {evidence_run}")
        return out
    except Exception as e:
        logger.exception("repair_job_failed repair_id=%s", repair_id)
        _set(db, repair_id, state="failed", error=f"{type(e).__name__}: {e}"[:900])
        return {"ok": False, "repair_id": repair_id, "error": f"{type(e).__name__}: {e}"}


def _resume(run_id: str) -> bool:
    """Synchronous resume (only valid on a thread that owns a running loop)."""
    if not run_id:
        return False
    try:
        from app.agent.orchestrator import orchestrator
        return bool(orchestrator.resume(run_id))
    except Exception:
        logger.exception("repair_resume_failed run_id=%s", run_id)
        return False


async def resume_turn(run_id: str) -> bool:
    """Resume a turn from the event loop; used after a verified repair."""
    if not run_id:
        return False
    try:
        return _resume(run_id)
    except Exception:
        return False


def _seg(run_id: str, conversation_id: str, kind: str, status: str, title: str, body: str) -> None:
    if not run_id:
        return
    try:
        segments.append(run_id=run_id, conversation_id=conversation_id, kind=kind,
                        status=status, title=title, body=body)
    except Exception:
        pass


async def execute_async(db: str, repair_id: str, **kwargs: Any) -> dict[str, Any]:
    """Run a job off the event loop: the HTTP/WS layer is never blocked by a repair."""
    out = await asyncio.to_thread(execute, db, repair_id, **kwargs)
    job = _row(db, repair_id) or {}
    repair_run = job.get("run_id") or ""
    target = out.get("resume_target") or job.get("parent_run_id") or repair_run
    if out.get("resume_requested") and not out.get("resume"):
        ok = await resume_turn(target)
        out["resume"] = ok
        try:
            _set(db, repair_id, resume_requested=0 if ok else 1)
        except Exception:
            pass
        _seg(repair_run, job.get("conversation_id") or "", "repair",
             "ok" if ok else "info",
             "the interrupted turn resumed" if ok else "repair done; resume was not possible",
             f"resume target {target}")
    return out


async def start_background(db: str, repair_id: str, **kwargs: Any) -> None:
    try:
        await execute_async(db, repair_id, **kwargs)
    except Exception:
        logger.exception("repair_background_failed repair_id=%s", repair_id)
