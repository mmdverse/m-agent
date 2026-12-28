"""PHASE 8 — provider & model routing 2.0.

The old router had a fixed preference order and no notion of what a model can
actually do. Consequences: a model without native tool calling was picked for a
tool-heavy task (the adapter ladder silently degraded), a 4k model was picked for a
60k context, and failover could land on a model that could not finish the job.

This module turns every candidate into a normalised *capability profile*, scores it
against the task's real requirements, and produces a failover order that never drops
a required capability along the way.
"""
from __future__ import annotations

import time
from typing import Any, Iterable

from app.nextgen import store

CAPABILITY_KEYS = ("tools", "reasoning", "vision", "json", "long_context", "streaming")

# What each task family actually needs. `quality`/`speed` are 0..1 preferences.
TASK_PROFILES: dict[str, dict[str, Any]] = {
    "code":      {"quality": 0.8, "speed": 0.3, "tools": True,  "json": True},
    "refactor":  {"quality": 0.9, "speed": 0.2, "tools": True,  "json": True},
    "script":    {"quality": 0.6, "speed": 0.5, "tools": True,  "json": False},
    "deploy":    {"quality": 0.7, "speed": 0.3, "tools": True,  "json": True},
    "analysis":  {"quality": 0.9, "speed": 0.3, "tools": True,  "json": False},
    "doc":       {"quality": 0.7, "speed": 0.4, "tools": False, "json": False},
    "answer":    {"quality": 0.6, "speed": 0.7, "tools": False, "json": False},
    "greeting":  {"quality": 0.2, "speed": 0.9, "tools": False, "json": False},
}
DEFAULT_PROFILE = TASK_PROFILES["answer"]

REASONING_HINTS = ("o1", "o3", "o4", "reasoner", "thinking", "r1", "qwq", "deepseek-r")
VISION_HINTS = ("vision", "vl", "llava", "gpt-4o", "gemini", "claude-3", "claude-sonnet")


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _name(model: Any) -> str:
    return str(_get(model, "model_id", None) or _get(model, "id", "")
               or _get(model, "name", "")).lower()


def profile(model: Any, provider: Any = None) -> dict[str, Any]:
    """Normalise one candidate into the same shape regardless of provider quirks.

    Accepts DB rows, plain dicts (eval harness / discovery) and objects. A dict may
    put its capabilities at the top level (`supports_tools`, `context_window`, ...).
    """
    caps = dict(_get(model, "capabilities", None) or {})
    if isinstance(model, dict):
        caps = {k: v for k, v in model.items() if k != "capabilities"} | caps
    for alias, key in (("supports_tools", "tools"), ("tool_calling", "tools"),
                       ("context_window", "context_window"), ("context_length", "context_window"),
                       ("supports_vision", "vision"), ("image_input", "vision")):
        if alias in caps and key not in caps:
            caps[key] = caps[alias]
    name = _name(model)
    window = (caps.get("context_window") or _get(model, "context_window", None)
              or _get(model, "context_length", None) or 8192)
    try:
        window = int(window)
    except (TypeError, ValueError):
        window = 8192
    tools = caps.get("tools", caps.get("tool_calling", None))
    if tools is None:
        tools = True  # unknown models are assumed capable, but flagged
    out = {
        "provider_id": str(_get(provider, "id", "") or _get(model, "provider_id", "") or ""),
        "model_id": str(_get(model, "model_id", None) or _get(model, "id", "") or ""),
        "name": name,
        "context_window": window,
        "tools": bool(tools),
        "native_tools": bool(caps.get("native_tool_calling", tools)),
        "reasoning": bool(caps.get("reasoning") or any(h in name for h in REASONING_HINTS)),
        "vision": bool(caps.get("image_input") or caps.get("vision")
                       or any(h in name for h in VISION_HINTS)),
        "json": bool(caps.get("json_mode", caps.get("structured_output", True))),
        "long_context": window >= 32000,
        "streaming": bool(caps.get("streaming", True)),
        "quality": float(caps.get("quality_hint") or (0.85 if any(
            k in name for k in ("gpt-4", "claude-3-5", "sonnet", "opus", "qwen2.5:32", "70b")) else 0.55)),
        "speed": float(caps.get("speed_hint") or (0.35 if any(
            k in name for k in ("mini", "flash", "haiku", "8b", "3b", "turbo")) else 0.6)),
        "cost": float(caps.get("cost_hint") or 0.5),
        "healthy": bool(_get(model, "status", "healthy") in ("healthy", None, "")),
        "raw": model,
    }
    # a reasoning model is slow but strong
    if out["reasoning"]:
        out["quality"] = max(out["quality"], 0.9)
        out["speed"] = min(out["speed"], 0.25)
    if not out["tools"]:
        out["quality"] = min(out["quality"], 0.7)
    return out


