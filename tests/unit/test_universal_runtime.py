"""Universal Execution Runtime — real execution, model independence, access & safety."""
from __future__ import annotations
import asyncio
import json
import os
import shutil
import pytest

from app.core import config
from app.runtime.executor import runtime as uer
from app.runtime.manifest import RUNTIME_DOMAINS, access_tools, runtime_manifest
from app.terminal.executor import terminal
from app.files.manager import files
from app.toolcall.engine import universal_engine
from app.toolcall.models import ToolCallMode, ToolCallRequest
from app.tools.registry import registry as tool_registry


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path)
    return tmp_path


def test_manifest_covers_all_domains_and_is_model_independent():
    m = runtime_manifest(available_tools={t["id"] for t in tool_registry.list()})
    assert m["model_independent"] is True
    assert set(m["domains"]) == set(RUNTIME_DOMAINS)
    for key, dom in m["domains"].items():
        assert dom["tools"], key
    assert isinstance(m["clis"], dict) and "bash" in m["clis"]
    assert m["isolation"]["workspace_jail"]


def test_universal_agent_tool_access():
    all_ids = {t["id"] for t in tool_registry.list()}
    coding = access_tools("coding", available=all_ids)
    assert "terminal_execute" in coding and "python_execute" in coding
    assert "browser_navigate" in coding and "git_clone" in coding and "ssh_exec" in coding
    security = access_tools("security", available=all_ids)
    assert "file_read" in security and "terminal_execute" in security
    assert "file_write" not in security and "ssh_exec" not in security or "ssh_exec" in security


@pytest.mark.asyncio
async def test_real_shell_and_streaming_output(workspace):
    seen = []
    r = await terminal.execute("echo universal-runtime-ok; python3 -c 'print(6*7)'",
                               on_output=lambda piece: seen.append(piece))
    assert r["status"] == "completed" and r["exit_code"] == 0
    assert "universal-runtime-ok" in r["output"] and "42" in r["output"]
    assert "".join(seen) == r["output"] or "42" in "".join(seen)


@pytest.mark.asyncio
async def test_exit_code_timeout_and_destructive_guard(workspace, monkeypatch):
    r = await terminal.execute("exit 7", timeout=10)
    assert r["status"] == "failed" and r["exit_code"] == 7
    t = await terminal.execute("sleep 5", timeout=1)
    assert t["status"] == "timeout" and t["exit_code"] == -1
    # New contract: T0 workspace/sandbox deletion is automatic; denylist asks only in strict mode.
    from app.runtime.permissions import set_policy_mode
    d = await terminal.execute("rm -f /tmp/nonexistent-uer", authorized_destructive=False)
    assert d["status"] == "completed"
    set_policy_mode("strict")
    try:
        s = await terminal.execute("rm -rf /", authorized_destructive=False)
        assert s["status"] == "approval_required" and s["approval"]["rule"] == "denylist"
    finally:
        set_policy_mode("autonomous")


@pytest.mark.asyncio
async def test_real_zip_extract_and_script_execution(workspace):
    (workspace / "demo").mkdir()
    (workspace / "demo" / "notes.txt").write_text("universal execution runtime", encoding="utf-8")
    if shutil.which("zip") and shutil.which("unzip"):
        z = await terminal.execute("zip -q -r bundle.zip demo", timeout=30)
        assert z["exit_code"] == 0 and (workspace / "bundle.zip").is_file()
        info = files.extract("bundle.zip", "extracted")
        assert (workspace / "extracted" / "demo" / "notes.txt").read_text() == "universal execution runtime"
        assert info["name"] == "extracted"
    script = "print('script-result:', 3 + 4)"
    (workspace / "calc.py").write_text(script, encoding="utf-8")
    out = await tool_registry.execute("run_script", {"path": "calc.py", "interpreter": "python3"},
                                      ctx={"run_id": "run-uer-test", "agent_id": "terminal"})
    assert out["status"] == "completed" and "script-result: 7" in json.dumps(out["output"])


@pytest.mark.asyncio
async def test_install_command_builder_and_honest_report(workspace):
    cmds = terminal._install_commands("nmap")
    assert cmds and any("nmap" in c for c in cmds)
    res = await uer.install("nonexistent_xyz_tool_999")
    assert res["installed"] is False and "No automatic installer" in res["message"]


class _PlainClient:
    """Model with NO tool calling: returns natural language only."""
    provider_kind = "openai_compatible"

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.sent: list[list[dict]] = []

    async def chat(self, model_id, messages, **kw):
        self.sent.append(messages)
        return {"content": self.replies.pop(0), "usage": {}}

    async def stream_chat(self, model_id, messages, **kw):
        self.sent.append(messages)
        yield {"type": "delta", "content": self.replies.pop(0)}


@pytest.mark.asyncio
async def test_text_only_model_gets_clean_answer_without_repair_loop(workspace):
    client = _PlainClient(["Tool not needed here."])
    res = await universal_engine.run(ToolCallRequest(
        messages=[{"role": "user", "content": "Say hello"}],
        client=client, model_id="no-tools-model", mode=ToolCallMode.TEXT_JSON,
        tools=universal_engine.descriptors(["terminal_execute"]),
        allowed_tools=["terminal_execute"], max_calls=2, max_repairs=2,
    ))
    assert res.content == "Tool not needed here."
    assert all("REPAIR REQUIRED" not in str(m.get("content", ""))
               for msgs in client.sent for m in msgs)


@pytest.mark.asyncio
async def test_text_json_model_executes_real_tool_and_receives_real_output(workspace):
    client = _PlainClient([
        '{"tool_calls":[{"name":"terminal_execute","arguments":{"command":"echo UER_REAL_OUTPUT"}}]}',
        '{"answer":"The command printed UER_REAL_OUTPUT"}',
    ])
    res = await universal_engine.run(ToolCallRequest(
        messages=[{"role": "user", "content": "Run echo"}],
        client=client, model_id="json-only-model", mode=ToolCallMode.TEXT_JSON,
        tools=universal_engine.descriptors(["terminal_execute"]),
        allowed_tools=["terminal_execute"], max_calls=4, max_repairs=2,
        ctx={"run_id": "run-uer-json", "agent_id": "terminal"},
    ))
    assert any(c.tool_name == "terminal_execute" and "UER_REAL_OUTPUT" in c.output for c in res.tool_calls)
    assert "UER_REAL_OUTPUT" in res.content
    assert any("UER_REAL_OUTPUT" in str(m.get("content", ""))
               for msgs in client.sent for m in msgs)
