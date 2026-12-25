from __future__ import annotations
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.agent.orchestrator import orchestrator
from app.api.deps import api_error, get_db
from app.database.models import ExecutionLog, Task, TaskStep, ToolExecution

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


def _serialize_task(t: Task) -> dict:
    return {"id": t.id, "conversation_id": t.conversation_id, "project_id": t.project_id,
            "request": t.request, "status": t.status, "plan": t.plan or {},
            "result": t.result, "selected_model": t.selected_model,
            "selection_reason": t.selection_reason, "fallback_reason": t.fallback_reason,
            "error": t.error, "artifacts": t.artifacts or [],
            "created_at": t.created_at, "updated_at": t.updated_at, "finished_at": t.finished_at,
            "steps": [{"id": s.id, "order_index": s.order_index, "title": s.title,
                       "description": s.description, "agent_id": s.agent_id,
                       "tool_name": s.tool_name, "depends_on": s.depends_on or [],
                       "status": s.status, "result": s.result, "error": s.error,
                       "attempts": s.attempts, "started_at": s.started_at,
                       "finished_at": s.finished_at, "duration_ms": s.duration_ms}
                      for s in t.steps]}


@router.get("")
def list_tasks(status: str | None = None, limit: int = 50, db: Session = Depends(get_db)):
    q = db.query(Task)
    if status:
        q = q.filter(Task.status == status)
    return {"tasks": [_serialize_task(t) for t in q.order_by(Task.created_at.desc()).limit(limit).all()]}


@router.get("/{run_id}")
def get_task(run_id: str, db: Session = Depends(get_db)):
    t = db.get(Task, run_id)
    if not t:
        raise api_error(KeyError("Task not found"))
    return _serialize_task(t)


@router.get("/{run_id}/timeline")
def task_timeline(run_id: str, db: Session = Depends(get_db)):
    t = db.get(Task, run_id)
    if not t:
        raise api_error(KeyError("Task not found"))
    steps = [{"kind": "step", "id": s.id, "title": s.title, "agent": s.agent_id,
              "tool": s.tool_name, "status": s.status, "duration_ms": s.duration_ms,
              "result": s.result[:1000], "error": s.error, "started_at": s.started_at} for s in t.steps]
    tools = [{"kind": "tool", "id": e.id, "title": e.tool_id, "agent": e.agent_id,
              "tool": e.tool_id, "status": e.status, "duration_ms": e.duration_ms,
              "result": e.output[:1000], "error": e.error, "started_at": e.started_at}
             for e in db.query(ToolExecution).filter_by(task_id=run_id).order_by(ToolExecution.started_at).all()]
    logs = [{"kind": "event", "id": str(l.id), "title": l.message, "component": l.component,
             "status": l.level, "result": "", "error": "", "started_at": l.created_at}
            for l in db.query(ExecutionLog).filter_by(run_id=run_id).order_by(ExecutionLog.id).all()]
    events_list = sorted(steps + tools + logs, key=lambda x: x.get("started_at") or "")
    return {"run_id": run_id, "status": t.status, "selection_reason": t.selection_reason,
            "fallback_reason": t.fallback_reason, "events": events_list}


@router.post("/{run_id}/stop")
def stop_task(run_id: str):
    return {"stopped": orchestrator.stop(run_id)}


@router.post("/{run_id}/resume")
async def resume_task(run_id: str):
    return {"resumed": orchestrator.resume(run_id)}
