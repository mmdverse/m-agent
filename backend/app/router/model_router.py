"""Intelligent Model Router: capability/task/refusal/cost/speed aware with real fallback.

Extends the original router additively; all legacy callers and Selection fields remain valid.
"""
from __future__ import annotations
import re, time
from dataclasses import dataclass, field
from sqlalchemy.orm import Session

from app.brain.intent import analyze_intent, infer_task_type as brain_infer_task_type
from app.database.models import ModelConfig, Provider
import logging

logger = logging.getLogger("magent.router")


@dataclass
class Selection:
    model: ModelConfig | None
    provider: Provider | None
    reason: str
    candidates: list[ModelConfig]
    task_type: str = "general"
    intent: dict = field(default_factory=dict)


TASK_KEYWORDS = {
    "code": r"(?i)(code|python|javascript|typescript|bug|script|function|refactor|test|build|compile|git)",
    "research": r"(?i)\b(search|research|find|source|news|latest|compare|web|بجوی|جستجو|تحقیق)\b",
    "vision": r"(?i)\b(image|picture|screenshot|photo|تصویر|عکس)\b",
    "long_context": r"(?i)\b(document|pdf|docx|full file|large|سند|متن بلند)\b",
    "tools": r"(?i)(run|execute|terminal|file|create|write|mcp|skill|اجرا|فایل)",
    "reasoning": r"(?i)\b(plan|analyze|design|architect|strategy|reason|برنامه|تحلیل)\b",
}


def infer_task_type(prompt: str) -> str:
    """Backward-compatible wrapper over the shared Brain intent classifier."""
    return brain_infer_task_type(prompt)


