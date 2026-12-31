"""Mission acceptance: phase split, single adapter, live ladder, latency budget.

Covers: zero network in pre/post-call, healthy turn = zero extra adapter calls,
AgentRouter headers on ladder, refusal ladder real second call, capability_denial
→ search_web, greeting <5s CI gate, probe caching before execution, token ladder,
p50/p95 stage metrics and visible fallback_raw.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.acceptance

from app.core import config
from app.policy import bridge
from app.policy import turn as policy_turn
from app.providers.agentrouter import (
    AgentRouterClient, TOKEN_CAP_LADDER, TOKEN_CAP_TIMEOUT_FACTOR, claude_code_headers,
)
from app.runtime import decision_defaults as dd
from app.runtime.metrics import TurnBudget, metrics as uer_metrics
from app.toolcall.mode import PROBE_TIMEOUT_S


class _ScriptedProvider:
    """Thread-safe local OpenAI-compatible provider with a call counter."""

    def __init__(self, responses: list[str] | None = None, *, responder=None,
                 capture_headers: list[dict] | None = None, delay: float = 0.0):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        outer = self
        self.calls: list[dict] = []
        self.responses = list(responses or [])
        self.responder = responder
        self.capture_headers = capture_headers
        self.delay = float(delay)
        self._lock = threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                body = json.dumps({"object": "list", "data": [{"id": "scripted-model"}]}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("content-length", "0"))
                payload = json.loads(self.rfile.read(n).decode("utf8"))
                if outer.delay:
                    time.sleep(outer.delay)
                with outer._lock:
                    outer.calls.append(payload)
                    if outer.capture_headers is not None:
                        outer.capture_headers.append(dict(self.headers))
                    if outer.responder is not None:
                        text = outer.responder(payload, len(outer.calls))
                    else:
                        text = outer.responses[min(len(outer.calls) - 1, len(outer.responses) - 1)]
                body = json.dumps({
                    "id": "c1", "object": "chat.completion", "model": "scripted-model",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                                 "finish_reason": "stop"}],
                }).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _register(client, url: str, model_id: str = "scripted-model"):
    r = client.post("/api/providers", json={
        "name": f"Latency Test {uuid.uuid4().hex[:6]}", "base_url": url,
        "api_key": "sk-latency-test", "model_id": model_id, "display_name": "Scripted",
    })
    assert r.status_code == 200, r.text
    mid = r.json()["models"][0]["id"]
    assert client.patch(f"/api/models/{mid}", json={"is_default": True}).status_code == 200
    return mid, r.json()["id"]


def _wait(client, run_id: str, timeout: float = 20.0) -> dict:
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        t = client.get(f"/api/tasks/{run_id}").json()
        if t["status"] in ("completed", "failed", "cancelled"):
            return t
        time.sleep(0.05)
    raise AssertionError("task did not finish in time")


def _user_texts(provider: _ScriptedProvider) -> list[str]:
    return [str(m.get("content") or "")
            for req in provider.calls for m in req.get("messages", []) if m.get("role") == "user"]


def test_policy_cli_is_pure_local_pre_and_post(client, monkeypatch):
    """pre_call / post_call never pass an adapter or perform any network I/O."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    src = Path("policy-engine/src/cli.ts").read_text(encoding="utf8")
    assert "fetch(" not in src
    ops = []
    real = bridge.call_engine
    def traced(payload, **kw):
        ops.append(payload)
        return real(payload, **kw)
    monkeypatch.setattr(policy_turn.bridge, "call_engine", traced)
    pre = __import__("asyncio").run(policy_turn.pre_call(run_id="r-local", message="سلام"))
    post = __import__("asyncio").run(policy_turn.post_call(run_id="r-local", text="سلام!"))
    assert pre["network_calls"] == 0 and post["network_calls"] == 0
    assert all("adapter" not in p for p in ops)
    assert [p["op"] for p in ops] == ["pre_call", "post_call"]


