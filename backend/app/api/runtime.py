"""Runtime permission matrix, workspace scope and background-job API."""
from __future__ import annotations

import asyncio
import json
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from app.api.deps import api_error
from app.runtime.permissions import permissions, policy_mode, set_policy_mode
from app.workspace.scope import check_scope, scope_config
from app.runtime.jobs import jobs

router = APIRouter(prefix="/api/runtime", tags=["runtime"])


@router.get("/permissions")
def get_permissions():
    return permissions.matrix()


@router.post("/permissions/mode")
def set_mode(body: dict):
    try:
        mode = set_policy_mode(str(body.get("mode") or ""))
        return {"mode": mode, "matrix": permissions.matrix()}
    except Exception as e:
        raise api_error(e)


@router.get("/approvals")
def list_approvals(run_id: str = ""):
    return {"pending": permissions.pending(run_id=run_id)}


@router.post("/approvals/{approval_id}/decide")
def decide_approval(approval_id: str, body: dict):
    return permissions.decide(approval_id, str(body.get("duration") or "once"),
                              approved=bool(body.get("approved", True)))


@router.post("/approvals/revoke")
def revoke_approvals(body: dict | None = None):
    body = body or {}
    return permissions.revoke(run_id=str(body.get("run_id") or ""),
                              conversation_id=str(body.get("conversation_id") or ""))


@router.get("/scope")
def get_scope():
    return scope_config.as_dict()


@router.post("/scope")
def set_scope(body: dict):
    try:
        return scope_config.configure(in_scope=body.get("in_scope"), mode=body.get("mode"))
    except Exception as e:
        raise api_error(e)


@router.post("/scope/check")
def scope_check(body: dict):
    return check_scope(str(body.get("command") or ""), target=body.get("target"),
                       user_text=str(body.get("user_text") or ""))


class JobStart(BaseModel):
    command: str
    cwd: str = ""
    timeout: int | None = None
    background: bool = True


@router.post("/jobs")
async def start_job(body: JobStart):
    try:
        return await jobs.start(body.command, cwd=body.cwd, timeout=body.timeout)
    except Exception as e:
        raise api_error(e)


@router.get("/jobs")
def list_jobs():
    return {"jobs": jobs.list()}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, after_offset: int = 0):
    snap = jobs.status(job_id, after_offset=after_offset)
    if snap is None:
        return {"error": "Unknown job"}
    return snap


@router.get("/jobs/{job_id}/stream")
async def stream_job(job_id: str, after_offset: int = 0):
    async def gen():
        async for chunk in jobs.stream(job_id, after_offset=after_offset):
            if chunk:
                yield chunk
    return StreamingResponse(gen(), media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/jobs/{job_id}/stop")
def stop_job(job_id: str):
    return {"stopped": jobs.stop(job_id)}


@router.get("/decision-defaults")
def get_decision_defaults():
    """Clause 9: live report of runtime-owned defaults (no model guesses)."""
    from app.runtime.decision_defaults import defaults_report
    return defaults_report()


@router.post("/request/compile")
def post_compile_request(body: dict):
    """Clause 8: inspect the compiled request for a user turn."""
    from app.runtime.request_compiler import compile_request, compiled_block
    c = compile_request(str(body.get("message") or ""),
                        conversation_id=str(body.get("conversation_id") or ""),
                        run_id=str(body.get("run_id") or ""),
                        attachments=body.get("attachments") or [],
                        artifact_hint=body.get("artifact_hint"))
    return {"compiled": c, "block": compiled_block(c, last=True)}


@router.get("/metrics")
def get_metrics():
    """Clause 16: live per-(model x artifact_type) success/refusal rates."""
    from app.runtime.metrics import metrics
    return metrics.report()


# Clause 3 — canonical job endpoints: GET /api/jobs/{id}/stream?offset=, DELETE cancel.
jobs_router = APIRouter(prefix="/api/jobs", tags=["runtime-jobs"])


@jobs_router.get("/{job_id}/stream")
async def stream_job_offset(job_id: str, offset: int = 0):
    async def gen():
        async for chunk in jobs.stream(job_id, after_offset=offset):
            if chunk:
                yield chunk
    return StreamingResponse(gen(), media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@jobs_router.get("/{job_id}")
def get_job_offset(job_id: str, offset: int = 0):
    snap = jobs.status(job_id, after_offset=offset)
    if snap is None:
        return {"error": "Unknown job"}
    return snap


@jobs_router.delete("/{job_id}")
def cancel_job(job_id: str):
    return {"job_id": job_id, "cancelled": jobs.stop(job_id)}


@router.get("/paths")
def get_paths_report():
    """Clauses 1/7/8/9/10: real path, reluctance, decomposition and concurrency facts."""
    from app.runtime import paths, reluctance, decomposition, concurrency
    return {
        "paths": paths.path_report(),
        "reluctance": reluctance.report(),
        "decomposition": decomposition.report(),
        "concurrency": concurrency.gate.stats(),
    }


@router.get("/checkpoints/{run_id}")
def get_checkpoint(run_id: str):
    """Clause 5: live checkpoint digest for a job/run."""
    from app.runtime.checkpoints import checkpoints
    return checkpoints.report(run_id)
