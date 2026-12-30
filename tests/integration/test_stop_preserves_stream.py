"""Stopping a run must never erase what already streamed into the chat.

Real HTTP provider (no monkeypatched product code) streams slowly; the run is
stopped mid-stream; whatever the user had already seen must survive as a real,
persisted assistant message — not vanish with the live card.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

FULL_TEXT = [
    "**فوتسال** یکی از پرطرفدارترین ورزش‌های سالنی است.",
    "تاریخچه‌ی این ورزش به دهه‌ی ۱۹۳۰ بازمی‌گردد.",
    "نخستین جام جهانی فوتسال سال ۱۹۸۲ برگزار شد.",
    "ایران یکی از قدرت‌های آسیایی این رشته است.",
    "جمع‌بندی: فوتسال مسیری سریع تا جهانی‌شدن بوده است.",
]


class _StreamHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    chunks_sent = 0  # shared with the test: how much actually left the provider

    def log_message(self, *_args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list",
                           "data": [{"id": "mock-stream-stop"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(n).decode("utf8"))
        # Non-stream calls (planner, tool-mode probe) get a plain completion —
        # only a real streaming request gets the paced SSE reply.
        if not payload.get("stream"):
            user = " ".join(str(m.get("content") or "") for m in payload.get("messages", [])
                            if m.get("role") == "user")
            if "utce_probe" in user:
                # pass the capability probe in NATIVE mode so the real turn streams
                message = {"role": "assistant", "content": "",
                           "tool_calls": [{"id": "call_p1", "type": "function",
                                           "function": {"name": "utce_probe",
                                                        "arguments": json.dumps({"value": 7})}}]}
            else:
                message = {"role": "assistant",
                           "content": "".join(p + "\n\n" for p in FULL_TEXT)}
            body = json.dumps({
                "id": "s1", "object": "chat.completion", "model": "mock-stream-stop",
                "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 90, "total_tokens": 120},
            }).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        try:
            self._stream_reply()
        except (BrokenPipeError, ConnectionResetError):
            pass  # client cancelled the stream — that is the point of this test

    def _stream_reply(self):
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()

        def w(payload: str):
            chunk = payload.encode("utf8")
            self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.flush()

        first = {"id": "s1", "object": "chat.completion.chunk", "model": "mock-stream-stop",
                 "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]}
        w(f"data: {json.dumps(first)}\n\n")
        for piece in FULL_TEXT:
            time.sleep(0.35)
            ch = {"id": "s1", "object": "chat.completion.chunk", "model": "mock-stream-stop",
                  "choices": [{"index": 0, "delta": {"content": piece + "\n\n"},
                               "finish_reason": None}]}
            type(self).chunks_sent += 1
            w(f"data: {json.dumps(ch, ensure_ascii=False)}\n\n")
        end = {"id": "s1", "object": "chat.completion.chunk", "model": "mock-stream-stop",
               "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        w(f"data: {json.dumps(end)}\n\n")
        w("data: [DONE]\n\n")
        self.wfile.write(b"0\r\n\r\n")


@pytest.fixture()
def stream_provider():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _StreamHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()
    srv.server_close()


def _register(client, url: str) -> str:
    r = client.post("/api/providers", json={
        "name": f"Stop Preserve {uuid.uuid4().hex[:6]}", "base_url": url,
        "api_key": "sk-stop-local", "model_id": "mock-stream-stop",
        "display_name": "Stop Preserve Mock"})
    assert r.status_code == 200, r.text
    mid = r.json()["models"][0]["id"]
    # native tool-calling mode is what streams token-by-token (the cancel window)
    client.patch(f"/api/models/{mid}", json={"is_default": True,
                                             "capabilities": {"tool_calling": True,
                                                              "context_length": 32000}})
    return mid


def test_stop_mid_stream_keeps_streamed_content(client, stream_provider):
    mid = _register(client, stream_provider)
    run = client.post("/api/conversations/chat", json={
        "message": "یک گزارش درباره فوتسال بنویس", "stream": True,
        "model_id": mid, "auto_model": False})
    assert run.status_code == 200, run.text
    run_id = run.json()["run_id"]

    # wait until the provider has actually streamed several chunks (deterministic —
    # planning takes a while, so a blind sleep would stop before any token arrived)
    deadline = time.time() + 25
    while time.time() < deadline:
        if _StreamHandler.chunks_sent >= 3:
            time.sleep(0.3)  # let the client-side counter absorb the in-flight chunks
            break
        time.sleep(0.1)
    else:
        raise AssertionError("provider never streamed")

    r = client.post(f"/api/tasks/{run_id}/stop")
    assert r.status_code == 200, r.text
    t0 = time.time()
    while time.time() - t0 < 30:
        t = client.get(f"/api/tasks/{run_id}").json()
        if t.get("status") in ("cancelled", "completed", "failed"):
            break
        time.sleep(0.2)
    assert t["status"] == "cancelled", t

    # the streamed prefix was kept — on the task AND as a real chat message
    partial = str(t.get("result") or "").strip()
    assert partial, "cancelled run lost the streamed content (task.result)"
    conv = client.get(f"/api/conversations/{t['conversation_id']}").json()
    rows = [m for m in conv["messages"] if m["role"] == "assistant" and m.get("run_id") == run_id]
    assert rows, "cancelled run left no assistant message in the conversation"
    body = rows[-1]["content"]
    assert body.strip() == partial, "persisted message and task.result disagree"
    meta = rows[-1].get("metadata") or {}
    assert meta.get("cancelled") is True and meta.get("partial") is True

    # it is a real prefix of what the provider was sending — preserved, not invented
    joined = "".join(p + "\n\n" for p in FULL_TEXT)
    assert joined.startswith(partial), "kept content is not the streamed prefix"