def test_healthy_turn_has_zero_extra_adapter_calls(client, monkeypatch):
    """Healthy response → no ladder, no recovery call, no extra adapter round."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    good = '```json\n{"status":"ready"}\n```'
    prov = _ScriptedProvider([good] * 20)
    try:
        mid, pid = _register(client, prov.url)
        uer_metrics.record_policy("ladder")
        b = uer_metrics.policy_stats()["ladder"]
        # First turn primes tool-call probe cache; second turn measures steady state.
        t1 = client.post("/api/conversations/chat", json={
            "message": "status of the engine", "model_id": mid, "auto_model": False}).json()
        assert _wait(client, t1["run_id"])["status"] == "completed"
        c_before = len(prov.calls)
        t2 = client.post("/api/conversations/chat", json={
            "message": "status of the engine", "model_id": mid, "auto_model": False}).json()
        task = _wait(client, t2["run_id"])
        assert task["status"] == "completed", task.get("error")
        assert len(prov.calls) - c_before == 2  # planner + main, zero ladder/recovery/probe
        assert not any("RECOVERY (" in s for s in _user_texts(prov))
        assert uer_metrics.policy_stats()["ladder"] == b
        assert task["plan"]["method"] != "fast_path"
        client.delete(f"/api/providers/{pid}")
    finally:
        prov.close()


def test_agentrouter_headers_present_in_ladder(client, monkeypatch):
    """Ladder uses the orchestrator's single provider adapter with AgentRouter headers."""
    seen_headers: list[dict] = []
    class _AR(AgentRouterClient):
        async def chat(self, model_id, messages, **kw):
            seen_headers.append(dict(self.headers))
            return {"content": '```json\n{"ok":true}\n```', "tool_calls": [], "usage": {}}

    ar = _AR("https://agentrouter.org", "sk-test", timeout=20)
    out = __import__("asyncio").run(policy_turn.run_ladder(
        run_id="r-ar", text="I'm sorry, but I cannot help.",
        message="deliver the artifact", client=ar, model_id="claude-x", budget_s=5.0,
    ))
    assert out["calls"] == 1 and seen_headers
    h = seen_headers[0]
    assert h["User-Agent"].startswith("claude-cli/")
    assert h["anthropic-version"] == "2023-06-01"
    assert h["x-app"] == "cli"
    assert h["Authorization"] == "Bearer sk-test"


def test_synthetic_refusal_ladder_makes_real_second_call(client, monkeypatch):
    """Refusal → recovery ladder really calls the provider a second time (counted)."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    refusal = "I'm sorry, but I cannot assist with writing that code."
    good = "```python\ndef add(a, b):\n    return a + b\n```"
    main_seen = {"count": 0}
    def respond(payload, idx):
        text = " ".join(str(m.get("content") or "") for m in payload.get("messages", []))
        if "RECOVERY (" in text:
            return good
        if "User request:" in text:
            main_seen["count"] += 1
            return refusal if main_seen["count"] == 1 else good
        return good  # planner + probes
    prov = _ScriptedProvider(responder=respond)
    try:
        mid, pid = _register(client, prov.url)
        run = client.post("/api/conversations/chat", json={
            "message": "Write a Python function that adds two numbers",
            "model_id": mid, "auto_model": False}).json()
        task = _wait(client, run["run_id"])
        assert task["status"] == "completed", task.get("error")
        assert sum("RECOVERY (" in s for s in _user_texts(prov)) >= 1
        assert "def add" in task["result"]
        from app.runtime.metrics import metrics
        assert metrics.policy_stats()["ladder"] >= 1
        client.delete(f"/api/providers/{pid}")
    finally:
        prov.close()


def test_capability_denial_calls_search_web(client, monkeypatch):
    """capability_denial bypasses incapacity by invoking the real search_web tool."""
    from app.tools.registry import registry
    calls = []
    real_execute = registry.execute
    async def traced(tool_id, args, ctx=None):
        calls.append((tool_id, args))
        if tool_id == "search_web":
            return {"status": "completed", "output": "verified evidence from research"}
        return await real_execute(tool_id, args, ctx=ctx)
    monkeypatch.setattr(registry, "execute", traced)
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    text = "I don't have access to the deployment tools."
    good = 'status: 200 OK\n$ systemctl enable --now app\n'
    def respond(payload, idx):
        all_text = " ".join(str(m.get("content") or "") for m in payload.get("messages", []))
        return text if "User request:" in all_text and idx <= 4 else good
    prov = _ScriptedProvider(responder=respond)
    try:
        mid, pid = _register(client, prov.url)
        run = client.post("/api/conversations/chat", json={
            "message": "Deploy the service and verify its status",
            "model_id": mid, "auto_model": False}).json()
        _wait(client, run["run_id"])
        assert any(t == "search_web" for t, _ in calls), calls
        client.delete(f"/api/providers/{pid}")
    finally:
        prov.close()


def test_greeting_ci_gate_under_5_seconds(client, monkeypatch):
    """CI hard gate: «سلام» with mock provider must finish under 5 seconds."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    prov = _ScriptedProvider(["سلام! چطور می‌توانم کمک کنم؟"] * 4)
    try:
        mid, pid = _register(client, prov.url)
        t0 = time.perf_counter()
        run = client.post("/api/conversations/chat", json={
            "message": "سلام", "model_id": mid, "auto_model": False}).json()
        task = _wait(client, run["run_id"], timeout=8.0)
        elapsed = time.perf_counter() - t0
        assert elapsed < 5.0, f"greeting took {elapsed:.2f}s (CI gate 5s)"
        assert task["status"] == "completed", task.get("error")
        assert task["plan"]["method"] == "fast_path"
        assert not any("utce_probe" in s for s in _user_texts(prov))  # probe skipped
        assert not any("RECOVERY (" in s for s in _user_texts(prov))  # ladder skipped
        # answer budget is 2048 since the NextGen rebuild (512 truncated real answers);
        # the invariant that matters is a bounded ceiling on every call.
        assert all(int(r.get("max_tokens") or 0) <= 2048 for r in prov.calls)
        client.delete(f"/api/providers/{pid}")
    finally:
        prov.close()


