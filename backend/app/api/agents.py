from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Any
from app.agent.registry import registry
from app.api.deps import api_error

router = APIRouter(prefix="/api/agents", tags=["agents"])


class AgentCreate(BaseModel):
    name: str
    description: str = ""
    system_prompt: str = ""
    available_tools: list[str] | None = None
    preferred_model: str | None = None
    timeout: int = 90


class AgentUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    preferred_model: str | None = None
    fallback_model: str | None = None
    available_tools: list[str] | None = None
    execution_policy: dict[str, Any] | None = None
    timeout: int | None = None
    resource_budget: dict[str, Any] | None = None
    enabled: bool | None = None


@router.get("")
def list_agents(enabled_only: bool = False):
    return {"agents": registry.list(enabled_only=enabled_only)}


@router.post("")
def create_agent(req: AgentCreate):
    try:
        return registry.create(**req.model_dump())
    except Exception as e:
        raise api_error(e)


@router.get("/{agent_id}")
def get_agent(agent_id: str):
    a = registry.get(agent_id)
    if not a:
        raise api_error(KeyError("Agent not found"))
    return a


@router.patch("/{agent_id}")
def update_agent(agent_id: str, req: AgentUpdate):
    try:
        return registry.update(agent_id, **req.model_dump(exclude_none=True))
    except Exception as e:
        raise api_error(e)


@router.delete("/{agent_id}")
def delete_agent(agent_id: str):
    return {"deleted": registry.delete(agent_id)}


@router.get("/{agent_id}/history")
def agent_history(agent_id: str, limit: int = 50):
    from app.database.models import AgentRun, SessionLocal
    with SessionLocal() as db:
        rows = db.query(AgentRun).filter_by(agent_id=agent_id).order_by(AgentRun.started_at.desc()).limit(limit).all()
    return {"runs": [{"id": r.id, "task_id": r.task_id, "step_id": r.step_id,
                      "model_id": r.model_id, "status": r.status,
                      "input_summary": r.input_summary, "output_summary": r.output_summary,
                      "error": r.error, "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                      "started_at": r.started_at, "finished_at": r.finished_at} for r in rows]}
