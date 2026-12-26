from __future__ import annotations
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.api.deps import api_error, get_db
from app.database.models import ToolDefinition, ToolExecution
from app.tools.registry import registry
from app.providers.manager import get_client, get_model
from app.database.models import ModelConfig, Provider
from app.toolcall.mode import detect_tool_call_mode

router = APIRouter(prefix="/api/tools", tags=["tools"])


class DetectRequest(BaseModel):
    model_id: str


class ToolCall(BaseModel):
    tool_id: str
    arguments: dict = {}
    authorized_destructive: bool = False


@router.get("")
def list_tools(category: str | None = None):
    return {"tools": registry.list(category=category)}


@router.get("/capabilities")
def tool_call_capabilities(db: Session = Depends(get_db)):
    """Report detected tool-calling method per configured model."""
    rows = []
    for m in db.query(ModelConfig).all():
        caps = m.capabilities or {}
        rows.append({"model_id": m.id, "model": m.model_id,
                     "tool_call_mode": caps.get("tool_call_mode"),
                     "tool_calling": bool(caps.get("tool_calling")),
                     "structured_output": bool(caps.get("structured_output")),
                     "probed_at": caps.get("tool_call_probed_at")})
    return {"models": rows, "engine": "universal", "supported_modes": ["native_openai", "structured_json", "text_json"]}


@router.post("/detect")
async def detect_model_tool_calling(req: DetectRequest, db: Session = Depends(get_db)):
    m = get_model(db, req.model_id)
    if not m:
        raise api_error(KeyError("Model not found"))
    p = db.get(Provider, m.provider_id)
    if not p:
        raise api_error(KeyError("Provider not found"))
    try:
        mode = await detect_tool_call_mode(get_client(db, p), m.model_id)
    except Exception as e:
        raise api_error(e)
    import time
    caps = dict(m.capabilities or {})
    caps.update({"tool_call_mode": mode.value, "tool_calling": True,
                 "structured_output": mode == "structured_json",
                 "tool_call_probed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    m.capabilities = caps
    db.commit()
    return {"model_id": m.id, "model": m.model_id, "tool_call_mode": mode.value, "capabilities": caps}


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
