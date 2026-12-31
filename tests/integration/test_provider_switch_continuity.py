"""Provider switch mid-conversation must be seamless AND bounded.

Contract under test (user-facing guarantee):
  * when provider A dies with quota/credit exhaustion, the turn continues on the
    next live provider automatically (auto mode)
  * the replacement provider receives a BOUNDED context — rolling summary + a
    recent tail + pointers — NEVER the full verbatim history of 1000 messages
  * the exhaustion is recorded in the ledger so later turns route around A
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core import config

DEEP_MARKER = "DEEP-" + uuid.uuid4().hex[:12] + " قدمی بسیار قدیمی در تاریخ مکالمه"
RECENT_MARKER = "RECENT-" + uuid.uuid4().hex[:12] + " آخرین نکته‌ی مهم قبل از سوییچ"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    bodies: list[dict] = []       # request payloads provider B actually received
    call_count = 0

    def log_message(self, *_args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "mock-continuity"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(n).decode("utf8"))
        type(self).call_count += 1
        user = " ".join(str(m.get("content") or "") for m in payload.get("messages", [])
                        if m.get("role") == "user")
        if "utce_probe" in user:
            message = {"role": "assistant", "content": "",
                       "tool_calls": [{"id": "c1", "type": "function",
                                       "function": {"name": "utce_probe",
                                                    "arguments": json.dumps({"value": 7})}}]}
            body = json.dumps({"id": "c", "object": "chat.completion", "model": "mock-continuity",
                               "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                               "usage": {}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        type(self).bodies.append(payload)
        # this provider is ALWAYS out of quota for real turns: the trigger to switch
        err = json.dumps({"error": {"message": "quota exceeded: usage limit reached for this plan",
                                    "type": "insufficient_quota"}})
        body = err.encode()
        self.send_response(429)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def exhausted_provider():
    _Handler.bodies = []
    _Handler.call_count = 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()
    srv.server_close()


class _AliveHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    bodies: list[dict] = []

    def log_message(self, *_args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "mock-continuity-b"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(n).decode("utf8"))
        user = " ".join(str(m.get("content") or "") for m in payload.get("messages", [])
                        if m.get("role") == "user")
        if "utce_probe" in user:
            message = {"role": "assistant", "content": "",
                       "tool_calls": [{"id": "c1", "type": "function",
                                       "function": {"name": "utce_probe",
                                                    "arguments": json.dumps({"value": 7})}}]}
        else:
            type(self).bodies.append(payload)
            message = {"role": "assistant", "content": "ادامه روی پروایدر زنده با خلاصه‌ی مکالمه."}
        body = json.dumps({"id": "c", "object": "chat.completion", "model": "mock-continuity-b",
                           "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                           "usage": {"prompt_tokens": 30, "completion_tokens": 10,
                                     "total_tokens": 40}}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def alive_provider():
    _AliveHandler.bodies = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _AliveHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()
    srv.server_close()


def _register(client, url: str, name: str, model_id: str) -> str:
    r = client.post("/api/providers", json={
        "name": name, "base_url": url, "api_key": "sk-cont", "model_id": model_id,
        "display_name": name})
    assert r.status_code == 200, r.text
    mid = r.json()["models"][0]["id"]
    client.patch(f"/api/models/{mid}", json={"is_default": True,
                                             "capabilities": {"tool_calling": True,
                                                              "context_length": 32000}})
    return mid


def _wait(client, run_id: str, timeout: float = 60) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        t = client.get(f"/api/tasks/{run_id}").json()
        if t.get("status") in ("completed", "failed", "cancelled"):
            return t
        time.sleep(0.2)
    raise TimeoutError("run did not finish")


def test_switch_mid_conversation_is_auto_and_bounded(client, exhausted_provider, alive_provider):
    from app.nextgen.eventlog import EventLog
    from app.nextgen.workers import get_workers
    # Background workers (summary jobs left pending by earlier tests) make their own
    # provider calls and would race this scenario; pause them for determinism.
    _workers = get_workers(str(config.DB_PATH))
    _workers.stop()
    try:
        _run_scenario(client, exhausted_provider, alive_provider)
    finally:
        _workers.start()


def _run_scenario(client, exhausted_provider, alive_provider):
    from app.nextgen.eventlog import EventLog
    log = EventLog(str(config.DB_PATH))
    conv_id = "cont" + uuid.uuid4().hex[:12]
    for i in range(1000):
        deep = DEEP_MARKER if i == 5 else (RECENT_MARKER if i == 998 else f"پیام شماره {i}")
        log.append(conversation_id=conv_id, event_type="user_message", role="user", content=deep)
        log.append(conversation_id=conv_id, event_type="assistant_message", role="assistant",
                   content=f"پاسخ {i}")

    mid_a = _register(client, exhausted_provider, "Continuity A", "mock-continuity")
    mid_b = _register(client, alive_provider, "Continuity B", "mock-continuity-b")
    # make A the top-scored candidate so the switch path is really exercised.
    # The session DB may already hold live models from earlier tests (shared
    # mock provider, with real latency/health data); disable them so ONLY
    # A and B are candidates — deterministic: A is tried first, hits its 429,
    # and the turn must continue on B via the route-around path.
    for m in client.get("/api/models").json()["models"]:
        if m["id"] not in (mid_a, mid_b):
            client.patch(f"/api/models/{m['id']}", json={"enabled": False})
    client.patch(f"/api/models/{mid_a}", json={"priority": 90})

    run = client.post("/api/conversations/chat", json={
        "message": "ادامه بده؛ وضعیت را از تاریخ بگیر", "stream": False,
        "model_id": "auto", "auto_model": True, "conversation_id": conv_id})
    assert run.status_code == 200, run.text
    run_id = run.json()["run_id"]
    task = _wait(client, run_id)

    # 1) the turn SUCCEEDED on the live provider — no dead end for the user
    assert task["status"] == "completed", task.get("error")
    # model_used is an internal row id; the API exposes the selected model separately
    assert str(task.get("selected_model") or "") != "", task.get("selected_model")

    # 2) the switch is transparent: the reason names the quota exhaustion
    assert "uota" in (task.get("fallback_reason") or "") or "imit" in (task.get("fallback_reason") or ""), \
        task.get("fallback_reason")

    # 3) provider A got ledgered for the cooldown
    from app.providers import limits
    provs = {p["name"]: p["id"] for p in client.get("/api/providers").json()["providers"]}
    assert limits.is_limited(provs["Continuity A"]), "exhausted provider was not ledgered"
    limits.clear(provs["Continuity A"])  # test hygiene

    # 4) BOUNDED payload: B never receives the 1000-message verbatim history
    assert _AliveHandler.bodies, "live provider received no turn payload"
    total_bytes = sum(len(json.dumps(b, ensure_ascii=False).encode()) for b in _AliveHandler.bodies)
    assert total_bytes < 60_000, f"unbounded payload to new provider: {total_bytes} bytes"

    # 5) continuity CONTENT: recent tail present; a generic old row is NOT (no verbatim
    # dump). One deep marker MAY legitimately appear via the relevance-retrieval block —
    # that is a bounded pointer-fetch, not history re-send.
    joined = json.dumps(_AliveHandler.bodies, ensure_ascii=False)
    assert RECENT_MARKER in joined, "recent tail missing from the new provider's context"
    assert "پیام شماره 400" not in joined, "verbatim old history was dumped to the new provider"
    assert total_bytes < 60_000 and total_bytes > 0


def test_pinned_limit_stops_the_run_then_next_message_continues(client, exhausted_provider, alive_provider):
    """PINNED mode + quota/limit (user decision, 2026-12-31):

      * the task STOPS where it progressed (cancelled, completed steps kept,
        streamed text kept) — no knocking again, no repair storm
      * the ledger marks the closed provider (5-minute cooldown — per-minute
        limits are the norm; a real success clears it earlier)
      * the NEXT message (Auto) continues from that point: bounded
        summary + recent tail, never the verbatim history
    """
    from app.nextgen.eventlog import EventLog
    from app.nextgen.workers import get_workers
    _workers = get_workers(str(config.DB_PATH))
    _workers.stop()
    try:
        _pinned_stop_scenario(client, exhausted_provider, alive_provider)
    finally:
        _workers.start()


def _pinned_stop_scenario(client, exhausted_provider, alive_provider):
    from app.providers import limits
    from app.nextgen.eventlog import EventLog
    log = EventLog(str(config.DB_PATH))
    conv_id = "pstop" + uuid.uuid4().hex[:12]
    for i in range(300):
        deep = (DEEP_MARKER if i == 3 else (RECENT_MARKER if i == 298 else f"پیام شماره {i}"))
        log.append(conversation_id=conv_id, event_type="user_message", role="user", content=deep)
        log.append(conversation_id=conv_id, event_type="assistant_message", role="assistant",
                   content=f"پاسخ {i}")

    mid_a = _register(client, exhausted_provider, "PinnedStop A", "mock-pinned-a")
    mid_b = _register(client, alive_provider, "PinnedStop B", "mock-pinned-b")
    for m in client.get("/api/models").json()["models"]:
        if m["id"] not in (mid_a, mid_b):
            client.patch(f"/api/models/{m['id']}", json={"enabled": False})

    # ---- phase 1: pinned on A → the run must STOP cleanly -------------------
    run = client.post("/api/conversations/chat", json={
        "message": "ادامه بده؛ وضعیت را از تاریخ بگیر", "stream": False,
        "model_id": mid_a, "auto_model": False, "conversation_id": conv_id})
    assert run.status_code == 200, run.text
    task = _wait(client, run.json()["run_id"])

    assert task["status"] == "cancelled", \
        f"pinned limit must stop the run, got {task['status']} ({task.get('error')})"
    assert "uota" in (task.get("error") or "") or "imit" in (task.get("error") or ""), task.get("error")
    assert "Switch the provider" in (task.get("error") or ""), task.get("error")
    assert "uota" in (task.get("fallback_reason") or "") or "imit" in (task.get("fallback_reason") or ""), \
        task.get("fallback_reason")
    provs = {p["name"]: p["id"] for p in client.get("/api/providers").json()["providers"]}
    assert limits.is_limited(provs["PinnedStop A"]), "exhausted pinned provider was not ledgered"
    assert _AliveHandler.bodies == [], "live provider must NOT be called in pinned mode"

    # ---- phase 2: the user switches to Auto and sends the next message ------
    _AliveHandler.bodies = []
    run2 = client.post("/api/conversations/chat", json={
        "message": "خیلی خب، ادامه بده", "stream": False,
        "model_id": "auto", "auto_model": True, "conversation_id": conv_id})
    assert run2.status_code == 200, run2.text
    task2 = _wait(client, run2.json()["run_id"])

    assert task2["status"] == "completed", task2.get("error")
    assert str(task2.get("selected_model") or "") not in ("", mid_a), task2.get("selected_model")
    # A is ledgered (5-minute window) → the router routes around it to B
    total_bytes = sum(len(json.dumps(b, ensure_ascii=False).encode()) for b in _AliveHandler.bodies)
    assert total_bytes > 0, "the continuation turn never reached the live provider"
    assert total_bytes < 60_000, f"unbounded continuation payload: {total_bytes} bytes"
    joined = json.dumps(_AliveHandler.bodies, ensure_ascii=False)
    assert RECENT_MARKER in joined, "continuation lost the recent tail"
    assert "پیام شماره 150" not in joined, "continuation dumped verbatim old history"

    limits.clear(provs["PinnedStop A"])  # test hygiene
