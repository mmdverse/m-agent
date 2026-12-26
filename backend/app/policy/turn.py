"""Wire the built policy engine into the real chat turn path."""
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

logger = logging.getLogger("magent.policy")


def load_workspace_policy() -> dict[str, Any]:
    p = Path(config.POLICY_CONFIG)
    if not p.is_file():
        return {"enabled": config.POLICY_ENABLED, "mode": config.POLICY_MODE,
                "workspace_raw": config.POLICY_WORKSPACE_RAW, "layers": []}
    try:
        data = json.loads(p.read_text(encoding="utf8"))
    except (OSError, ValueError):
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
        pass


async def evaluate_turn(
    *,
    run_id: str,
    message: str,
    mode: str | None = None,
    raw: bool = False,
    adapter: dict[str, Any] | None = None,
    workspace: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """resolve → compile → gate → adapter → post-process via the existing engine CLI hook."""
    ws = workspace if workspace is not None else load_workspace_policy()
    if not ws.get("enabled", True):
        rec = {"event": "policy_turn", "run_id": run_id, "bypassed": True, "hooks_called": [],
               "policyHash": None, "promptHash": None, "mode": "bypass", "attempts": [],
               "final_class": "none", "timings": {}}
        _log(rec)
        await events.emit("policy_turn", "policy bypassed", run_id=run_id,
                          status="bypassed", component="policy", data=rec)
        return rec

    chosen_mode = "raw" if raw or ws.get("workspace_raw") else (mode or ws.get("mode") or "executor")
    payload: dict[str, Any] = {
        "op": "turn", "layers": ws.get("layers") or [], "userPrompt": message,
        "mode": chosen_mode, "adapter": adapter,
    }
    if ws.get("limits"):
        payload["limits"] = ws["limits"]
    started = time.perf_counter()
    try:
        result = bridge.call_engine(payload)
        rec = {
            "event": "policy_turn", "run_id": run_id, "bypassed": False,
            "hooks_called": ["resolve", "compile", "gate", "adapter", "post_process"],
            "policyHash": result.get("policyHash"), "promptHash": result.get("promptHash"),
            "mode": result.get("mode"), "attempts": result.get("attempts") or [],
            "final_class": result.get("final_class"), "timings": result.get("timings") or {},
            "total_ms": round((time.perf_counter() - started) * 1000, 2),
            "text": result.get("text", ""), "accepted": result.get("accepted", False),
            "warnings": result.get("warnings") or [],
        }
        _log(rec)
        await events.emit("policy_turn", f"policy {rec['mode']} applied", run_id=run_id,
                          status="applied", component="policy",
                          data={k: v for k, v in rec.items() if k != "text"})
        return rec
    except Exception as exc:
        delta = {"bytesIn": len(message.encode("utf8"))}
        try:
            raw_result = bridge.raw_escape(message)
            delta = {"bytesIn": raw_result["delta"]["bytesIn"],
                     "sha256In": raw_result["receipt"]["sha256In"]}
        except Exception:
            pass
        rec = {
            "event": "policy_turn", "run_id": run_id, "bypassed": False,
            "hooks_called": ["resolve", "compile", "raw_fallback"],
            "policyHash": None, "promptHash": None, "mode": "raw",
            "attempts": [], "final_class": "none", "timings": {},
            "fallback_raw": True, "error": str(exc)[:500],
            "text": message, "accepted": True,
            "delta": delta,
            "total_ms": round((time.perf_counter() - started) * 1000, 2),
        }
        _log(rec)
        await events.emit("policy_turn", "policy failed; raw fallback", run_id=run_id,
                          status="raw_fallback", component="policy",
                          data={k: v for k, v in rec.items() if k != "text"})
        return rec
