from __future__ import annotations
from fastapi import APIRouter
from app.api.deps import api_error
from app.schemas import TerminalRequest
from app.terminal.executor import terminal

router = APIRouter(prefix="/api/terminal", tags=["terminal"])


@router.post("/execute")
async def execute(req: TerminalRequest):
    try:
        return await terminal.execute(req.command, cwd=req.cwd, timeout=req.timeout,
                                      background=req.background,
                                      authorized_destructive=req.authorized_destructive)
    except Exception as e:
        raise api_error(e)


@router.get("/processes")
def processes():
    return {"processes": terminal.list_processes()}


@router.get("/executions/{execution_id}")
def execution(execution_id: str):
    rec = terminal.get(execution_id)
    if not rec:
        raise api_error(KeyError("Execution not found"))
    return rec


@router.post("/executions/{execution_id}/cancel")
def cancel(execution_id: str):
    return {"cancelled": terminal.cancel(execution_id)}


@router.post("/stop-pid/{pid}")
def stop_pid(pid: int):
    return terminal.stop_pid(pid)