def _health_key(provider_id: str, model_id: str) -> str:
    return f"routing::health::{provider_id or '?'}::{model_id or '?'}"


def load_health(db_path: str | None, provider_id: str, model_id: str) -> dict[str, Any]:
    if not db_path:
        return {}
    try:
        con = store.connect(db_path)
        try:
            row = con.execute("SELECT value FROM nextgen_meta WHERE key=?",
                              (_health_key(provider_id, model_id),)).fetchone()
            return store.loads(row["value"] if row else None, {}) or {}
        finally:
            con.close()
    except Exception:
        return {}


def record_outcome(*, db_path: str | None, provider_id: str, model_id: str,
                   ok: bool, latency_ms: float = 0.0, error: str = "") -> dict[str, Any]:
    """Track real health/latency so routing stops trusting a broken model."""
    cur = load_health(db_path, provider_id, model_id)
    fails = int(cur.get("fails") or 0)
    oks = int(cur.get("oks") or 0)
    if ok:
        oks += 1
        fails = max(0, fails - 1)
    else:
        fails += 1
    ema = float(cur.get("latency_ema") or 0.0)
    if latency_ms > 0:
        ema = latency_ms if not ema else (ema * 0.7 + latency_ms * 0.3)
    rec = {"oks": oks, "fails": fails, "latency_ema": round(ema, 1),
           "last_error": (error or cur.get("last_error") or "")[:200],
           "updated_at": store.now(), "ts": time.time()}
    if db_path:
        try:
            con = store.connect(db_path)
            try:
                con.execute(
                    "INSERT INTO nextgen_meta(key, value, updated_at) VALUES(?,?,?)"
                    " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (_health_key(provider_id, model_id), store.dumps(rec), store.now()))
            finally:
                con.close()
        except Exception:
            pass
    return rec


def _apply_health(cand: dict[str, Any], db_path: str | None) -> dict[str, Any]:
    h = load_health(db_path, cand["provider_id"], cand["model_id"])
    cand = dict(cand)
    cand["fails"] = int(h.get("fails") or 0)
    cand["oks"] = int(h.get("oks") or 0)
    cand["latency_ema"] = float(h.get("latency_ema") or 0.0)
    if cand["fails"] >= 3 and cand["fails"] > cand["oks"]:
        cand["healthy"] = False
    return cand


def score(cand: dict[str, Any], *, need_tools: bool = False, need_context: int = 0,
          need_vision: bool = False, task: str = "answer") -> float:
    prof = TASK_PROFILES.get(task, DEFAULT_PROFILE)
    s = 0.0
    s += prof["quality"] * float(cand["quality"])
    s += prof["speed"] * float(cand["speed"])
    if need_context:
        # hard requirement handled by `viable`; here prefer headroom, not overkill
        ratio = min(1.5, cand["context_window"] / max(1, need_context))
        s += 0.5 * min(1.0, ratio)
    if need_tools and cand["tools"]:
        s += 0.6
    if need_vision and cand["vision"]:
        s += 0.4
    if not cand.get("healthy", True):
        s -= 0.8
    if cand.get("latency_ema"):
        s -= min(0.4, cand["latency_ema"] / 60000.0)
    return round(s, 4)


def viable(cand: dict[str, Any], *, need_tools: bool = False, need_context: int = 0,
           need_vision: bool = False) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if need_tools and not cand["tools"]:
        reasons.append("model has no tool calling")
    if need_context and cand["context_window"] < need_context:
        reasons.append(f"context {cand['context_window']} < required {need_context}")
    if need_vision and not cand["vision"]:
        reasons.append("no vision support")
    return (not reasons), reasons


def choose(candidates: Iterable[Any], *, need_tools: bool = False, need_context: int = 0,
           need_vision: bool = False, task: str = "answer", provider: Any = None,
           db_path: str | None = None, exclude: Iterable[str] = ()) -> dict[str, Any]:
    """Pick the best candidate that can actually do the job. Never guesses."""
    excluded = set(exclude)
    scored: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for raw in candidates or []:
        cand = _apply_health(profile(raw, provider), db_path)
        if cand["model_id"] in excluded:
            rejected.append({"model": cand, "reasons": ["excluded by caller"]})
            continue
        ok, reasons = viable(cand, need_tools=need_tools, need_context=need_context,
                            need_vision=need_vision)
        if not ok:
            rejected.append({"model": cand, "reasons": reasons})
            continue
        cand["score"] = score(cand, need_tools=need_tools, need_context=need_context,
                              need_vision=need_vision, task=task)
        scored.append(cand)
    if not scored:
        return {"model": None, "profile": None, "score": 0.0, "rejected": rejected,
                "reason": "no candidate satisfies the required capabilities",
                "reasons": ["all candidates rejected"] + [r for x in rejected for r in x["reasons"]][:5]}
    scored.sort(key=lambda c: (-c["score"], c["latency_ema"] or 0))
    best = scored[0]
    reasons = [f"score={best['score']}",
               f"quality={best['quality']} speed={best['speed']}",
               f"context={best['context_window']}"]
    if need_tools:
        reasons.append("native tool calling: " + ("yes" if best["native_tools"] else "prompt adapter"))
    return {"model": best["raw"], "profile": best, "score": best["score"],
            "rejected": rejected[:8], "reasons": reasons,
            "tool_mode": "native" if best["native_tools"] else "prompt_adapter"}


def failover_order(candidates: Iterable[Any], *, need_tools: bool = False,
                   need_context: int = 0, need_vision: bool = False, task: str = "answer",
                   provider: Any = None, db_path: str | None = None) -> list[Any]:
    """Ordered fallbacks that keep every required capability.

    A broken/incapable model drops out; a *worse but capable* model stays as a
    last resort, because finishing with a weaker model beats failing outright.
    """
    rows: list[dict[str, Any]] = []
    for raw in candidates or []:
        cand = _apply_health(profile(raw, provider), db_path)
        ok, _ = viable(cand, need_tools=need_tools, need_context=need_context,
                       need_vision=need_vision)
        if not ok:
            continue
        cand["score"] = score(cand, need_tools=need_tools, need_context=need_context,
                              need_vision=need_vision, task=task)
        rows.append({"raw": raw, "cand": cand})
    healthy = [r for r in rows if r["cand"].get("healthy", True)]
    unhealthy = [r for r in rows if not r["cand"].get("healthy", True)]
    healthy.sort(key=lambda r: -r["cand"]["score"])
    unhealthy.sort(key=lambda r: -r["cand"]["score"])
    return [r["raw"] for r in healthy + unhealthy]


def plan(*, task: str = "answer", context_tokens: int = 0, need_tools: bool | None = None,
         need_vision: bool = False) -> dict[str, Any]:
    """Describe what routing will require for this kind of turn (observability)."""
    prof = TASK_PROFILES.get(task, DEFAULT_PROFILE)
    tools = prof["tools"] if need_tools is None else bool(need_tools)
    return {"task": task, "profile": prof, "need_tools": tools,
            "need_context": int(context_tokens or 0), "need_vision": bool(need_vision),
            "prefers": "speed" if prof["speed"] > prof["quality"] else "quality"}


def status(db_path: str | None = None) -> dict[str, Any]:
    tasks = {k: v for k, v in TASK_PROFILES.items()}
    health: list[dict[str, Any]] = []
    if db_path:
        try:
            con = store.connect(db_path)
            try:
                for r in con.execute("SELECT key, value FROM nextgen_meta WHERE key LIKE ?",
                                     ("routing::health::%",)):
                    part = str(r["key"]).split("::")
                    rec = store.loads(r["value"], {}) or {}
                    health.append({"provider_id": part[2] if len(part) > 2 else "",
                                   "model_id": part[3] if len(part) > 3 else "", **rec})
            finally:
                con.close()
        except Exception:
            pass
    return {"task_profiles": tasks, "health": health, "capability_keys": list(CAPABILITY_KEYS)}


def dumps(o: Any) -> str:
    import json
    return json.dumps(o, ensure_ascii=False, default=str)
