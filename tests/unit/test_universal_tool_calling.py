"""Tests for the Universal Tool Calling Engine: parser, validator, detection, adapters, engine loop."""
from __future__ import annotations
import asyncio, json, threading, time
from typing import Any
import pytest
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.providers.client import OpenAICompatibleClient
from app.toolcall import universal_engine, ToolCallMode, ToolCallRequest
from app.toolcall.adapter import OpenAICompatibleAdapter
from app.toolcall.mode import detect_tool_call_mode
from app.toolcall.parser import parse_tool_calls
from app.toolcall.validator import validate_call

server_app = FastAPI()
STATE: dict[str, Any] = {"behavior": "native", "calls": [], "repair_rounds": 0}


@server_app.get("/v1/models")
def models():
    return {"object": "list", "data": [{"id": "utce-test"}]}


def _tool(name: str, arguments: dict, cid: str = "") -> dict:
    return {"id": cid or f"call-{len(STATE['calls'])}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


def _native_completion(body: dict) -> dict:
    msgs = body.get("messages") or []
    user = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
    tool_results = [m for m in msgs if m.get("role") == "tool"]
    mode = STATE.get("scenario", "multi")
    tc: list[dict] = []
    content = ""
    if "utce_probe" in user and body.get("tools"):
        tc = [_tool("utce_probe", {"value": 7}, "probe-1")]
    elif mode == "multi" and not tool_results:
        tc = [_tool("system_health", {}, "c1"), _tool("resource_monitor", {}, "c2")]
    elif mode == "multi" and tool_results:
        content = "native-final: " + ";".join(str(m.get("content") or "")[:60] for m in tool_results)
    elif mode == "chain" and not tool_results:
        tc = [_tool("system_health", {}, "c1")]
    elif mode == "chain" and len(tool_results) == 1:
        tc = [_tool("memory_add", {"content": "chained-ok", "category": "long_term"}, "c2")]
    elif mode == "chain":
        content = "chain-final: " + str(tool_results[-1].get("content") or "")[:80]
    elif mode == "invalid" and not tool_results:
        tc = [_tool("nonexistent_tool", {"x": 1}, "bad-1")]
    elif mode == "invalid":
        content = "invalid-recovered"
    return {"id": "chatcmpl-utce", "object": "chat.completion", "model": body.get("model"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content,
                                                 "tool_calls": tc or None},
                         "finish_reason": "tool_calls" if tc else "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def _json_completion(body: dict, *, lenient: bool = False) -> dict:
    msgs = body.get("messages") or []
    user = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
    has_results = "Canonical tool results:" in user
    via_format = bool(body.get("response_format"))
    if "utce_probe" in user:
        content = '{"tool_calls":[{"name":"utce_probe","arguments":{"value":7}}]}'
    elif "REPAIR REQUIRED" in user:
        STATE["repair_rounds"] += 1
        content = '{"tool_calls":[{"name":"system_health","arguments":{}}]}'
    elif STATE.get("scenario", "multi") == "invalid_json" and not has_results:
        # Fenced JSON with trailing comma + unquoted key
        content = '```json\n{name: "system_health", arguments: {},}\n```' if lenient else '{bad json'
    elif not has_results:
        if STATE.get("scenario") == "invalid_tool":
            content = '{"tool_calls":[{"name":"nonexistent_tool","arguments":{"x":1}}]}'
        elif STATE.get("scenario") == "missing_arg":
            content = '{"tool_calls":[{"name":"memory_add","arguments":{"category":"long_term"}}]}'
        else:
            calls = [{"name": "system_health", "arguments": {}},
                     {"name": "resource_monitor", "arguments": {}}]
            content = json.dumps({"tool_calls": calls})
    else:
        content = json.dumps({"answer": f"{'text' if lenient else 'structured'}-final: " + user[-120:]})
    return {"id": "chatcmpl-utce", "object": "chat.completion", "model": body.get("model"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


@server_app.post("/v1/chat/completions")
async def completions(body: dict):
    STATE["calls"].append(dict(body))
    STATE["last_messages"] = body.get("messages") or []
    b = STATE["behavior"]
    if b == "native":
        return _native_completion(body)
    if body.get("tools"):
        return JSONResponse({"error": {"message": "tools parameter is not supported by this model"}}, status_code=400)
    if b == "structured":
        if body.get("response_format") and "response_format" not in STATE.get("allowed", []):
            return JSONResponse({"error": {"message": "response_format not supported"}}, status_code=400)
        return _json_completion(body, lenient=False)
    if b == "text_json":
        if body.get("response_format"):
            return JSONResponse({"error": {"message": "response_format not supported"}}, status_code=400)
        return _json_completion(body, lenient=True)
    if b == "always_bad_json":
        return {"id": "x", "choices": [{"index": 0, "message": {"role": "assistant", "content": "not json at all"},
                                        "finish_reason": "stop"}], "usage": {}}
    raise HTTPException(status_code=500, detail="unknown behavior")


@pytest.fixture(scope="module")
def utce_server():
    cfg = uvicorn.Config(server_app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(80):
        if server.started:
            break
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield {"url": f"http://127.0.0.1:{port}/v1"}
    server.should_exit = True
    th.join(timeout=3)


def make_client(url: str) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(url, "sk-utce-test", timeout=10)


def test_parser_handles_multiple_fenced_repaired_and_tagged_calls():
    text = '''<think>internal reasoning</think>
```json
[
  {"name": "system_health", "arguments": {}},
  {'name': 'memory_add', 'args': "{\\"content\\": 'hi',}"}
]
```
<tool_call>{"name":"resource_monitor","arguments":{}}</tool_call>'''
    calls, issues = parse_tool_calls(text)
    names = [c.name for c in calls]
    assert "system_health" in names and "memory_add" in names and "resource_monitor" in names
    assert all(isinstance(c.arguments, dict) for c in calls)
    assert any(i.repaired for i in issues)

    truncated, _ = parse_tool_calls('{"tool_calls":[{"name":"system_health","arguments":{}')
    assert truncated and truncated[0].name == "system_health"


def test_validator_repairs_and_reports_schema_errors():
    descriptors = {d.id: d for d in universal_engine.descriptors(["system_health", "memory_add"])}
    ok, note = validate_call(
        __import__("app.toolcall.models", fromlist=["CanonicalToolCall"]).CanonicalToolCall(
            id="c1", name="memory_add", arguments={"content": "hello", "importance": "0.8", "extra": "drop"}),
        descriptors,
    )
    assert ok is not None
    assert ok.arguments["importance"] == 0.8
    assert "extra" not in ok.arguments
    assert "unknown argument" in note

    bad, hint = validate_call(
        __import__("app.toolcall.models", fromlist=["CanonicalToolCall"]).CanonicalToolCall(
            id="c2", name="memory_add", arguments={"category": "long_term"}),
        descriptors,
    )
    assert bad is None and "missing required argument 'content'" in hint

    unknown, hint = validate_call(
        __import__("app.toolcall.models", fromlist=["CanonicalToolCall"]).CanonicalToolCall(
            id="c3", name="system_healt", arguments={}),
        descriptors,
    )
    assert unknown is None and "system_health" in hint


@pytest.mark.asyncio
async def test_auto_detection_distinguishes_native_structured_and_text_json(utce_server):
    client = make_client(utce_server["url"])
    STATE.update({"behavior": "native", "scenario": "multi", "calls": []})
    assert await detect_tool_call_mode(client, "utce-test") == ToolCallMode.NATIVE_OPENAI

    STATE.update({"behavior": "structured", "allowed": ["response_format"], "calls": []})
    assert await detect_tool_call_mode(client, "utce-test") == ToolCallMode.STRUCTURED_JSON

    STATE.update({"behavior": "text_json", "calls": []})
    assert await detect_tool_call_mode(client, "utce-test") == ToolCallMode.TEXT_JSON


@pytest.mark.asyncio
async def test_native_multi_call_parallel_and_chained_rounds(utce_server):
    client = make_client(utce_server["url"])
    STATE.update({"behavior": "native", "scenario": "multi", "calls": []})
    allowed = ["system_health", "resource_monitor", "memory_add"]
    req = ToolCallRequest(
        messages=[{"role": "user", "content": "check health and resources"}],
        tools=universal_engine.descriptors(allowed), client=client, model_id="utce-test",
        mode=ToolCallMode.NATIVE_OPENAI, max_calls=6, run_id="r-native", agent_id="main",
    )
    res = await universal_engine.run(req)
    assert res.method == ToolCallMode.NATIVE_OPENAI
    assert [e.tool_name for e in res.tool_calls] == ["system_health", "resource_monitor"]
    assert all(e.status == "completed" for e in res.tool_calls)
    assert "native-final" in res.content
    assert res.rounds == 2

    STATE.update({"scenario": "chain", "calls": []})
    req2 = ToolCallRequest(
        messages=[{"role": "user", "content": "chain"}],
        tools=universal_engine.descriptors(allowed), client=client, model_id="utce-test",
        mode=ToolCallMode.NATIVE_OPENAI, max_calls=6, run_id="r-chain", agent_id="main",
    )
    res2 = await universal_engine.run(req2)
    assert [e.tool_name for e in res2.tool_calls] == ["system_health", "memory_add"]
    assert "chain-final" in res2.content
    assert res2.rounds == 3


@pytest.mark.asyncio
async def test_structured_json_downgrade_from_unsupported_native_tools(utce_server):
    client = make_client(utce_server["url"])
    STATE.update({"behavior": "structured", "allowed": ["response_format"], "scenario": "multi", "calls": []})
    req = ToolCallRequest(
        messages=[{"role": "user", "content": "check health and resources"}],
        tools=universal_engine.descriptors(["system_health", "resource_monitor"]),
        client=client, model_id="utce-test", mode=ToolCallMode.NATIVE_OPENAI,
        max_calls=6, run_id="r-structured", agent_id="main",
    )
    res = await universal_engine.run(req)
    assert res.method == ToolCallMode.STRUCTURED_JSON
    assert any("native_openai->structured_json" in d for d in res.downgrades)
    assert len(res.tool_calls) == 2
    assert all(e.status == "completed" for e in res.tool_calls)
    assert "structured-final" in res.content


@pytest.mark.asyncio
async def test_text_json_repair_of_malformed_and_rejection_of_invalid_calls(utce_server):
    client = make_client(utce_server["url"])
    STATE.update({"behavior": "text_json", "scenario": "repair_round", "repair_rounds": 0, "calls": []})
    req = ToolCallRequest(
        messages=[{"role": "user", "content": "health"}],
        tools=universal_engine.descriptors(["system_health"]), client=client, model_id="utce-test",
        mode=ToolCallMode.NATIVE_OPENAI, max_calls=4, max_repairs=2,
        run_id="r-repair", agent_id="main",
    )
    res = await universal_engine.run(req)
    assert res.method == ToolCallMode.TEXT_JSON
    assert any("->text_json" in d for d in res.downgrades)
    assert res.repairs >= 1
    assert len(res.tool_calls) == 1 and res.tool_calls[0].tool_name == "system_health"
    assert "text-final" in res.content

    STATE.update({"scenario": "invalid_tool", "calls": []})
    req2 = ToolCallRequest(
        messages=[{"role": "user", "content": "health"}],
        tools=universal_engine.descriptors(["system_health"]), client=client, model_id="utce-test",
        mode=ToolCallMode.TEXT_JSON, max_calls=3, max_repairs=1, run_id="r-unknown", agent_id="main",
    )
    res2 = await universal_engine.run(req2)
    assert res2.tool_calls == []
    assert "Unknown tool" in json.dumps(STATE["last_messages"][-1])

    STATE.update({"scenario": "missing_arg", "calls": []})
    req3 = ToolCallRequest(
        messages=[{"role": "user", "content": "remember"}],
        tools=universal_engine.descriptors(["memory_add"]), client=client, model_id="utce-test",
        mode=ToolCallMode.TEXT_JSON, max_calls=3, max_repairs=1, run_id="r-missing", agent_id="main",
    )
    res3 = await universal_engine.run(req3)
    assert res3.tool_calls == []
    assert "missing required argument" in json.dumps(STATE["last_messages"][-1])


@pytest.mark.asyncio
async def test_budget_cap_and_streaming_callbacks(utce_server):
    client = make_client(utce_server["url"])
    STATE.update({"behavior": "native", "scenario": "multi", "calls": []})
    streamed: list[str] = []
    req = ToolCallRequest(
        messages=[{"role": "user", "content": "check"}],
        tools=universal_engine.descriptors(["system_health", "resource_monitor"]),
        client=client, model_id="utce-test", mode=ToolCallMode.NATIVE_OPENAI,
        max_calls=1, run_id="r-cap", agent_id="main", on_stream=lambda s: streamed.append(s),
    )
    res = await universal_engine.run(req)
    assert len(res.tool_calls) == 1
    assert res.budget_reached is True
    assert res.rounds >= 1
    assert "native-final" in res.content