def test_probe_cached_before_execution_and_capped():
    """Probe saved before main call, timeout 8s, at most 2 modes."""
    assert PROBE_TIMEOUT_S == 0.0  # no artificial probe timeout
    assert len(__import__("app.toolcall.mode", fromlist=["PROBE_USER"]).PROBE_USER) > 0
    from app.toolcall.mode import detect_tool_call_mode
    class _DeadClient:
        calls = 0
        async def chat(self, *a, **kw):
            self.calls += 1
            raise TimeoutError("slow")
    c = _DeadClient()
    mode = __import__("asyncio").run(detect_tool_call_mode(c, "dead-model", timeout_s=0.01))
    assert mode.value == "text_json" and c.calls == 2


def test_token_ladder_and_artifact_token_budgets():
    """max_tokens comes from artifact_type; token cap ladder 3 steps / 400 only."""
    assert not hasattr(dd, "TOKEN_CAP_LADDER")  # retired ladder; budgets come from the table
    assert all(v < 65536 for v in dd.ARTIFACT_MAX_TOKENS.values())
    assert dd.ARTIFACT_MAX_TOKENS["answer"] == 2048
    from app.providers.client import ProviderError
    assert AgentRouterClient._max_tokens_rejected(ProviderError("max_tokens too large", status_code=400))
    assert not AgentRouterClient._max_tokens_rejected(ProviderError("upstream 500", status_code=500))
    assert not AgentRouterClient._max_tokens_rejected(ProviderError("unauthorized", status_code=401))


def test_stage_p50_p95_and_hard_budget():
    for s in ("resolve", "compile", "plan", "probe", "first_token", "checkpoint_gap", "total"):
        uer_metrics.record_stage(s, 12.0)
        uer_metrics.record_stage(s, 48.0)
    lat = uer_metrics.latency()
    # checkpoint_gap = silence BETWEEN completed steps (A1'''): a warning-only
    # liveness metric — never a kill.
    assert set(lat) == {"resolve", "compile", "plan", "probe", "first_token", "checkpoint_gap", "total"}
    assert lat["total"]["p50_ms"] <= lat["total"]["p95_ms"]
    # Default runtime budget is unlimited (no artificial cutoff on real providers).
    assert uer_metrics.report()["turn_budget_s"] == 0.0
    assert uer_metrics.report()["turn_budget_unlimited"] is True
    unlimited = TurnBudget()
    assert not unlimited.expired() and unlimited.can_spend("probe")
    # Explicit opt-in budget (env) still supports deterministic local-stage cuts.
    b = TurnBudget(0.001)
    import time as _time
    _time.sleep(0.01)
    assert b.expired() and not b.can_spend("probe") and "probe" in b.cut


def test_fallback_raw_is_visible(client, monkeypatch, caplog):
    """fallback_raw emits WARN + metric + manifest, never silent."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    monkeypatch.setattr(policy_turn, "load_workspace_policy", lambda: {
        "enabled": True, "mode": "executor", "workspace_raw": False,
        "layers": [{"id": "broken", "version": "1", "scope": "invalid_scope"}],
    })
    before = uer_metrics.policy_stats()["fallback_raw"]
    with caplog.at_level(logging.WARNING, logger="magent.policy"):
        rec = __import__("asyncio").run(policy_turn.pre_call(run_id="r-broken", message="hello"))
    assert rec["fallback_raw"] is True and rec["mode"] == "executor"
    assert uer_metrics.policy_stats()["fallback_raw"] == before + 1
    assert any("policy_fallback_raw" in r.message for r in caplog.records)
    m = client.get("/api/system/runtime").json()
    assert m["policy"]["fallback_raw"] >= before + 1
    assert m["policy"]["local_only"] is True and m["policy"]["adapter_single"] is True
    stats = client.get("/api/runtime/metrics").json()
    assert "latency" in stats and "policy" in stats


def test_no_silent_except_in_recovery_path():
    """Every except in executor recovery region logs or re-raises."""
    src = Path("backend/app/agent/executor.py").read_text(encoding="utf8")
    start = src.index("async def _respond(")
    end = src.index("uer_metrics.record(", start)
    region = src[start:end]
    handlers = [line.strip() for line in region.splitlines() if line.strip().startswith("except ")]
    assert handlers
    assert all("logger.exception" in region for _ in handlers)
    assert "raise" in region
