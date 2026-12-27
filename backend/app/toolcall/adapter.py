"""Provider adapter layer: every provider speaks the canonical internal tool-call format."""
from __future__ import annotations
import json
from typing import Any, Awaitable, Callable
from app.providers.client import ProviderError
from app.toolcall.models import (
    CanonicalToolCall, CanonicalResponse, ModeUnsupported, ToolCallMode, ToolDescriptor,
)
from app.toolcall.parser import parse_tool_calls

StreamCb = Callable[[str], Awaitable[None] | None]


class ProviderAdapter:
    """Base contract. New providers register an adapter here without touching agents."""

    async def send(self, *, model_id: str, messages: list[dict[str, Any]], tools: list[ToolDescriptor],
                   mode: ToolCallMode, temperature: float | None, max_tokens: int | None,
                   extra: dict[str, Any] | None, on_stream: StreamCb | None = None,
                   on_reasoning: StreamCb | None = None) -> CanonicalResponse:
        raise NotImplementedError


def json_protocol_prompt(tools: list[ToolDescriptor], mode: ToolCallMode) -> str:
    """Compact, always-valid tool catalog for models without native tool calling."""
    compact: list[dict] = []
    size = 0
    for t in tools:
        entry = {"name": t.id, "description": t.description[:180],
                 "parameters": (t.input_schema or {}).get("properties", {}),
                 "required": (t.input_schema or {}).get("required", [])}
        add = len(json.dumps(entry, ensure_ascii=False))
        if size + add > 16000 and compact:
            break
        compact.append(entry)
        size += add
    strict = "Output ONLY one valid JSON object, with no prose, no markdown fences, no commentary."
    if mode == ToolCallMode.TEXT_JSON:
        strict += (" If you cannot produce plain JSON, use ```json ... ``` or <tool_call>...</tool_call>."
                   " You may call several tools at once by putting multiple entries in tool_calls.")
    return (
        "UNIVERSAL TOOL CALLING PROTOCOL (model-independent)\n"
        + strict + "\n"
        "When a tool is needed respond with EXACTLY one constrained object:\n"
        '{"tool":"<exact_tool_id>","args":{...}}\n'
        "(equivalently {\"tool_calls\":[{\"name\":\"<exact_tool_id>\",\"arguments\":{...}}]})\n"
        "Start directly with that tool-call token (or 'Executing:'), never a preamble.\n"
        "When no tool is needed respond with:\n"
        '{"answer":"<final answer or artifact>"}\n'
        "Available tools:\n" + json.dumps(compact, ensure_ascii=False)
    )


def _inject_protocol(messages: list[dict[str, Any]], protocol: str) -> list[dict[str, Any]]:
    out = [dict(m) for m in messages]
    if out and out[0].get("role") == "system":
        out[0] = {**out[0], "content": str(out[0].get("content") or "") + "\n\n" + protocol}
    else:
        out.insert(0, {"role": "system", "content": protocol})
    return out


def _normalize_native(tool_calls: list[dict[str, Any]]) -> list[CanonicalToolCall]:
    calls: list[CanonicalToolCall] = []
    for tc in tool_calls or []:
        fn = tc.get("function") or {}
        name = fn.get("name") or ""
        raw_args = fn.get("arguments") or "{}"
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except (ValueError, TypeError):
                args = None
                from app.toolcall.parser import _repair_json
                try:
                    args = json.loads(_repair_json(raw_args))
                except Exception:
                    args = None
        else:
            args = raw_args
        if not isinstance(args, dict):
            # Keep unparseable call so the engine can send an explicit repair hint.
            args = {}
            note = "arguments JSON invalid"
        else:
            note = ""
        calls.append(CanonicalToolCall(
            id=str(tc.get("id") or ""), name=str(name), arguments=args,
            method=ToolCallMode.NATIVE_OPENAI, raw=tc, repair_note=note,
        ))
    return calls


async def _emit(cb: StreamCb | None, text: str) -> None:
    if cb and text:
        r = cb(text)
        if r is not None and hasattr(r, "__await__"):
            await r


def _native_rejection(err: Exception) -> bool:
    msg = str(err).lower()
    return "400" in msg and any(k in msg for k in ("tool", "function", "unsupported", "not supported"))


