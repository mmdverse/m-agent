from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.api.deps import api_error
from app.skills.manager import skills
from app.schemas import SkillCreate

router = APIRouter(prefix="/api/skills", tags=["skills"])


class SkillUpdate(BaseModel):
    instructions: str | None = None
    description: str | None = None
    enabled: bool | None = None


class SkillInstall(BaseModel):
    source: str


class SkillExecute(BaseModel):
    input: str = ""
    script: str = ""


@router.get("")
def list_skills():
    return {"skills": skills.list()}


@router.get("/discover")
def discover(q: str):
    return {"skills": skills.discover(q)}


@router.post("")
def create_skill(req: SkillCreate):
    try:
        return skills.create(req.name, req.description, req.instructions, req.scripts)
    except Exception as e:
        raise api_error(e)


@router.post("/install")
def install_skill(req: SkillInstall):
    try:
        return skills.install(req.source)
    except Exception as e:
        raise api_error(e)


@router.get("/{skill_id}")
def get_skill(skill_id: str):
    try:
        return skills.load(skill_id)
    except Exception as e:
        raise api_error(e)


@router.patch("/{skill_id}")
def update_skill(skill_id: str, req: SkillUpdate):
    try:
        return skills.update(skill_id, **req.model_dump(exclude_none=True))
    except Exception as e:
        raise api_error(e)


@router.post("/{skill_id}/validate")
def validate_skill(skill_id: str):
    from pathlib import Path
    try:
        return skills.validate_folder(Path(skills._path(skill_id)))
    except Exception as e:
        raise api_error(e)


@router.post("/{skill_id}/test")
def test_skill(skill_id: str, input: str = ""):
    try:
        return skills.test(skill_id, input_text=input)
    except Exception as e:
        raise api_error(e)


@router.post("/{skill_id}/execute")
async def execute_skill(skill_id: str, req: SkillExecute):
    try:
        return await skills.execute(skill_id, input_text=req.input, script=req.script)
    except Exception as e:
        raise api_error(e)


@router.delete("/{skill_id}")
def delete_skill(skill_id: str):
    return {"deleted": skills.delete(skill_id)}
