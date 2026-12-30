"""Provider client latency behaviour: parallel connection test, no timeout retry amplification."""
from __future__ import annotations
import json, time, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.providers.client import OpenAICompatibleClient, ProviderError


class _Handler(BaseHTTPRequestHandler):
    model_delay = 0.30
    chat_delay = 0.60
    attempts = 0

    def log_message(self, *_a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.endswith("/models"):
            time.sleep(self.model_delay)
            return self._send({"object": "list", "data": [{"id": "slow-model"}]})
        self._send({"error": "not found"}, 404)

    def do_POST(self):
        if self.path.endswith("/chat/completions"):
            type(self).attempts += 1
            time.sleep(self.chat_delay)
            return self._send({"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
        self._send({"error": "not found"}, 404)


@pytest.fixture
def slow_server():
    class H(_Handler):
        pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv, H
    finally:
        srv.shutdown()
        srv.server_close()


def test_connection_runs_discovery_and_chat_concurrently(slow_server):
    srv, H = slow_server
    H.model_delay, H.chat_delay = 0.30, 0.60
    c = OpenAICompatibleClient(f"http://127.0.0.1:{srv.server_port}/v1", "k")
    t0 = time.perf_counter()
    import asyncio
    r = asyncio.run(c.test_connection("slow-model"))
    dt = time.perf_counter() - t0
    assert r["healthy"] is True
    assert r["sample"] == "ok"
    # Serial would be >= 0.90s; parallel is bounded by the slow leg (~0.60s).
    assert dt < 0.85, f"expected parallel discovery+chat, took {dt:.2f}s"


def test_timeout_is_not_retried(slow_server):
    srv, H = slow_server
    H.model_delay, H.chat_delay, H.attempts = 0.0, 0.60, 0
    c = OpenAICompatibleClient(f"http://127.0.0.1:{srv.server_port}/v1", "k",
                               advanced={"retry_count": 3, "timeout": 0.15})
    import asyncio
    t0 = time.perf_counter()
    with pytest.raises(ProviderError) as exc:
        asyncio.run(c.chat("slow-model", [{"role": "user", "content": "hi"}]))
    dt = time.perf_counter() - t0
    assert "ReadTimeout" in str(exc.value)
    assert H.attempts == 1, f"timeout should not be retried, got {H.attempts} attempts"
    assert dt < 0.45, f"retry amplification: took {dt:.2f}s"
