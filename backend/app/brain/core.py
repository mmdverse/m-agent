"""M-Agent Core Brain: unified intent → prompt → model/agent/tool decision engine.

Additive decision layer used by the existing Orchestrator / Planner / Executor / Router.
It does not replace or duplicate their execution logic; it supplies the decision record,
compiled layered system prompt and refusal-aware model order.
"""
from __future__ import annotations
import uuid
from typing import Any

from app.brain.intent import analyze_intent
from app.brain.prompts import compile_system_prompt, redact_secrets
from app.brain.refusal import classify_provider_error, classify_response
from app.database.models import BrainDecision, SessionLocal


def _safe_name(v: Any) -> str:
    return redact_secrets(str(v or ""))[:800]


def decide(
    *,
    message: str,
    run_id: str,
    conversation: dict[str, Any] | None = None,
    memory_items: list[dict[str, Any]] | None = None,
    models: list[dict[str, Any]] | None = None,
    agents: list[dict[str, Any]] | None = None,
    tools: list[str] | None = None,
    router_fn: Any = None,
    select_fn: Any = None,
    fallback_fn: Any = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the complete brain decision for a chat run, and persist an auditable record."""
    conv = conversation or {}
    ctx = dict(context or {})
    ctx.setdefault("has_attachments", bool(conv.get("has_attachments")))
    intent = analyze_intent(message, context=ctx)
    _compiled = ctx.get("compiled_request")
    if _compiled and _compiled.get("intent"):
        intent["artifact_type"] = _compiled["artifact_type"]
        intent["compiled_request"] = _compiled
    tt = intent["task_type"]

    # Model preference from router when injected; otherwise from supplied model list
    selected_model: dict[str, Any] | None = None
    fallback_models: list[Any] = []
    if router_fn is not None:
        try:
            result = router_fn(message)
            selected_model = getattr(result, "model", result)  # accept Selection or model dict
            if selected_model is not None and not isinstance(selected_model, dict):
                selected_model = {
                    "id": selected_model.id, "provider_id": selected_model.provider_id,
                    "model_id": selected_model.model_id, "display_name": selected_model.display_name,
                    "capabilities": selected_model.capabilities, "latency_ms": selected_model.latency_ms,
                    "priority": selected_model.priority, "is_default": selected_model.is_default,
                    "system_prompt": getattr(selected_model, "system_prompt", ""),
                }
        except Exception as e:
            from app.monitoring.swallowed import note as _note
            _note("brain.router_fn", e)
            selected_model = None
    if selected_model is None and models:
        caps = intent["requirements"]
        ranked = sorted(
            models,
            key=lambda m: (
                -int(bool((m.get("capabilities") or {}).get("tool_calling")) and caps["tool_calling"]),
                -int(bool((m.get("capabilities") or {}).get("vision")) and caps["image_input"]),
                -int(bool((m.get("capabilities") or {}).get("reasoning")) and caps["reasoning"]),
                -int(float((m.get("capabilities") or {}).get("refusal_rate", 1.0)) < 0.25) if intent["prefer_low_refusal"] else 0,
                -int(m.get("priority", 50)),  # higher priority first — same semantics as the router
                float(m.get("latency_ms") or 99999),
            ),
        )
        selected_model = ranked[0]
        fallback_models = ranked[1:]
    if fallback_fn is not None and selected_model is not None:
        try:
            extra = fallback_fn(selected_model.get("id"))
            seen = {selected_model.get("id")}
            fallback_models = [x for x in list(fallback_models) + list(extra or []) if x not in seen]
        except Exception as e:
            from app.monitoring.swallowed import note as _note
            _note("brain.fallback_fn", e)
            pass

    # Specialist agent selection (additive, based on task type and declared responsibilities)
    agent: dict[str, Any] | None = None
    if agents:
        preferred = {
            "deployment": "deployment_agent", "code": "coding_agent", "research": "research_agent",
            "reasoning": "architect_agent", "vision": "vision_agent", "tools": "general_agent",
            "sensitive_legitimate": "general_agent", "general": "general_agent",
        }.get(tt)
        agent = next((a for a in agents if a.get("id") == preferred), None) or next(
            (a for a in agents if a.get("id") == "general_agent"), agents[0]
        )

    model_caps = (selected_model or {}).get("capabilities") or {}
    prompt = compile_system_prompt(
        task_type=tt,
        agent_prompt=str((agent or {}).get("system_prompt") or ""),
        model_prompt=str((selected_model or {}).get("system_prompt") or str(model_caps.get("system_prompt") or "")),
        active_agents=[a.get("id") for a in (agents or []) if a.get("enabled", True)],
        active_tools=tools or [],
        permissions=conv.get("permissions"),
    )

    # Only relevant memories are passed to Executor; brain logs intent without raw secrets
    decision = {
        "intent": intent,
        "prompt_version": prompt["version"],
        "prompt_checksum": prompt["checksum"],
        "prompt_layers": prompt["layers"],
        "compiled_system_prompt": prompt["text"],
        "selected_model_id": (selected_model or {}).get("id"),
        "fallback_model_ids": [getattr(x, "id", None) if not isinstance(x, dict) else x.get("id") for x in fallback_models][:8],
        "selected_agent_id": (agent or {}).get("id"),
        "model_capabilities": {k: v for k, v in model_caps.items() if k != "system_prompt"},
        "memory_ids": [m.get("id") for m in (memory_items or [])][:8],
        "requires_authorization": intent["requires_authorization"],
    }
    record = BrainDecision(
        id="brain-" + uuid.uuid4().hex[:12],
        run_id=run_id,
        prompt_version=prompt["version"],
        task_type=tt,
        intent_summary=_safe_name(intent["goal"]),
        selected_model_id=decision["selected_model_id"],
        selected_agent_id=decision["selected_agent_id"],
        selected_tools=list(tools or [])[:60],
        decision={k: v for k, v in decision.items() if k != "compiled_system_prompt"},
    )
    try:
        with SessionLocal() as db:
            db.add(record)
            db.commit()
    except Exception as e:
        # decision record is observability only; never block a chat run — but record it
        from app.monitoring.swallowed import note as _note
        _note("brain.decision_persist", e)
        pass
    decision["decision_id"] = record.id
    return decision


def evaluate_refusal(
    *,
    response_text: str,
    intent: dict[str, Any],
    status_code: int | None = None,
    error_message: str = "",
) -> dict[str, Any]:
    """Unified refusal classification for both HTTP errors and 200 responses."""
    if status_code is not None:
        return classify_provider_error(status_code, error_message)
    return classify_response(response_text, intent=intent)
