"""Regression tests for Android child limits and structured tool results."""
from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from app.core import config
from app.runtime import answer
from app.tools.registry import ToolSpec, _resolve_tool_value, registry


def _clear_android_env(monkeypatch):
    for name in ("TERMUX_VERSION", "ANDROID_ROOT", "ANDROID_DATA", "PREFIX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(config.sys, "getandroidapilevel", raising=False)
    monkeypatch.setattr(config.sys, "platform", "linux")
    monkeypatch.setattr(config.os, "uname", lambda: SimpleNamespace(release="6.8.0-generic"))


def test_android_detection_and_address_space_policy(monkeypatch):
    _clear_android_env(monkeypatch)
    monkeypatch.setattr(config, "RUNTIME_LIMIT_MEMORY", True)
    assert config.is_android_runtime() is False
    assert config.should_limit_address_space() is True

    monkeypatch.setenv("TERMUX_VERSION", "0.118.0")
    assert config.is_android_runtime() is True
    assert config.should_limit_address_space() is False

    monkeypatch.delenv("TERMUX_VERSION")
    monkeypatch.setattr(config.sys, "platform", "android")
    assert config.is_android_runtime() is True
    assert config.should_limit_address_space() is False


def test_non_android_memory_limit_can_be_disabled(monkeypatch):
    _clear_android_env(monkeypatch)
    monkeypatch.setattr(config, "RUNTIME_LIMIT_MEMORY", False)
    assert config.should_limit_address_space() is False


def test_terminal_preexec_honors_address_space_policy(monkeypatch):
    import resource

    from app.terminal.executor import TerminalEngine

    calls = []
    monkeypatch.setattr(resource, "setrlimit", lambda kind, limits: calls.append((kind, limits)))
    monkeypatch.setattr(resource, "getrlimit", lambda kind: (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
    apply = TerminalEngine._preexec()
    assert apply is not None

    monkeypatch.setattr(config, "should_limit_address_space", lambda: False)
    apply()
    assert calls and all(kind != resource.RLIMIT_AS for kind, _ in calls)

    calls.clear()
    monkeypatch.setattr(config, "should_limit_address_space", lambda: True)
    apply()
    assert any(kind == resource.RLIMIT_AS for kind, _ in calls)


@pytest.mark.asyncio
async def test_nested_awaitables_are_resolved_before_result_persistence():
    async def nested_value():
        return "resolved"

    value = await _resolve_tool_value({
        "output": {"items": [nested_value()]},
        "pair": (nested_value(),),
    })
    assert value == {"output": {"items": ["resolved"]}, "pair": ("resolved",)}
    assert not inspect.isawaitable(value["output"]["items"][0])


@pytest.mark.asyncio
async def test_registry_does_not_store_coroutine_objects(monkeypatch):
    from app.runtime import permissions

    async def allow(*args, **kwargs):
        return {"allowed": True, "tier": "T1", "rule": "test", "decision": "test"}

    monkeypatch.setattr(permissions.permissions, "authorize", allow)

    async def handler(args, ctx):
        async def git_value():
            return {"branches": ["main"]}

        return {"output": {"git": git_value()}, "items": [git_value()]}

    tool_id = "test_nested_awaitable_result"
    registry.register(ToolSpec(
        id=tool_id, name="Nested awaitable test", description="test",
        input_schema={"type": "object"}, handler=handler,
    ), persist=False)
    try:
        result = await registry.execute(tool_id, {}, ctx={"run_id": "test-nested-awaitable"})
        assert result["status"] == "completed"
        assert result["output"]["output"]["git"] == {"branches": ["main"]}
        assert result["output"]["items"] == [{"branches": ["main"]}]
    finally:
        registry.unregister(tool_id)


def test_answer_rendering_tolerates_malformed_result_envelopes():
    rows = [{
        "status": "completed",
        "title": "Tool step",
        "tool_result": "not-a-mapping",
        "output": {"stdout": "real output"},
    }]
    evidence = answer.human_evidence(rows)
    assert "real output" in evidence
    assert "real output" in answer.summarize_results(rows)
    assert answer.human_evidence(["malformed"]) == ""
    assert "No reportable result" in answer.summarize_results(["malformed"])
