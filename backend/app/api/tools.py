from __future__ import annotations
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.api.deps import api_error, get_db
from app.database.models import ToolDefinition, ToolExecution
from app.tools.registry import registry

router = APIRouter(prefix="/api/tools", tags=["tools"])


class ToolCall(BaseModel):
    tool_id: str
    arguments: dict = {}
    authorized_destructive: bool = False


@router.get("")
def list_tools(category: str | None = None):
    return {"tools": registry.list(category=category)}


@router.get("/executions")
def tool_executions(limit: int = 50, db: Session = Depends(get_db)):
    rows = db.query(ToolExecution).order_by(ToolExecution.started_at.desc()).limit(limit).all()
    return {"executions": [{"id": r.id, "task_id": r.task_id, "tool_id": r.tool_id,
                            "agent_id": r.agent_id, "status": r.status, "output": r.output[:2000],
                            "error": r.error, "duration_ms": r.duration_ms,
                            "started_at": r.started_at, "finished_at": r.finished_at} for r in rows]}


@router.patch("/{tool_id}")
def set_tool_enabled(tool_id: str, enabled: bool, db: Session = Depends(get_db)):
    spec = registry.get(tool_id)
    if not spec:
        raise api_error(KeyError("Tool not found"))
    spec.enabled = enabled
    rec = db.get(ToolDefinition, tool_id)
    if rec:
        rec.enabled = enabled
        db.commit()
    return {"tool_id": tool_id, "enabled": enabled}


@router.post("/call")
async def call_tool(req: ToolCall):
    try:
        return await registry.execute(req.tool_id, req.arguments,
                                      ctx={"authorized_destructive": req.authorized_destructive})
    except Exception as e:
        raise api_error(e)
