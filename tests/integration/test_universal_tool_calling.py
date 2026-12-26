"""End-to-end: real chat turn with native and non-native tool-calling providers, no agent changes."""
from __future__ import annotations
import json, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest


class _UniversalHandler(BaseHTTPRequestHandler):
    seen: list[dict] = []
    style = "structured"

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
        self._send({"object": "list", "data": [{"id": "utce-e2e"}]})

    def do_POST(self):
        n = int(self.headers.get("content-length", "0"))
        req = json.loads(self.rfile.read(n).decode("utf8"))
        _UniversalHandler.seen.append(req)
        msgs = req.get("messages") or []
        user = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
        has_results = "Canonical tool results:" in user or any(m.get("role") == "tool" for m in msgs)
        if _UniversalHandler.style == "structured" and req.get("tools"):
            self._send({"error": {"message": "native tools are not supported"}}, 400)
            return
        if _UniversalHandler.style == "native":
            if not has_results:
                tc = [{"id": "native-1", "type": "function",
                       "function": {"name": "system_health", "arguments": "{}"}}]
                self._send({"id": "c", "object": "chat.completion", "model": "utce-e2e",
                            "choices": [{"index": 0, "message": {"role": "assistant", "content": "",
                                                                  "tool_calls": tc},
                                         "finish_reason": "tool_calls"}], "usage": {}})
            else:
                self._send({"id": "c", "object": "chat.completion", "model": "utce-e2e",
                            "choices": [{"index": 0, "message": {"role": "assistant",
                                                                  "content": "NATIVE_TOOL_OK"},
                                         "finish_reason": "stop"}], "usage": {}})
            return
        if "utce_probe" in user:
            content = '{"tool_calls":[{"name":"utce_probe","arguments":{"value":7}}]}'
        elif not has_results:
            content = '{"tool_calls":[{"name":"system_health","arguments":{}}]}'
        else:
            content = '{"answer":"STRUCTURED_TOOL_OK"}'
        self._send({"id": "c", "object": "chat.completion", "model": "utce-e2e",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                 "finish_reason": "stop"}], "usage": {}})


@pytest.fixture
def universal_servers():
    _UniversalHandler.seen = []
    _UniversalHandler.style = "structured"
    srvs = []
    for _ in range(2):
        s = ThreadingHTTPServer(("127.0.0.1", 0), _UniversalHandler)
        t = threading.Thread(target=s.serve_forever, daemon=True)
        t.start()
        srvs.append(s)
    yield [f"http://127.0.0.1:{s.server_address[1]}/v1" for s in srvs]
    for s in srvs:
        s.shutdown()
        s.server_close()


def _register(client, url, name):
    r = client.post("/api/providers", json={
        "name": f"{name}-{uuid.uuid4().hex[:6]}", "base_url": url,
        "api_key": "sk-utce-e2e", "model_id": "utce-e2e", "display_name": name,
    })
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    mid = r.json()["models"][0]["id"]
    assert client.patch(f"/api/models/{mid}", json={"is_default": True}).status_code == 200
    return mid, pid


def test_non_native_provider_runs_full_tool_cycle_via_universal_engine(client, universal_servers):
    _UniversalHandler.seen = []
    _UniversalHandler.style = "structured"
    mid, pid = _register(client, universal_servers[0], "UTCE Structured")
    try:
        det = client.post("/api/tools/detect", json={"model_id": mid})
        assert det.status_code == 200, det.text
        assert det.json()["tool_call_mode"] == "structured_json"
        caps = client.get("/api/tools/capabilities").json()
        row = next(m for m in caps["models"] if m["model_id"] == mid)
        assert row["tool_call_mode"] == "structured_json"
        assert caps["engine"] == "universal"

        _UniversalHandler.seen = []
        chat = client.post("/api/conversations/chat", json={
            "message": "What is the system health status? Give a short answer.",
            "stream": False, "model_id": mid, "auto_model": False,
        })
        assert chat.status_code == 200, chat.text
        run_id = chat.json()["run_id"]
        for _ in range(120):
            task = client.get(f"/api/tasks/{run_id}").json()
            if task.get("status") in ("completed", "failed"):
                break
            time.sleep(0.1)
        assert task["status"] == "completed", task.get("error")
        assert "STRUCTURED_TOOL_OK" in (task.get("result") or "")
        non_probe = [r for r in _UniversalHandler.seen if "utce_probe" not in
                     " ".join(str(m.get("content") or "") for m in r.get("messages") or [])]
        assert all(not r.get("tools") for r in non_probe)
        assert any("UNIVERSAL TOOL CALLING PROTOCOL" in str(m.get("content") or "")
                   for r in _UniversalHandler.seen for m in r.get("messages") or [])
        assert any("Canonical tool results:" in str(m.get("content") or "")
                   for r in _UniversalHandler.seen for m in r.get("messages") or [])
    finally:
        client.delete(f"/api/providers/{pid}")


def test_swapping_to_native_provider_needs_no_agent_change(client, universal_servers):
    _UniversalHandler.seen = []
    _UniversalHandler.style = "native"
    mid, pid = _register(client, universal_servers[1], "UTCE Native")
    try:
        det = client.post("/api/tools/detect", json={"model_id": mid})
        assert det.json()["tool_call_mode"] == "native_openai"
        _UniversalHandler.seen = []
        chat = client.post("/api/conversations/chat", json={
            "message": "What is the system health status? Give a short answer.",
            "stream": False, "model_id": mid, "auto_model": False,
        })
        assert chat.status_code == 200
        run_id = chat.json()["run_id"]
        for _ in range(120):
            task = client.get(f"/api/tasks/{run_id}").json()
            if task.get("status") in ("completed", "failed"):
                break
            time.sleep(0.1)
        assert task["status"] == "completed", task.get("error")
        assert "NATIVE_TOOL_OK" in (task.get("result") or "")
        assert any(r.get("tools") for r in _UniversalHandler.seen)
        assert any(m.get("role") == "tool" for r in _UniversalHandler.seen for m in r.get("messages") or [])
    finally:
        client.delete(f"/api/providers/{pid}")
