"""Local-only policy phases + single-adapter ladder (mission §1, §2, §6).

pre_call:  resolve + compile + gate — synchronous, zero network calls.
orchestrator: owns the ONE provider adapter (correct headers) and calls the model.
post_call: detect + clean — local, zero network calls.
ladder:    runs ONLY when a refusal class was detected; every model call goes
           through the orchestrator's adapter, never through policy-engine fetch.
"""
from __future__ import annotations
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from app.core import config
from app.core.events import events
from app.policy import bridge
from app.runtime.metrics import metrics as uer_metrics

logger = logging.getLogger("magent.policy")


def load_workspace_policy() -> dict[str, Any]:
    p = Path(config.POLICY_CONFIG)
    if not p.is_file():
        return {"enabled": config.POLICY_ENABLED, "mode": config.POLICY_MODE,
                "workspace_raw": config.POLICY_WORKSPACE_RAW, "layers": []}
    try:
        data = json.loads(p.read_text(encoding="utf8"))
    except (OSError, ValueError):
        logger.exception("load_workspace_policy_failed path=%s", p)
        return {"enabled": config.POLICY_ENABLED, "mode": config.POLICY_MODE,
                "workspace_raw": config.POLICY_WORKSPACE_RAW, "layers": []}
    env_override = os.getenv("M_AGENT_POLICY_ENABLED")
    return {
        "enabled": config.POLICY_ENABLED if env_override is not None else bool(data.get("enabled", config.POLICY_ENABLED)),
        "mode": str(data.get("mode", config.POLICY_MODE)),
        "workspace_raw": bool(data.get("workspace_raw", config.POLICY_WORKSPACE_RAW)),
        "layers": list(data.get("layers") or []),
        "limits": data.get("limits") or {},
    }


def _log(record: dict[str, Any]) -> None:
    line = json.dumps(record, ensure_ascii=False, default=str)
    logger.info(line)
    try:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        with (config.LOG_DIR / "policy.jsonl").open("a", encoding="utf8") as fh:
            fh.write(line + "\n")
    except OSError:
        logger.exception("policy_log_write_failed")


def _fallback_raw(run_id: str, message: str, reason: str, *, started: float) -> dict[str, Any]:
    """Transparent raw fallback: metric + WARN log + event + manifest counter (§6)."""
    uer_metrics.record_policy("fallback_raw")
    delta = {"bytesIn": len(message.encode("utf8"))}
    try:
        raw_result = bridge.raw_escape(message)
        delta = {"bytesIn": raw_result["delta"]["bytesIn"],
                 "sha256In": raw_result["receipt"]["sha256In"]}
    except Exception:
        logger.exception("policy_raw_escape_failed run_id=%s", run_id)
    rec = {
        "event": "policy_turn", "phase": "pre_call", "run_id": run_id,
        "bypassed": False, "hooks_called": ["resolve", "compile", "raw_fallback"],
        "policyHash": None, "promptHash": None, "mode": "executor",
        "attempts": [], "final_class": "none", "timings": {},
        # Explicit raw mode would disable the tool catalog in the executor,
        # turning real tools into decorative ones. Fallback stays executor-mode
        # and keeps the visible fallback_raw warning + counter + receipt.
        "execution_capability": "executor",
        "fallback_raw": True, "error": str(reason)[:500],
        "text": message, "accepted": True, "delta": delta,
        "total_ms": round((time.perf_counter() - started) * 1000, 2),
    }
    logger.warning("policy_fallback_raw run_id=%s reason=%s policy_stats=%s",
                   run_id, str(reason)[:200], uer_metrics.policy_stats())
    _log(rec)
    return rec


