from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.api.deps import api_error
from app.memory.manager import memory
from app.schemas import MemoryCreate

router = APIRouter(prefix="/api/memory", tags=["memory"])


class MemoryUpdate(BaseModel):
    content: str | None = None
    importance: float | None = None
    tags: list[str] | None = None


@router.get("")
def list_memories(category: str | None = None, project_id: str | None = None,
                  q: str = "", limit: int = 100):
    return {"memories": memory.list(category=category, project_id=project_id, query=q, limit=limit)}


@router.get("/retrieve")
def retrieve(q: str, project_id: str | None = None, limit: int = 6):
    return {"memories": memory.retrieve(q, project_id=project_id, limit=limit)}


@router.get("/summarize")
def summarize(category: str | None = None, project_id: str | None = None):
    return memory.summarize(category=category, project_id=project_id)


@router.post("")
def add_memory(req: MemoryCreate):
    try:
        return memory.add(req.category, req.content, project_id=req.project_id,
                          conversation_id=req.conversation_id, tags=req.tags,
                          importance=req.importance)
    except Exception as e:
        raise api_error(e)


@router.patch("/{memory_id}")
def update_memory(memory_id: str, req: MemoryUpdate):
    res = memory.update(memory_id, **req.model_dump(exclude_none=True))
    if not res:
        raise api_error(KeyError("Memory not found"))
    return res


@router.delete("/{memory_id}")
def delete_memory(memory_id: str):
    return {"deleted": memory.delete(memory_id)}
