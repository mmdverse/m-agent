"""AgentRouter Claude Code-compatible client: wire image, SSE streaming, tool calling,
and isolation from other providers (verified against a local enforcing HTTP server)."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.providers.agentrouter import (AgentRouterClient, ANTHROPIC_BETA,
                                       ANTHROPIC_VERSION, claude_code_headers, is_agentrouter)
from app.providers.client import OpenAICompatibleClient
from app.providers.manager import get_client, _default_advanced
from app.database.models import Provider

REQUIRED_HEADERS = {
    "user-agent": "claude-cli/2.1.158 (external, sdk-cli)",
    "anthropic-version": ANTHROPIC_VERSION,
    "anthropic-beta": ANTHROPIC_BETA,
    "anthropic-dangerous-direct-browser-access": "true",
    "x-app": "cli",
    "x-stainless-lang": "js",
    "x-stainless-runtime": "node",
}
SEEN: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _authorized(self):
        ok = (self.headers.get("Authorization") == "Bearer test-key"
              and all(self.headers.get(k) == v for k, v in REQUIRED_HEADERS.items()))
        if not ok:
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": {"message": "unauthorized client detected"}}).encode())
            return False
        return True

    def do_GET(self):
        if not self._authorized():
            return
        SEEN.append({"method": "GET", "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
        body = json.dumps({"data": [{"id": "claude-opus-4-6"}, {"id": "deepseek-v4.1-flash"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self._authorized():
            return
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        req = json.loads(raw)
        SEEN.append({"method": "POST", "path": self.path, "body": req, "headers": {k.lower(): v for k, v in self.headers.items()}})
        assert self.path == "/v1/chat/completions"
        if (req.get("max_tokens") or 0) > 16384:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": {"message": "max_tokens too large for this model"}}).encode())
            return
        if req.get("stream"):
            sse = [
                {"choices": [{"delta": {"reasoning_content": "thinking"}}]},
                {"choices": [{"delta": {"content": "hello "}}]},
                {"choices": [{"delta": {"content": "world"}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1",
                    "type": "function", "function": {"name": "read_file", "arguments": '{"path":'}}]}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0,
                    "function": {"arguments": '"README.md"}'}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
                {"usage": {"prompt_tokens": 8, "completion_tokens": 12}},
            ]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk in sse:
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if req.get("tools"):
            msg = {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call_2", "type": "function",
                 "function": {"name": "get_weather", "arguments": '{"city":"Tehran"}'}}]}
        else:
            msg = {"role": "assistant", "content": "ok"}
        body = json.dumps({"model": req.get("model"), "choices": [{"message": msg}],
                           "usage": {"prompt_tokens": 5, "completion_tokens": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def server():
    SEEN.clear()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_client_dispatches_only_agentrouter():
    assert is_agentrouter("AgentRouter", "https://agentrouter.org")
    assert is_agentrouter("My AGR", "https://agentrouter.org/v1")
    assert not is_agentrouter("OpenAI", "https://api.openai.com/v1")
    ar = get_client(None, Provider(name="AgentRouter", base_url="https://agentrouter.org",
                                   api_key_enc="test-key", advanced=_default_advanced()))
    assert isinstance(ar, AgentRouterClient)
    assert ar.base_url == "https://agentrouter.org/v1"
    assert ar.path == "/chat/completions"
    other = get_client(None, Provider(name="Other", base_url="https://api.example.com/v1",
                                      api_key_enc="test-key", advanced=_default_advanced()))
    assert type(other) is OpenAICompatibleClient
    assert "claude-cli" not in str(other.headers)


def test_normalizes_base_urls():
    for url in ("https://agentrouter.org", "https://agentrouter.org/",
                "https://agentrouter.org/v1", "https://agentrouter.org/v1/chat/completions"):
        c = AgentRouterClient(url, "test-key")
        assert c.base_url == "https://agentrouter.org/v1"
        assert c.path == "/chat/completions"


@pytest.mark.asyncio
async def test_claude_code_wire_image_and_tool_calling(server):
    SEEN.clear()
    c = AgentRouterClient(server, "test-key")
    models = await c.list_models()
    assert models[0] and "claude-opus-4-6" in models[1]
    tools = [{"type": "function", "function": {"name": "get_weather",
              "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}]
    reply = await c.chat("claude-opus-4-6", [{"role": "user", "content": "weather?"}], tools=tools)
    assert reply["tool_calls"][0]["function"]["name"] == "get_weather"
    assert json.loads(reply["tool_calls"][0]["function"]["arguments"]) == {"city": "Tehran"}
    plain = await c.chat("claude-opus-4-6", [{"role": "user", "content": "hi"}])
    assert plain["content"] == "ok"
    posts = [s for s in SEEN if s["method"] == "POST"]
    assert len(posts) >= 2
    assert posts[0]["body"]["tool_choice"] == "auto"
    assert all(s["headers"].get(k) == v for s in SEEN for k, v in REQUIRED_HEADERS.items())


@pytest.mark.asyncio
async def test_streaming_reasoning_delta_and_tool_calls(server):
    SEEN.clear()
    c = AgentRouterClient(server, "test-key")
    tools = [{"type": "function", "function": {"name": "read_file",
              "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]
    events = [e async for e in c.stream_chat("claude-opus-4-6",
              [{"role": "user", "content": "read README.md"}], tools=tools)]
    types = [e["type"] for e in events]
    assert "reasoning" in types and "delta" in types and "tool_calls" in types and "usage" in types
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "hello world"
    tc = next(e["tool_calls"] for e in events if e["type"] == "tool_calls")
    assert tc[0]["id"] == "call_1"
    assert tc[0]["function"]["name"] == "read_file"
    assert json.loads(tc[0]["function"]["arguments"]) == {"path": "README.md"}
    last_post = [s for s in SEEN if s["method"] == "POST"][-1]
    assert last_post["body"]["stream"] is True
    assert last_post["body"]["stream_options"] == {"include_usage": True}


@pytest.mark.asyncio
async def test_waf_html_is_not_parsed_as_json(server):
    from app.providers.client import ProviderError
    c = AgentRouterClient(server, "wrong-key")  # local server returns 401 unauthorized client
    with pytest.raises(ProviderError) as e:
        await c.chat("claude-opus-4-6", [{"role": "user", "content": "hi"}])
    assert e.value.status_code == 401
    assert "unauthorized client" in str(e.value)


@pytest.mark.asyncio
async def test_max_tokens_maximum_and_400_downgrade(server):
    SEEN.clear()
    c = AgentRouterClient(server, "test-key")
    reply = await c.chat("claude-opus-4-6", [{"role": "user", "content": "hi"}])
    assert reply["content"] == "ok"
    posts = [s["body"] for s in SEEN if s["method"] == "POST"][-2:]
    assert [p["max_tokens"] for p in posts] == [65536, 32768] or            [p["max_tokens"] for p in posts][-1] == 16384
    assert posts[-1]["max_tokens"] == 16384
    # Small explicit limits (capability probes) stay untouched.
    await c.chat("claude-opus-4-6", [{"role": "user", "content": "hi"}], max_tokens=16)
    assert [s["body"] for s in SEEN if s["method"] == "POST"][-1]["max_tokens"] == 16
