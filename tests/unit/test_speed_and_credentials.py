"""Fast price path, cached tool-call mode, and chat credential passthrough."""
from __future__ import annotations
import json
from types import SimpleNamespace

from app.agent.executor import _infer_expansion_args
from app.agent.planner import _is_price_query, heuristic_plan
from app.core import config
from app.core.credentials import credentials
from app.internet import internet_gateway as gateway
from app.internet.prices import market_price
from app.toolcall.mode import cached_mode
from app.toolcall.models import ToolCallMode


def test_chat_credentials_reach_ssh_in_personal_mode(monkeypatch):
    monkeypatch.setattr(config, "PERSONAL_MODE", True)
    msg = "Connect via SSH to 192.168.1.50 username root password SuperSecret123 and report OS"
    run_id = "run-personal-cred"
    clean, bundle = credentials.extract(msg, run_id=run_id, conversation_id="chat-1")
    assert clean == msg  # personal mode keeps the user's text intact
    assert bundle.ssh_host == "192.168.1.50"
    assert bundle.ssh_username == "root"
    assert bundle.ssh_password == "SuperSecret123"

    summary = bundle.sanitized_summary()
    assert "SuperSecret123" not in json.dumps(summary)
    args = _infer_expansion_args("ssh_connect", {}, "", {"run_id": run_id}, msg)
    assert args["host"] == "192.168.1.50"
    assert args["username"] == "root"
    assert args["password_ref"] == "SuperSecret123"
    assert credentials.resolve(args["password_ref"]) == "SuperSecret123"

    # Follow-up turn in the same chat still sees the credentials.
    _, b2 = credentials.extract("Now connect and report its OS", run_id="run-personal-follow",
                                conversation_id="chat-1")
    assert b2.ssh_host == "192.168.1.50" and b2.ssh_password == "SuperSecret123"
    assert credentials.get("run-personal-follow", "chat-1").ssh_password == "SuperSecret123"
    credentials.purge(conversation_id="chat-1")
    assert credentials.get("run-personal-follow", "chat-1") is None


def test_price_query_uses_fast_direct_tool(monkeypatch):
    assert _is_price_query("قیمت بیت کوین به دلار")
    assert _is_price_query("What is the price of BTC?")
    steps = heuristic_plan("قیمت بیت کوین به دلار", "research", {"max_steps": 14})
    assert steps[0]["tool_name"] == "market_price"
    assert steps[0]["args"] == {"asset": "بیت کوین", "currency": "usd"}
    assert any(not s.get("tool_name") for s in steps)

    # Fast path must not spend an LLM planning round-trip.
    async def forbidden(*a, **kw):
        raise AssertionError("LLM planner should be skipped for live price queries")
    monkeypatch.setattr("app.providers.manager.get_client", forbidden)

    import asyncio
    sel = SimpleNamespace(provider=SimpleNamespace(), model=SimpleNamespace(model_id="x"))
    plan = asyncio.run(_create_plan_fast(sel))
    assert plan["steps"][0]["tool_name"] == "market_price"


async def _create_plan_fast(sel):
    from app.agent.planner import create_plan
    return await create_plan("قیمت بیت کوین", selection=sel, task_type="research")


def test_market_price_reads_coingecko_json(monkeypatch):
    async def fake_fetch(url, **kw):
        assert "api.coingecko.com" in url
        return {"status_code": 200, "text": json.dumps({"bitcoin": {"usd": 91234.5, "last_updated_at": 1766600000}})}
    monkeypatch.setattr(gateway, "fetch", fake_fetch)
    import asyncio
    out = asyncio.run(market_price("bitcoin", "usd"))
    assert out["price"] == 91234.5 and out["source"] == "CoinGecko" and out["symbol"] == "BTC"


def test_tool_call_mode_cache_prevents_repeated_probes():
    assert cached_mode({"tool_call_mode": "native_openai", "tool_call_probed_at": "2026-01-01T00:00:00Z"}) == ToolCallMode.NATIVE_OPENAI
    assert cached_mode({"probe_failed_at": "2026-01-01T00:00:00Z"}) == ToolCallMode.TEXT_JSON
    assert cached_mode({}) is None
