"""Automatic per-model tool-calling capability detection and mode selection."""
from __future__ import annotations
import asyncio
import logging
import time
from typing import Any
from app.toolcall.adapter import json_protocol_prompt
from app.toolcall.models import ToolCallMode, ToolDescriptor
from app.toolcall.parser import parse_tool_calls

logger = logging.getLogger("magent.toolcall.mode")

PROBE_TOOL = ToolDescriptor(
    id="utce_probe", name="Capability Probe",
    description="No-op probe tool used only for capability detection.",
    input_schema={"type": "object", "properties": {"value": {"type": "integer"}}, "required": ["value"]},
    permission="read", timeout=5, category="system",
)
PROBE_USER = "Call the utce_probe tool once with {\"value\": 7}. Output only the tool call."
PROBE_TIMEOUT_S = 0.0  # 0 = unlimited (no artificial cap on provider response)  # mission §5: hard 8s per probe, max 2 modes


async def detect_tool_call_mode(client: Any, model_id: str, *, timeout_s: float = PROBE_TIMEOUT_S) -> ToolCallMode:
    """Real probe, at most 2 modes (native → structured), no timeout by default.

    If neither succeeds we fall back to TEXT_JSON with NO third network call.
    """
    # 1. Native tool calling
    try:
        _call = client.chat(
            model_id,
            [{"role": "system", "content": "Use the provided tool when the user asks you to call it."},
             {"role": "user", "content": PROBE_USER}],
            tools=[PROBE_TOOL.openai_schema()], temperature=0, max_tokens=96,
        )
        reply = await (asyncio.wait_for(_call, timeout=timeout_s) if timeout_s and timeout_s > 0 else _call)
        if reply.get("tool_calls"):
            return ToolCallMode.NATIVE_OPENAI
    except asyncio.TimeoutError:
        logger.warning("tool_call_probe_timeout mode=native model=%s timeout=%ss", model_id, timeout_s)
    except Exception:
        logger.exception("tool_call_probe_error mode=native model=%s", model_id)

    # 2. Structured JSON (response_format=json_object). No third probe on failure.
    protocol = json_protocol_prompt([PROBE_TOOL], ToolCallMode.STRUCTURED_JSON)
    msgs = [{"role": "system", "content": protocol}, {"role": "user", "content": PROBE_USER}]
    try:
        _call = client.chat(
            model_id, msgs, temperature=0, max_tokens=128,
            extra={"response_format": {"type": "json_object"}},
        )
        reply = await (asyncio.wait_for(_call, timeout=timeout_s) if timeout_s and timeout_s > 0 else _call)
        calls, _ = parse_tool_calls(reply.get("content") or "", ToolCallMode.STRUCTURED_JSON)
        if any(c.name == "utce_probe" for c in calls):
            return ToolCallMode.STRUCTURED_JSON
    except asyncio.TimeoutError:
        logger.warning("tool_call_probe_timeout mode=structured_json model=%s timeout=%ss", model_id, timeout_s)
    except Exception:
        logger.exception("tool_call_probe_error mode=structured_json model=%s", model_id)
    return ToolCallMode.TEXT_JSON


def cached_mode(capabilities: dict[str, Any] | None) -> ToolCallMode | None:
    caps = capabilities or {}
    raw = caps.get("tool_call_mode")
    if caps.get("tool_call_probed_at") and raw in {m.value for m in ToolCallMode}:
        return ToolCallMode(raw)
    if caps.get("probe_failed_at"):
        return ToolCallMode.TEXT_JSON
    return None


async def resolve_tool_call_mode(
    client: Any, model_id: str, *, capabilities: dict[str, Any] | None = None,
    db: Any = None, model_row: Any = None, override: ToolCallMode | None = None,
    timeout_s: float = PROBE_TIMEOUT_S,
) -> ToolCallMode:
    if override is not None:
        return override
    cached = cached_mode(capabilities)
    if cached is not None:
        return cached
    mode = await detect_tool_call_mode(client, model_id, timeout_s=timeout_s)
    if db is not None and model_row is not None:
        caps = dict(model_row.capabilities or {})
        caps.update({
            "tool_call_mode": mode.value,
            "tool_calling": True,
            "structured_output": mode == ToolCallMode.STRUCTURED_JSON,
            "tool_call_probed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        model_row.capabilities = caps
        try:
            db.commit()
        except Exception:
            logger.exception("tool_call_probe_cache_commit_failed model=%s", model_id)
            db.rollback()
    return mode
