"""End-to-end: a real turn produces a progressive, replayable segment trace.

The provider here is a real HTTP OpenAI-compatible server (no monkeypatched product
code): it asks for one tool call, gets the tool result, then answers. Everything else
— engine, registry, orchestrator, verifier, segments — is production code.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core import config


class _Handler(BaseHTTPRequestHandler):
    calls: list[dict] = []

    def log_message(self, *_args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list",
                           "data": [{"id": "mock-segments"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(n).decode("utf8"))
        _Handler.calls.append(payload)
        messages = payload.get("messages") or []
        already_ran_tool = any(m.get("role") == "tool" for m in messages)
        if not already_ran_tool:
            message = {
                "role": "assistant",
                "content": "برای پاسخ دقیق باید فهرست فایل‌های ورک‌اسپیس را ببینم.",
                "tool_calls": [{
                    "id": "call_seg_1", "type": "function",
                    "function": {"name": "file_list", "arguments": json.dumps({"path": "."})},
                }],
            }
        else:
            message = {"role": "assistant", "content": "ورک‌اسپیس را دیدم؛ همه چیز مرتب است."}
        body = json.dumps({
            "id": "c1", "object": "chat.completion", "model": "mock-segments",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42},
        }).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def seg_provider():
    _Handler.calls = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()
    srv.server_close()


def _register(client, url: str) -> str:
    r = client.post("/api/providers", json={
        "name": f"Segments Provider {uuid.uuid4().hex[:6]}", "base_url": url,
        "api_key": "sk-segments-local", "model_id": "mock-segments",
        "display_name": "Segments Mock"})
    assert r.status_code == 200, r.text
    mid = r.json()["models"][0]["id"]
    client.patch(f"/api/models/{mid}", json={"is_default": True,
                                             "capabilities": {"tool_calling": True,
                                                              "context_length": 32000}})
    return mid


def _wait(client, run_id: str, timeout: float = 90) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        t = client.get(f"/api/tasks/{run_id}").json()
        if t.get("status") in ("completed", "failed", "cancelled"):
            return t
        time.sleep(0.25)
    raise TimeoutError("run did not finish")


def test_real_turn_emits_ordered_segments(client, seg_provider):
    mid = _register(client, seg_provider)
    run = client.post("/api/conversations/chat", json={
        "message": "چه فایل‌هایی در ورک‌اسپیس داریم؟", "stream": False,
        "model_id": mid, "auto_model": False})
    assert run.status_code == 200, run.text
    run_id = run.json()["run_id"]
    task = _wait(client, run_id)
    assert task["status"] == "completed", task.get("error")

    r = client.get(f"/api/nextgen/turns/{run_id}/segments")
    assert r.status_code == 200
    segs = r.json()["segments"]
    kinds = [s["kind"] for s in segs]
    assert "tool_call" in kinds, kinds
    assert "tool_result" not in kinds  # a tool_call segment is completed in place

    tool_rows = [s for s in segs if s["kind"] == "tool_call"]
    assert tool_rows and tool_rows[0]["tool"] == "file_list"
    assert tool_rows[0]["status"] in ("ok", "error")
    assert tool_rows[0]["duration_ms"] >= 0

    # the model's own sentence before acting became a think segment (no invention)
    thinks = [s for s in segs if s["kind"] == "think"]
    assert thinks and "ورک‌اسپیس" in thinks[0]["title"] + thinks[0]["body"]

    assert kinds[-1] == "answer"
    seqs = [s["seq"] for s in segs]
    assert seqs == sorted(seqs) and seqs[0] == 1

    # replay from the database must match what was streamed
    again = client.get(f"/api/nextgen/turns/{run_id}/segments").json()["segments"]
    assert [(s["seq"], s["kind"], s["title"]) for s in again] == \
           [(s["seq"], s["kind"], s["title"]) for s in segs]

    # the trace is a side channel: the message body stays clean and the digest is compact
    conv = client.get(f"/api/conversations/{task['conversation_id']}").json()
    msg = [m for m in conv["messages"] if m["role"] == "assistant"][-1]
    assert "file_list" not in msg["content"]
    digest = (msg.get("metadata") or {}).get("segments") or []
    assert digest and all(set(d) >= {"seq", "kind", "status", "title"} for d in digest)
    assert all("body" not in d for d in digest)


def test_segments_endpoint_lists_conversation_trace(client):
    r = client.get("/api/nextgen/segments", params={"conversation_id": "no-such-conv"})
    assert r.status_code == 200 and r.json()["segments"] == []
    assert client.get("/api/nextgen/segments/stats").status_code == 200