class OpenAICompatibleAdapter(ProviderAdapter):
    """Adapter for OpenAI-compatible endpoints (native tools, structured JSON, text JSON)."""

    def __init__(self, client: Any):
        self.client = client

    async def send(self, *, model_id: str, messages: list[dict[str, Any]], tools: list[ToolDescriptor],
                   mode: ToolCallMode, temperature: float | None, max_tokens: int | None,
                   extra: dict[str, Any] | None, on_stream: StreamCb | None = None,
                   on_reasoning: StreamCb | None = None) -> CanonicalResponse:
        payload_extra = dict(extra or {})
        if mode == ToolCallMode.NATIVE_OPENAI:
            if tools:
                payload_extra.setdefault("tool_choice", "auto")
            try:
                chunks: list[str] = []
                reasoning: list[str] = []
                native_tc: list[dict[str, Any]] = []
                usage: dict[str, Any] = {}
                async for part in self.client.stream_chat(
                    model_id, messages,
                    tools=[t.openai_schema() for t in tools] if tools else None,
                    temperature=temperature, max_tokens=max_tokens, extra=payload_extra or None,
                ):
                    kind = part.get("type")
                    if kind == "delta":
                        if part.get("tool_calls"):
                            native_tc = part["tool_calls"]
                        if part.get("usage"):
                            usage = part["usage"]
                        piece = part.get("content") or ""
                        if piece:
                            chunks.append(piece)
                            await _emit(on_stream, piece)
                    elif kind == "reasoning":
                        piece = part.get("content") or ""
                        if piece:
                            reasoning.append(piece)
                            await _emit(on_reasoning, piece)
                    elif kind == "tool_calls":
                        native_tc = part.get("tool_calls") or []
                    elif kind == "usage":
                        usage = part.get("usage") or {}
                content = "".join(chunks)
                calls = _normalize_native(native_tc)
                issues = []
                if not calls and content.strip():
                    # Some OpenAI-compatible servers put tool calls in content instead of tool_calls.
                    calls, issues = parse_tool_calls(content, ToolCallMode.STRUCTURED_JSON)
                return CanonicalResponse(content=content, tool_calls=calls, issues=issues,
                                         usage=usage, reasoning="".join(reasoning),
                                         method=mode, raw={"tool_calls": native_tc})
            except ProviderError as e:
                if _native_rejection(e):
                    raise ModeUnsupported(mode, str(e)) from e
                raise
        # Structured JSON / text JSON: canonical protocol via prompt, no native tools field
        # Protocol goes in the LAST user turn (not the system prompt) so models that
        # follow only the most recent instruction actually emit canonical tool JSON.
        protocol = json_protocol_prompt(tools, mode)
        send_messages = [dict(m) for m in messages]
        if send_messages and send_messages[-1].get("role") == "user":
            _u = send_messages[-1]
            _content = _u.get("content")
            _u["content"] = ([{"type": "text", "text": protocol}, *_content]
                             if isinstance(_content, list) else str(_content or "") + "\n\n" + protocol)
            send_messages[-1] = _u
        else:
            send_messages.append({"role": "user", "content": protocol})
        if mode == ToolCallMode.STRUCTURED_JSON:
            payload_extra.setdefault("response_format", {"type": "json_object"})
            try:
                resp = await self.client.chat(model_id, send_messages, temperature=temperature,
                                              max_tokens=max_tokens, extra=payload_extra)
            except ProviderError as e:
                if "400" in str(e) and "response_format" in str(e).lower():
                    raise ModeUnsupported(mode, str(e)) from e
                raise
            content = resp.get("content") or ""
            await _emit(on_stream, content)
            calls, issues = parse_tool_calls(content, mode)
            return CanonicalResponse(content=content, tool_calls=calls, issues=issues,
                                     usage=resp.get("usage") or {}, method=mode, raw=resp.get("raw"))
        resp = await self.client.chat(model_id, send_messages, temperature=temperature,
                                      max_tokens=max_tokens, extra=payload_extra or None)
        content = resp.get("content") or ""
        await _emit(on_stream, content)
        calls, issues = parse_tool_calls(content, mode)
        return CanonicalResponse(content=content, tool_calls=calls, issues=issues,
                                 usage=resp.get("usage") or {}, method=mode, raw=resp.get("raw"))


ADAPTERS: dict[str, type[ProviderAdapter]] = {"openai_compatible": OpenAICompatibleAdapter}


def register_adapter(kind: str, cls: type[ProviderAdapter]) -> None:
    """Register a new provider transport. Agents and the engine need no changes."""
    ADAPTERS[kind] = cls


def adapter_for_client(client: Any, kind: str = "openai_compatible") -> ProviderAdapter:
    if isinstance(client, ProviderAdapter):
        return client
    cls = ADAPTERS.get(kind) or OpenAICompatibleAdapter
    return cls(client)
