from __future__ import annotations
import uuid
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.agent.orchestrator import orchestrator
from app.core.events import events
from app.database.models import Conversation, Message, Task, utcnow
from app.schemas import ChatRequest
from app.api.deps import api_error, get_db

router = APIRouter(prefix="/api/conversations", tags=["conversations"])


class RenameReq(BaseModel):
    title: str


def _serialize_conv(c: Session, db: Session) -> dict:
    return {"id": c.id, "title": c.title, "project_id": c.project_id, "model_id": c.model_id,
            "auto_model": c.auto_model, "summary": c.summary,
            "message_count": db.query(Message).filter_by(conversation_id=c.id).count(),
            "created_at": c.created_at, "updated_at": c.updated_at}


@router.get("")
def list_conversations(q: str = "", project_id: str | None = None, db: Session = Depends(get_db)):
    query = db.query(Conversation)
    if project_id:
        query = query.filter(Conversation.project_id == project_id)
    if q:
        query = query.filter(Conversation.title.contains(q))
    items = query.order_by(Conversation.updated_at.desc()).limit(200).all()
    return {"conversations": [_serialize_conv(c, db) for c in items]}


@router.post("")
def create_conversation(payload: dict | None = None, db: Session = Depends(get_db)):
    data = payload or {}
    c = Conversation(id=uuid.uuid4().hex[:16], title=data.get("title", "New conversation"),
                     project_id=data.get("project_id"), model_id=data.get("model_id"),
                     auto_model=data.get("auto_model", True))
    db.add(c)
    db.commit()
    db.refresh(c)
    return _serialize_conv(c, db)


@router.get("/{conv_id}")
def get_conversation(conv_id: str, db: Session = Depends(get_db)):
    c = db.get(Conversation, conv_id)
    if not c:
        raise api_error(KeyError("Conversation not found"))
    msgs = db.query(Message).filter_by(conversation_id=conv_id).order_by(Message.created_at, Message.id).all()
    return {**_serialize_conv(c, db),
            "messages": [{"id": m.id, "role": m.role, "content": m.content, "run_id": m.run_id,
                          "model_id": m.model_id, "metadata": m.metadata_json or {},
                          "created_at": m.created_at} for m in msgs]}


@router.patch("/{conv_id}")
def rename_conversation(conv_id: str, req: RenameReq, db: Session = Depends(get_db)):
    c = db.get(Conversation, conv_id)
    if not c:
        raise api_error(KeyError("Conversation not found"))
    c.title = req.title[:200]
    c.updated_at = utcnow()
    db.commit()
    return _serialize_conv(c, db)


@router.delete("/{conv_id}")
def delete_conversation(conv_id: str, db: Session = Depends(get_db)):
    c = db.get(Conversation, conv_id)
    if not c:
        return {"deleted": False}
    db.delete(c)
    db.commit()
    return {"deleted": True}


@router.post("/chat")
async def chat(req: ChatRequest):
    """Start a real autonomous task; stream events via WebSocket /ws/events."""
    try:
        return await orchestrator.start(req)
    except Exception as e:
        raise api_error(e)
