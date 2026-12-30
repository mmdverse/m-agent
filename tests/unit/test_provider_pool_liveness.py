"""Provider connection pool + stream liveness contract (plan V2 A1'/A1'').

Guarantees under test:
  * ONE pooled connection per (base_url, key) — no fresh client per request
  * streaming liveness = IDLE guard: absolute silence dies fast, but an answer
    that keeps streaming tokens is NEVER cut off by wall-clock time
  * non-streaming calls have NO read timeout (a slow whole-answer is legitimate)
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.providers.client import OpenAICompatibleClient, _POOLS


class _ScriptedHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _read_body(self):
        n = int(self.headers.get("content-length", "0") or 0)
        if n:
            self.rfile.read(n)

    def _sse_headers(self):
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()

    def do_POST(self):
        self._read_body()
        mode = self.server.mode
        try:
            if mode == "slow_json":
                time.sleep(0.6)  # longer than the stream idle guard
                body = json.dumps({"choices": [{"message": {"content": "slow but legit"},
                                                "finish_reason": "stop"}]}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._sse_headers()
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": "hi"}}]}).encode()
                             + b"\r\n\r\n")
            self.wfile.flush()
            if mode == "silent":
                time.sleep(30)  # absolute silence afterwards; client idle guard must fire
                return
            gap = self.server.chunk_gap
            for i in range(self.server.n_chunks):
                payload = json.dumps({"choices": [{"delta": {"content": f"tok{i} "}}]}).encode()
                self.wfile.write(b"data: " + payload + b"\r\n\r\n")
                self.wfile.flush()
                time.sleep(gap)
            self.wfile.write(b"data: [DONE]\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # client-side idle guard fired while we were silent — expected
        except Exception as e:
            print("HANDLER CRASH:", type(e).__name__, e)

    do_GET = do_POST  # /models discovery: same scripted behaviour


@pytest.fixture()
def sse_server():
    class Srv(ThreadingHTTPServer):
        daemon_threads = True
        mode = "sse"
        chunk_gap = 0.15
        n_chunks = 8

    srv = Srv(("127.0.0.1", 0), _ScriptedHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _client(srv, **adv) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(f"http://127.0.0.1:{srv.server_address[1]}/v1", "k",
                                  advanced={"retry_count": 0, **adv})


def _collect(client):
    out = []

    async def run():
        async for chunk in client.stream_chat("m", [{"role": "user", "content": "hi"}]):
            out.append(chunk)

    t0 = time.perf_counter()
    asyncio.run(run())
    return out, time.perf_counter() - t0


def test_pool_is_reused_and_never_closed_per_call(sse_server):
    url = f"http://127.0.0.1:{sse_server.server_address[1]}/v1"
    key = (url, "k")
    _POOLS.pop(key, None)
    sse_server.mode = "slow_json"
    c = _client(sse_server)
    r1 = asyncio.run(c.chat("m", [{"role": "user", "content": "hi"}]))
    r2 = asyncio.run(c.chat("m", [{"role": "user", "content": "hi again"}]))
    assert r1["content"] == "slow but legit" and r2["content"] == "slow but legit"
    entry = _POOLS.get(key)
    assert entry is not None and not entry[1].is_closed, "pooled client must stay open after calls"


def test_absolute_silence_dies_fast(sse_server):
    sse_server.mode = "silent"
    c = _client(sse_server, stream_idle_timeout=0.4)
    t0 = time.perf_counter()
    with pytest.raises(Exception) as ei:
        _collect(c)
    elapsed = time.perf_counter() - t0
    # idle 0.4s + retry sleep margin: a dead stream surfaces in seconds, not minutes
    assert elapsed < 6, f"silent stream took {elapsed:.1f}s to surface"
    msg = str(ei.value)
    assert "Network error" in msg or "ReadTimeout" in msg or "timed out" in msg.lower()


def test_live_stream_is_never_cut_by_wall_clock(sse_server):
    # 8 chunks, 0.15s apart ≈ 1.2s TOTAL with idle 0.3s: any total-duration cap
    # would kill this mid-answer; the idle guard must not.
    sse_server.mode = "sse"
    sse_server.chunk_gap = 0.15
    sse_server.n_chunks = 8
    c = _client(sse_server, stream_idle_timeout=0.3)
    out, elapsed = _collect(c)
    deltas = "".join(x.get("content") or "" for x in out if x.get("type") == "delta")
    assert "tok7" in deltas, deltas
    assert elapsed >= 0.9, f"stream finished suspiciously fast: {elapsed:.2f}s"


def test_nonstream_has_no_read_timeout_cap(sse_server):
    # Whole answer takes 0.6s (> the 0.3s stream idle guard): non-streaming must
    # NOT be capped by the streaming idle timeout — no total-duration limit.
    sse_server.mode = "slow_json"
    c = _client(sse_server, stream_idle_timeout=0.3)
    r = asyncio.run(c.chat("m", [{"role": "user", "content": "hi"}]))
    assert r["content"] == "slow but legit"