def _num(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _capability_score(model: ModelConfig, intent: dict) -> tuple[float, list[str]]:
    caps = model.capabilities or {}
    reqs = intent.get("requirements") or {}
    tt = intent.get("task_type", "general")
    score = float(model.priority or 50) / 100.0
    reasons = [f"priority={model.priority}"]

    if caps.get("tool_calling", True) and reqs.get("tool_calling"):
        score += 0.25
        reasons.append("tool_calling")
    if caps.get("image_input") and reqs.get("image_input"):
        score += 0.6
        reasons.append("vision_verified" if caps.get("verified") else "vision_hint")
    if caps.get("audio_input") and reqs.get("audio_input"):
        score += 0.6
        reasons.append("audio_input")

    if caps.get("reasoning") and reqs.get("reasoning"):
        score += 0.35
        reasons.append("reasoning")
    if caps.get("coding") and tt == "code":
        score += 0.35
        reasons.append("coding")
    if caps.get("open_weight") or caps.get("fine_tuned") or caps.get("abliterated"):
        score += 0.15
        reasons.append("steerable_open_model")

    rr = caps.get("refusal_rate")
    if rr is not None:
        rate = _num(rr, 1.0)
        if intent.get("prefer_low_refusal"):
            score += (1.0 - min(rate, 1.0)) * 0.6
            reasons.append(f"refusal_rate={rate:.2f}")
        elif rate < 0.25:
            score += 0.05
    if caps.get("provider_policy_filter") is True and intent.get("prefer_low_refusal"):
        score -= 0.35
        reasons.append("provider_filter")

    ctx = int(caps.get("context_length") or 0)
    if reqs.get("long_context") and ctx >= 32000:
        score += 0.4
        reasons.append(f"context={ctx}")
    elif ctx and len(intent.get("raw", "")) > ctx * 3:
        score -= 0.3
        reasons.append("context_overflow_risk")

    cost = str(caps.get("cost_tier") or "").lower()
    if reqs.get("low_cost") and cost in ("low", "free"):
        score += 0.35
        reasons.append("low_cost")
    if cost == "low" and tt == "general":
        score += 0.1
        reasons.append("low_cost")

    speed = str(caps.get("speed_tier") or "").lower()
    if reqs.get("fast") and speed == "fast":
        score += 0.4
        reasons.append("fast_tier")
    if model.latency_ms and model.latency_ms < 1500:
        score += 0.05
        reasons.append("low_latency")

    # Clause 16: live per-(model x artifact_type) performance drives routing.
    _at = (intent.get("artifact_type") or
           __import__("app.runtime.decision_defaults", fromlist=["infer_artifact_type"]).infer_artifact_type(intent.get("raw", "")))
    _pen = __import__("app.runtime.metrics", fromlist=["metrics"]).metrics.router_penalty(model.model_id, _at)
    if _pen:
        score -= _pen
        reasons.append(f"runtime_penalty={_pen:.3f}")

    if model.status == "healthy":
        score += 0.2
        reasons.append("verified_healthy")
    elif model.status == "error":
        score -= 0.5
        reasons.append("previous_error")
    if model.is_default:
        score += 0.05
        reasons.append("default")
    return score, reasons


def select_model(
    db: Session, *, explicit_model: str | None = None, task: str = "",
    require_tools: bool = False, require_vision: bool = False, require_image_input: bool = False,
    require_audio_input: bool = False, min_context: int = 0, exclude: set[str] | None = None,
    prefer_low_refusal: bool | None = None, prefer_open_weight: bool = False,
    max_cost_tier: str | None = None, intent: dict | None = None,
) -> Selection:
    exclude = exclude or set()
    q = (db.query(ModelConfig)
         .join(Provider, ModelConfig.provider_id == Provider.id)
         .filter(ModelConfig.enabled.is_(True), Provider.enabled.is_(True)))
    models = [m for m in q.all() if m.id not in exclude and f"{m.provider_id}::{m.model_id}" not in exclude]
    if not models:
        return Selection(None, None, "No enabled models configured", [])

    if explicit_model and explicit_model not in ("auto", "Auto", ""):
        chosen = next((m for m in models if m.id == explicit_model or m.model_id == explicit_model
                       or f"{m.provider_id}::{m.model_id}" == explicit_model), None)
        if chosen:
            return Selection(chosen, db.get(Provider, chosen.provider_id),
                             f"User-selected model '{chosen.display_name or chosen.model_id}'", models)
        return Selection(None, None, f"Requested model '{explicit_model}' is unavailable", models)

    intent = intent or analyze_intent(task)
    if prefer_low_refusal:
        intent = {**intent, "prefer_low_refusal": True}
    tt = intent.get("task_type", infer_task_type(task))
    # Route around providers that just exhausted their quota/credit (the ledger is
    # self-healing: one real success clears the entry). They remain a LAST resort —
    # if every provider is limited we still answer rather than fail.
    from app.providers import limits as _plimits
    _closed = _plimits.limited_ids()
    _skipped_closed = [m.model_id for m in models if m.provider_id in _closed]
    if _closed and len(_skipped_closed) < len(models):
        models = [m for m in models if m.provider_id not in _closed]
    scored = []
    for m in models:
        caps = m.capabilities or {}
        if require_tools and caps.get("tool_calling") is False:
            continue
        if (require_vision or require_image_input) and not caps.get("image_input"):
            continue
        if require_audio_input and not caps.get("audio_input"):
            continue
        if min_context and int(caps.get("context_length") or 0) and int(caps["context_length"]) < min_context:
            continue
        if prefer_open_weight and not (caps.get("open_weight") or caps.get("fine_tuned") or caps.get("abliterated")):
            continue
        if max_cost_tier and caps.get("cost_tier") == max_cost_tier:
            continue
        s, reasons = _capability_score(m, intent)
        scored.append((s, m, reasons))
    if not scored:
        return Selection(None, None, "No model satisfies required capabilities", models)
    scored.sort(key=lambda x: x[0], reverse=True)
    s, best, reasons = scored[0]
    reason_txt = ", ".join(reasons[:6])
    if _closed:
        reason_txt += f"; routed around {len(_closed)} quota-limited provider(s)"
    return Selection(best, db.get(Provider, best.provider_id),
                     f"Auto-routed ({tt}): " + reason_txt,
                     [x[1] for x in scored], task_type=tt, intent=intent)


def fallback_order(db: Session, selection: Selection, *, require_tools: bool = False,
                   avoid_provider_policy: bool = False) -> list[ModelConfig]:
    default = next((m for m in selection.candidates if m.is_default), None)
    order: list[ModelConfig] = [selection.model] if selection.model else []
    for m in selection.candidates:
        if m not in order and (not require_tools or (m.capabilities or {}).get("tool_calling") is not False):
            order.append(m)
    if default and default not in order:
        order.append(default)
    pid = selection.provider.id if selection.provider else (selection.model.provider_id if selection.model else None)
    healthy = [m for m in order if (m.status == "healthy" or m.provider_id == pid)]
    rest = [m for m in order if m not in healthy]
    result = healthy + rest
    if avoid_provider_policy and len(result) > 1:
        # Provider policy filters are server-side: prefer a different provider first
        head = [m for m in result if m.provider_id != pid]
        tail = [m for m in result if m.provider_id == pid]
        result = head + tail
    # PHASE 8: keep required capabilities through failover and prefer the model that
    # actually scores best for this task, instead of a fixed order.
    try:
        from app.nextgen import routing
        from app.nextgen.views import NEXTGEN_ENABLED
        if NEXTGEN_ENABLED() and len(result) > 1:
            from app.core import config as _cfg
            need_ctx = int(getattr(selection, "required_context", 0) or 0)
            ordered = routing.failover_order(
                result, need_tools=require_tools, need_context=need_ctx,
                task=str(getattr(selection, "task_type", "") or "answer"),
                provider=selection.provider, db_path=str(_cfg.DB_PATH))
            if ordered:
                result = ordered
    except Exception:
        logger.exception("nextgen_routing_failover_failed")
    # The ANNOUNCED selection is always tried first: task.selected_model is what the
    # user was told, so the executor must not silently start on another model.
    # Performance re-ranking only orders the REST of the failover list.
    if selection.model is not None:
        result = [selection.model] + [m for m in result if m.id != selection.model.id]
    # Providers that just exhausted their quota/credit sink to the very end —
    # they stay a last resort, never the first retry (ledger self-heals on success).
    from app.providers import limits as _flimits
    _closed = set(_flimits.limited_ids())
    if _closed and len(result) > 1:
        live = [m for m in result if m.provider_id not in _closed]
        closed = [m for m in result if m.provider_id in _closed]
        result = live + closed
    return result
