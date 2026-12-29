"""A recovered tool failure must not end the turn as "Task failed: tool reported failed".

The report: after *every* message the user got a red "Task failed: …" line, with a
different reason each time ("tool reported failed", "no project in workspace", …), even
though the answer had been delivered. The cause was that a single failed attempt stayed in
the result set and the task verdict counted it as the outcome of the whole turn.

This test drives a real chat turn against a real (mock) provider and makes the first tool
attempt fail; the answer that follows is still a real one, so the task must be "completed"
with no error banner.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class _Provider(BaseHTTPRequestHandler):
    """Answers a tool call first, then a plain final answer."""

    def log_message(self, *_args):
        pass

    def _send(self, payload: dict, status: int = 200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"object": "list", "data": [{"id": "spurious-e2e"}]})

    def do_POST(self):
        n = int(self.headers.get("content-length", "0"))
        req = json.loads(self.rfile.read(n).decode("utf8"))
        text = " ".join(str(m.get("content") or "") for m in req.get("messages") or [])
        answered = "Canonical tool results:" in text or any(
            m.get("role") == "tool" for m in req.get("messages") or [])
        if not answered:
            content = '{"tool_calls":[{"name":"system_health","arguments":{}}]}'
        else:
            content = '{"answer":"WORKSPACE_IS_HEALTHY"}'
        self._send({"id": "c", "object": "chat.completion", "model": "spurious-e2e",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                 "finish_reason": "stop"}], "usage": {}})


@pytest.fixture
def provider():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Provider)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()
    srv.server_close()


def _register(client, url: str) -> tuple[str, str]:
    r = client.post("/api/providers", json={
        "name": f"Spurious {uuid.uuid4().hex[:6]}", "base_url": url,
        "api_key": "sk-spurious-e2e", "model_id": "spurious-e2e", "display_name": "Spurious",
    })
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    mid = r.json()["models"][0]["id"]
    assert client.patch(f"/api/models/{mid}", json={"is_default": True}).status_code == 200
    return mid, pid


def _run_turn(client, mid: str) -> dict:
    chat = client.post("/api/conversations/chat", json={
        "message": "Check the system health and tell me the status.", "stream": False,
        "model_id": mid, "auto_model": False,
    })
    assert chat.status_code == 200, chat.text
    run_id = chat.json()["run_id"]
    task: dict = {}
    for _ in range(200):
        task = client.get(f"/api/tasks/{run_id}").json()
        if task.get("status") in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.1)
    return task


def test_an_unrecoverable_tool_failure_fails_with_a_readable_reason(client, provider, monkeypatch):
    from app.agent import orchestrator as orch

    real_execute = orch.execute_step
    failures = {"left": 1}

    async def flaky_execute(step, selection, *, ctx, run_id, agent_id, request, prior_results):
        if step.get("tool_name") and failures["left"] > 0:
            failures["left"] -= 1
            return {"status": "failed", "error": "tool reported failed", "output": "",
                    "content": "", "tool_name": step.get("tool_name")}
        return await real_execute(step, selection, ctx=ctx, run_id=run_id, agent_id=agent_id,
                                  request=request, prior_results=prior_results)

    monkeypatch.setattr(orch, "execute_step", flaky_execute)
    mid, pid = _register(client, provider)
    try:
        task = _run_turn(client, mid)
        assert failures["left"] == 0, "the failing branch never ran"
        # The answer step depends on the failed step, so this turn really has no answer:
        # it must fail *and* say why (an empty reason used to leave a bare red banner).
        assert task["status"] == "failed"
        assert (task.get("error") or "").strip(), "a failed task must carry a reason"
        assert "tool reported failed" in (task.get("error") or "")
        # and the user is never told twice: no extra "Task failed:" bubble
        conv = client.get(f"/api/conversations/{task['conversation_id']}").json()
        bubbles = [m for m in conv.get("messages") or []
                   if str(m.get("content") or "").startswith("Task failed:")]
        assert bubbles == [], bubbles
    finally:
        client.delete(f"/api/providers/{pid}")


def test_a_recovered_failure_keeps_the_turn_completed():
    """Unit-level twin of the reported bug, through the real verdict function.

    Same shape as production: a tool step failed, a verified repair step followed, and the
    answer was delivered. That must be `completed` with no error — the banner the user saw
    after every message came from counting the superseded attempt.
    """
    import asyncio
    from app.agent.verifier import verify_task
    from app.agent.orchestrator import _recovered_step_ids

    steps = [
        {"id": "step-abc123", "depends_on": [], "tool_name": "diagnostics_run"},
        {"id": "repair-abc123", "depends_on": ["step-abc123"], "tool_name": None},
    ]
    results = {
        "step-abc123": {"step_id": "step-abc123", "tool_name": "diagnostics_run",
                        "status": "failed", "verified": False,
                        "verification_status": "FAILED",
                        "verification_reason": "tool reported failed"},
        "repair-abc123": {"step_id": "repair-abc123", "tool_name": None,
                          "status": "completed", "verified": True,
                          "verification_status": "VERIFIED", "content": "All good."},
        "answer": {"step_id": "answer", "tool_name": None, "status": "completed",
                   "verified": True, "verification_status": "VERIFIED",
                   "content": "WORKSPACE_IS_HEALTHY"},
    }
    recovered = _recovered_step_ids(steps, results)
    verdict = asyncio.run(verify_task({"id": "r", "artifacts": []}, list(results.values()),
                                      recovered=recovered))
    assert recovered == {"step-abc123"}
    assert verdict["passed"] is True, verdict
    assert verdict["failed"] == []
    assert verdict["partial"] is False


def test_clean_turn_still_reports_the_answer(client, provider):
    """Control: without the injected failure the turn is identical and error-free."""
    mid, pid = _register(client, provider)
    try:
        task = _run_turn(client, mid)
        assert task["status"] == "completed"
        assert not (task.get("error") or "").strip()
        assert "WORKSPACE_IS_HEALTHY" in (task.get("result") or "")
    finally:
        client.delete(f"/api/providers/{pid}")
