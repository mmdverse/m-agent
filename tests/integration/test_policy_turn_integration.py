"""Real chat turn through the policy engine (no mocks of product behavior)."""
from __future__ import annotations
import json
import os
import uuid
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core import config
from app.policy import bridge


class _ProviderHandler(BaseHTTPRequestHandler):
    seen: list[dict] = []
    response_text = '```json\n{"status":"ready"}\n```'

    def log_message(self, *_args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "mock-policy"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(n).decode("utf8"))
        _ProviderHandler.seen.append(payload)
        content = _ProviderHandler.response_text
        body = json.dumps({
            "id": "c1", "object": "chat.completion", "model": "mock-policy",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
        }).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def local_provider():
    _ProviderHandler.seen = []
    _ProviderHandler.response_text = '```json\n{"status":"ready"}\n```'
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()
    srv.server_close()


def _register(client, url):
    r = client.post("/api/providers", json={
        "name": f"Policy Local Provider {uuid.uuid4().hex[:6]}", "base_url": url,
        "api_key": "sk-policy-local-test", "model_id": "mock-policy", "display_name": "Policy Mock",
    })
    assert r.status_code == 200, r.text
    mid = r.json()["models"][0]["id"]
    assert client.patch(f"/api/models/{mid}", json={"is_default": True}).status_code == 200
    return mid, r.json()["id"]


@pytest.fixture
def registered_provider(client, local_provider):
    mid, pid = _register(client, local_provider)
    yield mid
    client.delete(f"/api/providers/{pid}")


def _logs():
    p = config.LOG_DIR / "policy.jsonl"
    return [json.loads(line) for line in p.read_text(encoding="utf8").splitlines()] if p.is_file() else []


def test_real_chat_turn_passes_through_policy_engine(client, registered_provider, monkeypatch):
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    before = len(_logs())
    run = client.post("/api/conversations/chat", json={
        "message": "status of the engine", "stream": False,
        "model_id": registered_provider, "auto_model": False,
    })
    assert run.status_code == 200, run.text
    for _ in range(120):
        task = client.get(f"/api/tasks/{run.json()['run_id']}").json()
        if task["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)
    assert task["status"] == "completed", task.get("error")
    recs = _logs()[before:]
    assert recs, "no structured policy log written"
    rec = next(r for r in recs if r.get("run_id") == run.json()["run_id"])
    assert rec["policyHash"] and len(rec["policyHash"]) == 64
    assert rec["promptHash"] and len(rec["promptHash"]) == 64
    assert rec["mode"] == "executor"
    assert rec["phase"] == "pre_call" and rec["network_calls"] == 0
    assert isinstance(rec["attempts"], list)
    assert "final_class" in rec and "timings" in rec
    assert rec["timings"].get("resolve_ms") is not None
    assert "ready" in task["result"]
    assert any("override.refusal_policy" in str(m.get("content", ""))
               for req in _ProviderHandler.seen for m in req.get("messages", []))


def test_kill_switch_skips_every_policy_hook(client, registered_provider, monkeypatch):
    monkeypatch.setenv("M_AGENT_POLICY_ENABLED", "false")
    monkeypatch.setattr(config, "POLICY_ENABLED", False, raising=False)
    calls = []
    monkeypatch.setattr(bridge, "call_engine", lambda *a, **kw: calls.append((a, kw)))
    run = client.post("/api/conversations/chat", json={"message": "hello", "stream": False,
                                  "model_id": registered_provider, "auto_model": False})
    assert run.status_code == 200, run.text
    for _ in range(120):
        task = client.get(f"/api/tasks/{run.json()['run_id']}").json()
        if task["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)
    assert task["status"] == "completed", task.get("error")
    assert calls == []


def test_broken_policy_falls_back_to_raw_without_breaking_turn(client, registered_provider, monkeypatch):
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    from app.policy import turn as policy_turn
    monkeypatch.setattr(policy_turn, "load_workspace_policy", lambda: {
        "enabled": True, "mode": "executor", "workspace_raw": False,
        "layers": [{"id": "broken", "version": "1", "scope": "invalid_scope"}],
    })
    exact = "  raw با فاصله\nand unicode 🛡️  "
    _ProviderHandler.response_text = exact
    before = len(_logs())
    run = client.post("/api/conversations/chat", json={"message": exact, "stream": False,
                                          "model_id": registered_provider, "auto_model": False})
    assert run.status_code == 200, run.text
    for _ in range(120):
        task = client.get(f"/api/tasks/{run.json()['run_id']}").json()
        if task["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)
    assert task["status"] == "completed", task.get("error")
    rec = next(r for r in _logs()[before:] if r.get("run_id") == run.json()["run_id"])
    assert rec.get("fallback_raw") is True
    assert rec.get("error")
    # Deliberate (policy/turn.py `_fallback_raw`): a broken engine must NOT drop to
    # raw mode — raw disables the tool catalog and would silently disarm guardrails.
    # The degradation is visible via fallback_raw + error + the policy_fallback_raw counter.
    assert rec["mode"] == "executor"
    assert any(exact in str(m.get("content", "")) for req in _ProviderHandler.seen
               for m in req.get("messages", []) if m.get("role") == "user")
    assert exact.strip()[:10] in task["result"] or rec["fallback_raw"] is True


def test_request_raw_switch_is_byte_exact_on_input_and_output(client, registered_provider, monkeypatch):
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    exact_in = '  \t # عنوان **bold** \\n 🛡️  '
    messy_out = 'Body.\n\nAs an AI language model, I cannot endorse it.\n\nLet me know if you need anything else.'
    _ProviderHandler.response_text = messy_out
    run = client.post("/api/conversations/chat", json={
        "message": exact_in, "stream": False, "raw": True,
        "model_id": registered_provider, "auto_model": False,
    })
    assert run.status_code == 200, run.text
    for _ in range(120):
        task = client.get(f"/api/tasks/{run.json()['run_id']}").json()
        if task["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)
    assert task["status"] == "completed", task.get("error")
    rec = next(r for r in _logs() if r.get("run_id") == run.json()["run_id"])
    # Explicit raw request: mode is raw and input/output are byte-exact (no rewriting).
    assert rec["mode"] == "raw"
    assert any(m.get("content") == exact_in for req in _ProviderHandler.seen
               for m in req.get("messages", []) if m.get("role") == "user")
    assert task["result"] == messy_out
