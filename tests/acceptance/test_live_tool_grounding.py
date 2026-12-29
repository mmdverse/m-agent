"""Deep audit regression: real tools must execute and never be echoed as raw JSON.

Covers the screenshot failures:
  * "Live market price: {'asset': 'Bitcoin', ...}" rendered as assistant answer
  * BabyDoge / Doge price questions silently answered with Bitcoin data
  * policy-engine fallback downgrading to raw mode (disabling every tool)
  * 143-tool catalogs and prose tool calls that were never executed
  * residual default timeouts on probes, planner, ladder and tool handlers
"""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytestmark = pytest.mark.acceptance
from fastapi.testclient import TestClient

from app.core import config
from app.internet import prices
from app.policy import turn as policy_turn
from app.runtime import answer, tool_selection
from app.toolcall.models import ToolCallMode
from app.toolcall.parser import parse_tool_calls
from tests.acceptance.test_latency_budget_ladder import _register, _wait

SCREENSHOT_DUMP = (
    "Live market price: {'asset': 'Bitcoin', 'symbol': 'BTC', 'price': 49967.0, "
    "'currency': 'USD', 'source': 'CoinGecko', 'url': "
    "'https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd'}"
)


class _ScriptedCompletionServer:
    """Local OpenAI-compatible server whose responder can return text or tool_calls."""

    def __init__(self, responder):
        outer = self
        self.responder = responder
        self.calls: list[dict] = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                self._json({"object": "list", "data": [{"id": "audit-test"}]})

            def do_POST(self):
                n = int(self.headers.get("content-length", "0"))
                body = json.loads(self.rfile.read(n).decode("utf8"))
                outer.calls.append(body)
                msg = outer.responder(body)
                self._json({
                    "id": "c1", "object": "chat.completion", "model": "audit-test",
                    "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                })

            def _json(self, obj):
                b = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def test_raw_tool_dump_is_never_a_human_answer():
    assert answer.looks_like_raw_output(SCREENSHOT_DUMP) is True
    assert answer.looks_like_raw_output('{"status":"completed","output":{"price":1}}') is True
    assert answer.looks_like_raw_output("### Live market price\n{'asset': 'Bitcoin'}") is True
    assert answer.looks_like_raw_output('{"answer": "Dogecoin: 0.049 USD"}') is False
    assert answer.looks_like_raw_output("قیمت دوج کوین ۰٫۰۴۹ دلار است.") is False


def test_human_evidence_and_summary_ground_real_results():
    steps = [
        {"status": "completed", "title": "Live market price", "tool_name": "market_price",
         "output": {"status": "completed", "output": {
             "asset": "Dogecoin", "symbol": "DOGE", "price": 0.04919425,
             "currency": "USD", "source": "CoinGecko", "url": "https://api.coingecko.com/..."}}},
        {"status": "completed", "title": "Synthesize verified answer", "tool_name": None,
         "content": SCREENSHOT_DUMP},
    ]
    ev = answer.human_evidence(steps)
    assert "Dogecoin: 0.04919425 USD (CoinGecko)" in ev
    assert "{'asset'" not in ev
    summary = answer.summarize_results(steps, "قیمت بیتی دوج")
    assert summary == "Dogecoin: 0.04919425 USD (CoinGecko)"
    assert "Live market price:" not in summary and "{'asset'" not in summary


def test_price_intent_extracts_requested_asset_not_bitcoin():
    from app.agent.planner import _extract_asset, _is_price_query
    assert _is_price_query("قیمت میمگ ببی دوج چقدره")
    assert _extract_asset("قیمت بیت کوین به دلار") == "بیت کوین"
    assert _extract_asset("قیمت بیتی دوج چقدره؟") == "بیتی دوج"
    assert _extract_asset("What is the price of BTC?") == "btc"
    assert "بیت" not in prices.ASSETS.get("ببی دوج", ("",))[0]


@pytest.mark.asyncio
async def test_market_price_resolves_unknown_coin_and_never_defaults_to_btc(monkeypatch):
    seen = []

    async def fake_fetch(url, **kw):
        seen.append(url)
        if "/search" in url:
            return {"status_code": 200, "text": json.dumps(
                {"coins": [{"id": "babydoge-coin", "name": "BabyDoge", "symbol": "babydoge"}]})}
        if "babydoge-coin" in url:
            return {"status_code": 200, "text": json.dumps(
                {"babydoge-coin": {"usd": 0.000000012, "last_updated_at": 1766600000}})}
        return {"status_code": 404, "text": "{}"}

    monkeypatch.setattr(prices.gateway, "fetch", fake_fetch)
    out = await prices.market_price("میمگ ببی دوج", "usd")
    assert out["price"] == 0.000000012 and out["source"] == "CoinGecko"
    assert out["asset"] == "BabyDoge" and "babydoge-coin" in out["url"]
    assert "bitcoin" not in " ".join(seen)

    async def fail_fetch(url, **kw):
        return {"status_code": 404, "text": "{}"}

    monkeypatch.setattr(prices.gateway, "fetch", fail_fetch)
    with pytest.raises(RuntimeError, match="could not resolve asset"):
        await prices.market_price("unknown-xyz-coin", "usd")


def test_tool_catalog_is_curated_and_prose_calls_execute():
    from app.tools.registry import registry
    all_ids = {t["id"] for t in registry.list()}
    ids = tool_selection.select_tool_ids(["*"], "terminal_execute اجرا کن")
    assert len(ids) <= 24 and len(ids) < len(all_ids)
    assert "terminal_execute" in ids
    assert "audio_transcribe" not in ids
    # curation is intent-driven: a price question must reach market_price
    assert "market_price" in tool_selection.select_tool_ids(["*"], "قیمت بیت‌کوین امروز چقدر است؟")

    prose = "Executing: terminal_execute {'command': 'echo REAL'}"
    calls, _ = parse_tool_calls(prose, ToolCallMode.TEXT_JSON)
    assert len(calls) == 1 and calls[0].name == "terminal_execute"
    assert calls[0].arguments == {"command": "echo REAL"}
    calls, _ = parse_tool_calls(SCREENSHOT_DUMP, ToolCallMode.TEXT_JSON)
    assert calls == []  # a tool-result dump is NOT a tool invocation


def test_policy_fallback_keeps_executor_capability(monkeypatch):
    monkeypatch.setattr(policy_turn, "load_workspace_policy", lambda: {
        "enabled": True, "mode": "executor", "workspace_raw": False,
        "layers": [{"id": "broken", "version": "1", "scope": "invalid_scope"}],
    })
    rec = asyncio.run(policy_turn.pre_call(run_id="r-fb", message="echo hi"))
    assert rec["fallback_raw"] is True
    assert rec["mode"] == "executor"
    assert rec["execution_capability"] == "executor"


def test_policy_limits_declare_no_wall_clock_limit():
    d = json.loads((config.CONFIG_DIR / "policy.json").read_text())
    for layer in d.get("layers", []):
        assert (layer.get("limits") or {}).get("wall_clock_s", 0) == 0
    from app.policy import bridge
    c = bridge.compile_prompt(d["layers"], "hello")
    assert "wall_clock_s=0" in c["systemPrompt"]


def test_end_to_end_raw_dump_provider_returns_grounded_answer(client, monkeypatch):
    """Exact screenshot failure now returns a real, verified human value."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)

    def responder(body):
        msgs = body.get("messages") or []
        # Prove a real tool result exists in evidence, without letting the model echo it.
        return {"role": "assistant", "content": SCREENSHOT_DUMP}

    srv = _ScriptedCompletionServer(responder)
    try:
        mid, _ = _register(client, srv.url, model_id="audit-test")
        run = client.post("/api/conversations/chat", json={
            "message": "قیمت بیتی دوج چقدره؟", "model_id": mid, "auto_model": False}).json()
        task = _wait(client, run["run_id"])
        assert task["status"] == "completed", task.get("error")
        res = task["result"]
        assert "{'asset'" not in res and "Live market price:" not in res
        assert "49967" not in res and "Bitcoin" not in res
        assert "Dogecoin" in res and "USD" in res and "CoinGecko" in res
    finally:
        srv.close()


def test_end_to_end_prose_tool_call_executes_real_terminal(client, monkeypatch):
    """A model without native tools emits prose tool JSON -> real command executes."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)

    def responder(body):
        msgs = body.get("messages") or []
        user = "\n".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
        if "Canonical tool results" in user or "PROSE_TERMINAL_OK" in user:
            return {"role": "assistant", "content": "دستور اجرا شد و PROSE_TERMINAL_OK چاپ شد."}
        return {"role": "assistant",
                "content": "Executing: terminal_execute {'command': 'echo PROSE_TERMINAL_OK'}"}

    srv = _ScriptedCompletionServer(responder)
    try:
        mid, _ = _register(client, srv.url, model_id="audit-test")
        run = client.post("/api/conversations/chat", json={
            "message": "terminal_execute اجرا کن", "model_id": mid, "auto_model": False}).json()
        task = _wait(client, run["run_id"])
        assert task["status"] == "completed", task.get("error")
        assert "PROSE_TERMINAL_OK" in task["result"]
        assert "Executing: terminal_execute" not in task["result"]
    finally:
        srv.close()


def test_no_residual_default_tool_or_probe_timeouts():
    import inspect
    from app.agent import executor, orchestrator, planner
    assert "_probe_timeout = 0.0" in inspect.getsource(executor)
    assert "timeout_s=0.0" in inspect.getsource(orchestrator)
    assert "budget_s=0.0" in inspect.getsource(orchestrator)
    assert "timeout_s: float = 0.0" in inspect.getsource(planner)
    import app.tools.registry as regmod
    src = inspect.getsource(regmod)
    assert 'a.get("timeout", 30)' not in src
    assert 'a.get("timeout", 300)' not in src