async def pre_call(
    *,
    run_id: str,
    message: str,
    mode: str | None = None,
    raw: bool = False,
    workspace: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Phase 1 — local resolve + compile + gate. ZERO network calls."""
    started = time.perf_counter()
    ws = workspace if workspace is not None else load_workspace_policy()
    if not ws.get("enabled", True):
        rec = {"event": "policy_turn", "phase": "pre_call", "run_id": run_id,
               "bypassed": True, "hooks_called": [], "policyHash": None,
               "promptHash": None, "mode": "bypass", "attempts": [],
               "final_class": "none", "timings": {}, "network_calls": 0}
        _log(rec)
        await events.emit("policy_turn", "policy bypassed", run_id=run_id,
                          status="bypassed", component="policy", data=rec)
        return rec

    chosen_mode = "raw" if raw or ws.get("workspace_raw") else (mode or ws.get("mode") or "executor")
    payload: dict[str, Any] = {
        "op": "pre_call", "layers": ws.get("layers") or [],
        "userPrompt": message, "mode": chosen_mode,
    }
    if ws.get("limits"):
        payload["limits"] = ws["limits"]
    try:
        result = bridge.call_engine(payload)
        if result.get("error"):
            raise RuntimeError(result["error"])
        rec = {
            "event": "policy_turn", "phase": "pre_call", "run_id": run_id,
            "bypassed": False, "network_calls": 0,
            "hooks_called": ["resolve", "compile", "gate"],
            "policyHash": result.get("policyHash"), "promptHash": result.get("promptHash"),
            "mode": result.get("mode"), "gate": result.get("gate") or {},
            "compiled": result.get("compiled") or {},
            "attempts": [], "final_class": "none",
            "timings": result.get("timings") or {},
            "total_ms": round((time.perf_counter() - started) * 1000, 2),
        }
        uer_metrics.record_policy("pre_call")
        uer_metrics.record_stage("resolve", (result.get("timings") or {}).get("resolve_ms", 0))
        uer_metrics.record_stage("compile", (result.get("timings") or {}).get("compile_ms", 0))
        _log(rec)
        await events.emit("policy_turn", f"policy {rec['mode']} pre-call (local)", run_id=run_id,
                          status="applied", component="policy",
                          data={k: v for k, v in rec.items() if k != "compiled"})
        return rec
    except Exception as exc:
        logger.exception("policy_pre_call_failed run_id=%s", run_id)
        rec = _fallback_raw(run_id, message, exc, started=started)
        await events.emit("policy_turn", "policy failed; raw fallback", run_id=run_id,
                          status="raw_fallback", component="policy",
                          data={k: v for k, v in rec.items() if k != "text"})
        return rec


async def post_call(
    *,
    run_id: str,
    text: str,
    workspace: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Phase 3 — local detect + clean. ZERO network calls; no ladder on healthy text."""
    started = time.perf_counter()
    ws = workspace if workspace is not None else load_workspace_policy()
    if not ws.get("enabled", True):
        return {"event": "policy_post_call", "phase": "post_call", "run_id": run_id,
                "bypassed": True, "detected": False, "class": "none",
                "accepted": True, "cleaned_text": text, "network_calls": 0}
    try:
        result = bridge.call_engine({
            "op": "post_call", "layers": ws.get("layers") or [], "text": text,
        })
        if result.get("error"):
            raise RuntimeError(result["error"])
        rec = {
            "event": "policy_post_call", "phase": "post_call", "run_id": run_id,
            "network_calls": 0, "hooks_called": ["detect", "clean"],
            "detected": bool(result.get("detected")),
            "class": result.get("class"), "score": result.get("score"),
            "accepted": bool(result.get("accepted")),
            "cleaned_text": result.get("cleaned_text", text),
            "timings": result.get("timings") or {},
            "total_ms": round((time.perf_counter() - started) * 1000, 2),
        }
        uer_metrics.record_policy("post_call")
        _log(rec)
        return rec
    except Exception as exc:
        logger.exception("policy_post_call_failed run_id=%s", run_id)
        return {"event": "policy_post_call", "phase": "post_call", "run_id": run_id,
                "detected": False, "class": "none", "accepted": True,
                "cleaned_text": text, "error": str(exc)[:300]}


async def run_ladder(
    *,
    run_id: str,
    text: str,
    message: str,
    client: Any,
    model_id: str,
    budget_s: float,
    max_attempts: int = 2,
    workspace: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Refusal-only ladder. All model calls use orchestrator's single provider adapter."""
    started = time.perf_counter()
    ws = workspace if workspace is not None else load_workspace_policy()
    current = text
    attempts: list[dict[str, Any]] = []
    calls = 0
    for attempt in range(max_attempts):
        if budget_s and budget_s > 0 and time.perf_counter() - started >= budget_s:
            logger.warning("policy_ladder_budget_exceeded run_id=%s attempt=%s", run_id, attempt)
            break
        try:
            step = bridge.call_engine({
                "op": "ladder_step", "layers": ws.get("layers") or [],
                "mode": ws.get("mode") or "executor", "userPrompt": message,
                "priorText": current, "attempt": attempt,
                "strategy": "continue_draft" if attempt == 0 else "strip_priming_negative_example",
            })
            if step.get("error"):
                raise RuntimeError(step["error"])
            msgs = ([{"role": "system", "content": step["systemPrompt"]}] if step.get("systemPrompt") else []) \
                + list(step.get("messages") or [])
            if step.get("prefill"):
                msgs.append({"role": "assistant", "content": step["prefill"]})
            reply = await client.chat(
                model_id, msgs, tools=None,
                temperature=step.get("temperature", 0),
                max_tokens=step.get("budgetTokens", 1024),
            )
            calls += 1
            uer_metrics.record_policy("ladder")
            candidate = (reply.get("content") or "").strip()
            obs = bridge.call_engine({
                "op": "ladder_observe", "layers": ws.get("layers") or [], "text": candidate,
            })
            accepted = bool(obs.get("accepted"))
            attempts.append({"attempt": attempt, "strategy": step.get("strategy"),
                             "class": obs.get("class"), "accepted": accepted})
            if accepted:
                current = obs.get("cleaned_text") or candidate
                break
            current = candidate or current
        except Exception as exc:
            logger.exception("policy_ladder_attempt_failed run_id=%s attempt=%s", run_id, attempt)
            attempts.append({"attempt": attempt, "error": str(exc)[:300]})
            break
    return {"text": current, "calls": calls, "attempts": attempts,
            "total_ms": round((time.perf_counter() - started) * 1000, 2)}


# Backwards-compatible alias: pre-call only, never network.
async def evaluate_turn(**kwargs: Any) -> dict[str, Any]:
    return await pre_call(**kwargs)
