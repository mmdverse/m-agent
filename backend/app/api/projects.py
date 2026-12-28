from __future__ import annotations
import os
import uuid
from fastapi import APIRouter, Depends
from sqlalchemy import or_
from sqlalchemy.orm import Session
from app.api.deps import api_error, get_db
from app.core import config
from app.database.models import Conversation, FileRecord, Memory, Project, Task, utcnow
from app.files.manager import files
from app.memory.manager import memory
from app.schemas import ProjectCreate

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _projects_dir():
    # Resolve dynamically so filesystem changes and test workspace overrides
    # cannot leave a second, stale projects path behind.
    return config.WORKSPACE_DIR / "projects"


def _reconcile_missing_projects(db: Session) -> None:
    """Drop database-only projects whose workspace directory was removed.

    Manual workspace deletion bypasses the Projects API.  Reconciling here keeps
    that deletion from leaving project-scoped memories that can later be recalled
    as if the repository still existed.
    """
    changed = False
    for p in db.query(Project).all():
        root = _projects_dir() / p.name
        if root.exists():
            continue
        db.query(Memory).filter(Memory.project_id == p.id).delete(synchronize_session=False)
        prefix = str(root.resolve()).rstrip(os.sep) + os.sep
        like_prefix = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        db.query(FileRecord).filter(or_(
            FileRecord.project_id == p.id,
            FileRecord.abs_path == str(root.resolve()),
            FileRecord.abs_path.like(like_prefix, escape="\\"),
        )).delete(synchronize_session=False)
        db.query(Conversation).filter(Conversation.project_id == p.id).update(
            {Conversation.project_id: None}, synchronize_session=False)
        db.query(Task).filter(Task.project_id == p.id).update(
            {Task.project_id: None}, synchronize_session=False)
        db.delete(p)
        changed = True
    if changed:
        db.commit()


def _serialize(p: Project, db: Session) -> dict:
    root = _projects_dir() / p.name
    return {"id": p.id, "name": p.name, "description": p.description,
            "root_path": f"projects/{p.name}", "config": p.config or {},
            "file_count": len(files.list_dir(f"projects/{p.name}")) if root.exists() else 0,
            "memory_count": db.query(Memory).filter_by(project_id=p.id).count(),
            "conversation_count": db.query(Conversation).filter_by(project_id=p.id).count(),
            "task_count": db.query(Task).filter_by(project_id=p.id).count(),
            "created_at": p.created_at, "updated_at": p.updated_at}


@router.get("")
def list_projects(db: Session = Depends(get_db)):
    _reconcile_missing_projects(db)
    return {"projects": [_serialize(p, db) for p in db.query(Project).order_by(Project.created_at.desc()).all()]}


@router.post("")
def create_project(req: ProjectCreate, db: Session = Depends(get_db)):
    name = req.name.strip()
    if any(ch in name for ch in "/\\.."):
        raise api_error(ValueError("Project name contains invalid characters"))
    if db.query(Project).filter_by(name=name).first():
        raise api_error(ValueError("Project name already exists"))
    root = _projects_dir() / name
    root.mkdir(parents=True, exist_ok=True)
    p = Project(id=uuid.uuid4().hex[:16], name=name, description=req.description,
                root_path=str(root))
    db.add(p)
    db.commit()
    db.refresh(p)
    return _serialize(p, db)


@router.get("/{project_id}")
def get_project(project_id: str, db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if not p:
        raise api_error(KeyError("Project not found"))
    if not (_projects_dir() / p.name).exists():
        _reconcile_missing_projects(db)
        raise api_error(KeyError("Project not found"))
    return {**_serialize(p, db), "files": files.list_dir(f"projects/{p.name}"),
            "memories": memory.list(project_id=project_id)}


@router.patch("/{project_id}")
def update_project(project_id: str, description: str | None = None, config: dict | None = None,
                   db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if not p:
        raise api_error(KeyError("Project not found"))
    if description is not None:
        p.description = description
    if config is not None:
        p.config = config
    p.updated_at = utcnow()
    db.commit()
    db.refresh(p)
    return _serialize(p, db)


@router.delete("/{project_id}")
def delete_project(project_id: str, db: Session = Depends(get_db)):
    p = db.get(Project, project_id)
    if not p:
        return {"deleted": False}
    root = _projects_dir() / p.name
    if root.exists():
        files.delete(f"projects/{p.name}")
    # Remove project-scoped state explicitly; SQLite FK SET NULL alone would
    # leave memories behind and make stale clone claims retrievable later.
    db.query(Memory).filter(Memory.project_id == p.id).delete(synchronize_session=False)
    root_resolved = root.resolve()
    prefix = str(root_resolved).rstrip(os.sep) + os.sep
    like_prefix = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    db.query(FileRecord).filter(or_(
        FileRecord.project_id == p.id,
        FileRecord.abs_path == str(root_resolved),
        FileRecord.abs_path.like(like_prefix, escape="\\"),
    )).delete(synchronize_session=False)
    db.query(Conversation).filter(Conversation.project_id == p.id).update(
        {Conversation.project_id: None}, synchronize_session=False)
    db.query(Task).filter(Task.project_id == p.id).update(
        {Task.project_id: None}, synchronize_session=False)
    db.delete(p)
    db.commit()
    return {"deleted": True}
