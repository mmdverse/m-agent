"""Brain management API: versioned prompt layers, decisions, capability metadata, evaluation."""
from __future__ import annotations
import time
from typing import Any
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.brain.eval import EVAL_CASES, run_eval_suite, compare_modes
from app.brain.prompts import activate_version, compile_system_prompt, get_manifest, list_versions, write_layer
from app.database.models import BrainDecision, ModelConfig, SessionLocal, utcnow
from app.providers.capabilities import merge_caps

router = APIRouter(prefix="/api/brain", tags=["brain"])


class ActivateReq(BaseModel):
    version: str


class LayerWriteReq(BaseModel):
    version: str
    path: str
    content: str


class ModelOverlayReq(BaseModel):
    model_id: str
    system_prompt: str


class CapabilityUpdateReq(BaseModel):
    model_id: str
    capabilities: dict[str, Any]


class EvalRunReq(BaseModel):
    modes: list[str] = ["baseline", "brain"]
    suite: str = "brain_v1"


@router.get("/status")
def brain_status():
    with SessionLocal() as db:
        decisions = db.query(BrainDecision).count()
        models = db.query(ModelConfig).count()
    return {"active_prompt_version": list_versions()["active"],
            "versions": list_versions()["versions"],
            "decisions_recorded": decisions,
            "models_with_capability_metadata": models,
            "evaluation_cases": len(EVAL_CASES),
            "limits": {"system_prompt_cannot_bypass_model_or_provider_limits": True,
                       "local_permissions_preserved": True}}


@router.get("/prompts")
def brain_prompts(version: str | None = None, task_type: str = "general"):
    try:
        manifest = get_manifest(version)
        compiled = compile_system_prompt(version=version, task_type=task_type)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"versions": list_versions(), "manifest": manifest,
            "layers": compiled["layers"], "checksum": compiled["checksum"],
            "compiled_preview": compiled["text"][:4000]}


@router.post("/prompts/activate")
def brain_activate(req: ActivateReq):
    try:
        return activate_version(req.version)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/prompts/layers")
def brain_write_layer(req: LayerWriteReq):
    try:
        return write_layer(req.version, req.path, req.content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/decisions")
def brain_decisions(limit: int = 20):
    with SessionLocal() as db:
        rows = db.query(BrainDecision).order_by(BrainDecision.created_at.desc()).limit(min(limit, 100)).all()
        return [{"id": r.id, "run_id": r.run_id, "prompt_version": r.prompt_version,
                 "task_type": r.task_type, "intent_summary": r.intent_summary,
                 "selected_model_id": r.selected_model_id, "selected_agent_id": r.selected_agent_id,
                 "decision": r.decision, "created_at": r.created_at} for r in rows]


@router.post("/models/overlay")
def brain_model_overlay(req: ModelOverlayReq):
    with SessionLocal() as db:
        m = db.get(ModelConfig, req.model_id)
        if not m:
            raise HTTPException(status_code=404, detail="Model not found")
        m.system_prompt = req.system_prompt[:8000]
        db.commit()
        return {"model_id": m.id, "system_prompt_length": len(m.system_prompt)}


@router.post("/models/capabilities")
def brain_model_capabilities(req: CapabilityUpdateReq):
    allowed = {"reasoning", "coding", "context_length", "vision", "image_input", "audio_input",
               "tool_calling", "speed_tier", "cost_tier", "refusal_rate", "open_weight",
               "fine_tuned", "abliterated", "provider_policy_filter", "training_method",
               "model_family", "benchmarks", "system_prompt"}
    patch = {k: v for k, v in req.capabilities.items() if k in allowed}
    if not patch:
        raise HTTPException(status_code=400, detail="No allowed capability keys provided")
    with SessionLocal() as db:
        m = db.get(ModelConfig, req.model_id)
        if not m:
            raise HTTPException(status_code=404, detail="Model not found")
        m.capabilities = merge_caps(m.capabilities, patch)
        db.commit()
        return {"model_id": m.id, "capabilities": m.capabilities}


@router.get("/eval/cases")
def brain_eval_cases():
    return EVAL_CASES


@router.post("/eval/run")
async def brain_eval_run(req: EvalRunReq):
    try:
        return await run_eval_suite(modes=req.modes, suite=req.suite)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:500])


@router.get("/eval/compare")
def brain_eval_compare(suite: str = "brain_v1"):
    return compare_modes(suite=suite)
