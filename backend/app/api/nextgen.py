"""NextGen API surface — observability and direct access to the new subsystems.

Purely additive: no existing route changes shape, so the frozen frontend keeps
working. These endpoints exist so the new engine is *inspectable* rather than a
black box (context traces, memory, artifacts, plans, workers, capacity, policy).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.core import config
from app.database.models import SessionLocal, Task
from app.nextgen import artifacts as art_mod
from app.nextgen import capacity, embeddings, policy, security, store
from app.nextgen.context import ContextEngine
from app.nextgen.eventlog import EventLog
from app.nextgen.memory import MemoryEngine
from app.nextgen.planner import Planner
from app.nextgen.workers import get_workers

router = APIRouter(prefix="/api/nextgen", tags=["nextgen"])
DB = str(config.DB_PATH)


@router.get("/status")
def status() -> dict[str, Any]:
    from app.core.events import events as _events
    mem = MemoryEngine(DB)
    plan = Planner(DB)
    art = art_mod.ArtifactStore(DB)
    log = EventLog(DB)
    return {
        "enabled": bool(config.NEXTGEN_ENABLED),
        "storage": store.capabilities(DB),
        "events": log.stats(),
        "memory": mem.stats(),
        "artifacts": art.stats(),
        "plans": plan.stats(),
        "workers": get_workers(DB).status(),
        "capacity": {"learned": capacity.status(DB)["learned"][:20],
                     "context_budget_max": config.CONTEXT_BUDGET_MAX,
                     "context_fraction": config.CONTEXT_FRACTION},
        "policy": policy.status(),
        "security": security.status(),
        "embeddings": embeddings.status(),
    }


@router.get("/events")
def list_events(conversation_id: str, limit: int = 50, start_seq: int = 0) -> dict[str, Any]:
    log = EventLog(DB)
    return {"conversation_id": conversation_id, "head_seq": log.head_seq(conversation_id),
            "events": log.range(conversation_id, start_seq=start_seq, limit=limit)}


class ContextPreview(BaseModel):
    conversation_id: str
    request: str = "preview"
    system_text: str = "You are m-agent."
    input_tokens: int = 8192
    output_tokens: int = 1024
    tool_tokens: int = 1500
    project_id: str | None = None
    run_id: str | None = None


@router.post("/context/preview")
def context_preview(req: ContextPreview) -> dict[str, Any]:
    ce = ContextEngine(DB)
    out = ce.build(conversation_id=req.conversation_id, request=req.request,
                   system_text=req.system_text, input_tokens=req.input_tokens,
                   output_tokens=req.output_tokens, tool_tokens=req.tool_tokens,
                   project_id=req.project_id, run_id=req.run_id)
    return {"trace": out["trace"], "messages": out["messages"]}


@router.get("/turns")
def turns(conversation_id: str = "", limit: int = 20) -> dict[str, Any]:
    con = store.connect(DB)
    try:
        if conversation_id:
            rows = con.execute("SELECT * FROM turn_traces WHERE conversation_id=?"
                               " ORDER BY created_at DESC LIMIT ?",
                               (conversation_id, limit)).fetchall()
        else:
            rows = con.execute("SELECT * FROM turn_traces ORDER BY created_at DESC LIMIT ?",
                               (limit,)).fetchall()
    finally:
        con.close()
    return {"turns": [dict(r) for r in rows]}


@router.get("/memory/search")
def memory_search(q: str = "", project_id: str | None = None, limit: int = 10) -> dict[str, Any]:
    mem = MemoryEngine(DB)
    return {"query": q, "hits": mem.retrieve(q, project_id=project_id, limit=limit)}


class MemoryAdd(BaseModel):
    kind: str
    content: str
    subject: str | None = None
    scope: str = "project"
    project_id: str | None = None
    importance: float = 0.6
    conversation_id: str = ""


@router.post("/memory")
def memory_add(req: MemoryAdd) -> dict[str, Any]:
    mem = MemoryEngine(DB)
    return mem.add(kind=req.kind, content=req.content, subject=req.subject, scope=req.scope,
                   project_id=req.project_id, importance=req.importance,
                   conversation_id=req.conversation_id, source_kind="api")


@router.get("/artifacts")
def list_artifacts(conversation_id: str = "", run_id: str = "", limit: int = 50) -> dict[str, Any]:
    return {"artifacts": art_mod.ArtifactStore(DB).list(conversation_id=conversation_id or None,
                                                        run_id=run_id or None, limit=limit)}


@router.get("/artifacts/{artifact_id}")
def read_artifact(artifact_id: str, start_line: int = 1, end_line: int | None = None) -> dict[str, Any]:
    from app.api.deps import api_error
    try:
        return art_mod.ArtifactStore(DB).read(artifact_id, start_line=start_line,
                                              end_line=end_line)
    except Exception as e:
        raise api_error(e)


@router.get("/plan")
def get_plan(run_id: str) -> dict[str, Any]:
    p = Planner(DB)
    plan = p.load_plan(run_id)
    if not plan:
        return {"plan": None, "revisions": []}
    return {"plan": plan, "revisions": p.revisions(run_id)}


@router.get("/workers")
def workers_status() -> dict[str, Any]:
    return get_workers(DB).status()


@router.post("/workers/run")
def workers_run(limit: int = 5) -> dict[str, Any]:
    return {"jobs": get_workers(DB).run_once(limit=limit)}


@router.post("/workers/summarize")
def workers_summarize(conversation_id: str, project_id: str | None = None,
                     force: bool = True) -> dict[str, Any]:
    return get_workers(DB).maybe_schedule_summary(conversation_id, project_id=project_id, force=force)


@router.get("/capacity")
def capacity_status() -> dict[str, Any]:
    return capacity.status(DB)


@router.get("/policy/audit")
def policy_audit(limit: int = 50) -> dict[str, Any]:
    return {"audit": policy.recent_audit(limit)}


@router.get("/security")
def security_status() -> dict[str, Any]:
    return security.status()


@router.get("/boot")
def boot_status() -> dict[str, Any]:
    """Last boot sequence record (persisted by nextgen.boot)."""
    store.init(DB)
    con = store.connect(DB)
    try:
        row = con.execute("SELECT value, updated_at FROM nextgen_meta WHERE key='boot:last'").fetchone()
    finally:
        con.close()
    if not row:
        return {"booted": False}
    return {"booted": True, "at": row["updated_at"], **(store.loads(row["value"], {}) or {})}


@router.get("/routing")
def routing_status() -> dict[str, Any]:
    """Capability matrix + learned health per (provider, model)."""
    from app.nextgen import routing
    out = routing.status(DB)
    try:
        from app.database.models import ModelConfig, SessionLocal
        with SessionLocal() as db:
            out["models"] = [{"id": m.id, "model_id": m.model_id,
                              "provider_id": m.provider_id, "status": m.status,
                              "context_window": (m.capabilities or {}).get("context_length")}
                             for m in db.query(ModelConfig).limit(100).all()]
    except Exception as e:
        out["models"] = []
        out["error"] = f"{type(e).__name__}: {e}"
    return out


@router.post("/routing/choose")
def routing_choose(payload: dict[str, Any]) -> dict[str, Any]:
    """Preview the routing decision for a task/context requirement."""
    from app.nextgen import routing
    plan = routing.plan(task=str(payload.get("task") or "answer"),
                        context_tokens=int(payload.get("context_tokens") or 0),
                        need_tools=payload.get("need_tools"),
                        need_vision=bool(payload.get("need_vision")))
    return plan


@router.get("/idempotency")
def idempotency_status(limit: int = 50) -> dict[str, Any]:
    from app.nextgen import idempotency
    return idempotency.stats(limit)


# ------------------------------------------------------------- turn segments
@router.get("/turns/{run_id}/segments")
def turn_segments(run_id: str, limit: int = 500) -> dict[str, Any]:
    """The full progressive trace of one turn (think → tool → recovery → verify → answer)."""
    from app.nextgen import segments
    rows = segments.list_segments(run_id, limit=limit)
    return {"run_id": run_id, "count": len(rows), "segments": rows}


@router.get("/segments")
def conversation_segments(conversation_id: str, limit: int = 200) -> dict[str, Any]:
    from app.nextgen import segments
    rows = segments.by_conversation(conversation_id, limit=limit)
    return {"conversation_id": conversation_id, "count": len(rows), "segments": rows}


@router.get("/segments/stats")
def segments_stats() -> dict[str, Any]:
    from app.nextgen import segments
    return segments.stats(DB)


# --------------------------------------------------------------- self-repair
class RepairIn(BaseModel):
    run_id: str
    allow_self: bool = True
    reproduce: bool = True
    patch_enabled: bool = True     # use the repair channel for code patches
    background: bool = False       # true = durable job, answer immediately


def _repair_engine(allow_self: bool):
    from app.nextgen import repair as repair_mod
    applier = repair_mod.FsApplier(workspace=config.WORKSPACE_DIR, self_root=config.ROOT,
                                   allow_self=allow_self,
                                   python=str(Path(sys.executable)))
    return repair_mod.RepairEngine(DB, applier, workspace=config.WORKSPACE_DIR,
                                   python=str(sys.executable))


@router.post("/repair/jobs")
async def start_repair_job(body: RepairIn) -> dict[str, Any]:
    """Durable repair: returns immediately, survives a closed tab or a dropped socket."""
    from fastapi import HTTPException
    from app.nextgen import repair_runner
    with SessionLocal() as db:
        if not db.get(Task, body.run_id):
            raise HTTPException(status_code=404, detail=f"run not found: {body.run_id}")
    repair_id = repair_runner.create(DB, run_id=body.run_id,
                                     reason="HTTP /repair/jobs")
    asyncio.create_task(repair_runner.start_background(
        DB, repair_id, allow_self=body.allow_self, patch=body.patch_enabled,
        reproduce=body.reproduce, auto_restart=True))
    return {"ok": True, "repair_id": repair_id, "state": "queued", "run_id": body.run_id}


@router.get("/repair/jobs")
def repair_jobs(limit: int = 50, state: str = "") -> dict[str, Any]:
    from app.nextgen import repair_runner
    rows = repair_runner.list_jobs(DB, limit=limit, state=state)
    return {"count": len(rows), "jobs": rows}


@router.get("/repair/jobs/{repair_id}")
def repair_job(repair_id: str) -> dict[str, Any]:
    from fastapi import HTTPException
    from app.nextgen import repair_runner
    row = repair_runner.get(DB, repair_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"repair job not found: {repair_id}")
    return row


@router.get("/repair/channel")
def repair_channel_status() -> dict[str, Any]:
    """Which models the repair channel can actually reach right now."""
    from app.nextgen.repair_model import RepairChannel
    ch = RepairChannel(DB)
    cands = ch.candidates()
    return {"candidates": [{"provider": c["provider"], "model": c["model"],
                            "model_row": c["model_row"]} for c in cands],
            "count": len(cands), "last_error": ch.last_error}


@router.post("/repair")
def repair_run(body: RepairIn) -> dict[str, Any]:
    """Diagnose a failed run from its persisted evidence and repair what is provable.

    Deterministic strategies only (path, json, bytecode, dependency, port, directory);
    anything needing a code patch returns `NEEDS_MODEL` instead of guessing.
    """
    if body.background:
        from app.nextgen import repair_runner
        repair_id = repair_runner.create(DB, run_id=body.run_id, reason="HTTP /repair")
        asyncio.create_task(repair_runner.start_background(
            DB, repair_id, allow_self=body.allow_self, patch=body.patch_enabled,
            reproduce=body.reproduce, auto_restart=False))
        return {"ok": True, "background": True, "repair_id": repair_id,
                "state": "queued", **(repair_runner.get(DB, repair_id) or {})}
    from fastapi import HTTPException
    from app.nextgen import repair_runner
    with SessionLocal() as db:
        if not db.get(Task, body.run_id):
            raise HTTPException(status_code=404, detail=f"run not found: {body.run_id}")
    engine = repair_runner.build_engine(DB, allow_self=body.allow_self,
                                        patch=body.patch_enabled)
    evidence = engine.capture(body.run_id)
    result = engine.run(evidence, run_id=body.run_id,
                        conversation_id=evidence.conversation_id,
                        reproduce=body.reproduce, emit_segments=True)
    return {"ok": True, **result.to_dict()}


@router.get("/repairs")
def repair_history(limit: int = 50) -> dict[str, Any]:
    engine = _repair_engine(True)
    rows = engine.history(limit=limit)
    return {"count": len(rows), "repairs": rows}


@router.get("/repairs/{repair_id}")
def repair_detail(repair_id: str) -> dict[str, Any]:
    from fastapi import HTTPException
    for row in _repair_engine(True).history(limit=500):
        if row["repair_id"] == repair_id:
            return row
    raise HTTPException(status_code=404, detail=f"repair not found: {repair_id}")


# ---------------------------------------------------------------- supervisor
@router.get("/supervisor")
def supervisor_status() -> dict[str, Any]:
    """Is this instance supervised, and what has the supervisor been doing?"""
    from app.nextgen import selfrestart
    return selfrestart.supervisor_state()


@router.post("/supervisor/restart")
def supervisor_restart(reason: str = "requested via API") -> dict[str, Any]:
    """Ask the supervisor for a graceful child restart (no-op without one)."""
    from app.nextgen import selfrestart
    if not selfrestart.supervised():
        return {"accepted": False,
                "note": "this instance is not supervised; start it with scripts/start.sh "
                        "or `python -m app.supervise`"}
    return selfrestart.ask_supervisor_restart(reason)
