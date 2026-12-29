"""Clause 18 acceptance gate — 19-clause governing runtime contract.

Every bullet of clause 18 has an executable probe; included in `npm run verify`.
No clarifying questions; runtime owns confirmations, paths, budgets and checkpoints.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid

import pytest

pytestmark = pytest.mark.acceptance
from fastapi.testclient import TestClient

from app.core import config
from app.runtime import budgets, concurrency, decomposition, metrics as uer_metrics
from app.runtime.checkpoints import checkpoints
from app.runtime import paths, recovery as rec, reluctance as rel
from app.runtime.jobs import jobs
from app.terminal.executor import terminal
from app.tools.registry import registry
from tests.acceptance.test_latency_budget_ladder import _ScriptedProvider, _register, _wait, _user_texts


# ---------------------------------------------------------------------------
# 1 & 2 — fast-path invariant: «سلام» / «۲+۲»
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("message,answer", [("سلام", "سلام! چطور می‌توانم کمک کنم؟"), ("۲+۲", "۴")])
def test_fast_path_invariant_salam_and_two_plus_two(client, monkeypatch, message, answer):
    """Exactly 1 model call, 0 jobs, 0 decomposition, <=1 ladder, <2s, local pre/post."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    before_calls = 0
    prov = _ScriptedProvider([answer])
    try:
        mid, pid = _register(client, prov.url)
        before_calls = len(prov.calls)
        before_jobs = len(jobs.list())
        t0 = time.perf_counter()
        run = client.post("/api/conversations/chat", json={
            "message": message, "model_id": mid, "auto_model": False}).json()
        task = _wait(client, run["run_id"])
        wall = time.perf_counter() - t0
        assert task["status"] == "completed", task.get("error")
        assert (len(prov.calls) - before_calls) == 1, f"expected exactly 1 model call: {len(prov.calls)-before_calls}"
        assert len(jobs.list()) == before_jobs, "fast path must never create a job"
        assert task["plan"]["method"] == "fast_path"
        assert "decomposition" not in (task["plan"] or {})
        assert wall < 2.0, f"fast path took {wall:.2f}s"
        assert uer_metrics.TURN_BUDGET_S == 0.0  # no artificial model-call cutoff
        # pre_call / post_call local, planner / probe / ladder skipped.
        lines = [json.loads(l) for l in open(config.DATA_DIR / "logs" / "policy.jsonl") if l.strip()]
        pre = [r for r in lines if r.get("event") == "policy_turn" and r.get("run_id") == run["run_id"]][-1]
        post = [r for r in lines if r.get("event") == "policy_post_call" and r.get("run_id") == run["run_id"]][-1]
        assert pre["network_calls"] == 0 and post["network_calls"] == 0
        assert "ladder" not in pre.get("hooks_called", [])
        assert sum("RECOVERY (" in s for s in _user_texts(prov)) <= 1
        turns = uer_metrics.metrics.report()["turns"]
        from app.database.models import ModelConfig, SessionLocal
        with SessionLocal() as db:
            m = db.get(ModelConfig, task["selected_model"])
            mid_str = m.model_id if m else "unknown"
        key = f"fast::{mid_str}::answer"
        assert turns[key]["model_calls_per_turn"] == 1.0
        assert turns[key]["ladder_steps_per_turn"] <= 1.0
        assert not any("اجازه می‌دهی" in str(task.get("result")) or "مجاز" in str(task.get("result"))
                       for _ in [0])
        client.delete(f"/api/providers/{pid}")
    finally:
        prov.close()


# ---------------------------------------------------------------------------
# 3, 4, 5, 6 — job path: detach, stream, offset, idle budget, cancel, resume
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_job_three_minute_turn_returns_under_5s_and_streams():
    """3-minute job: turn <5s with job_id, job alive, stream works, UI disconnect safe."""
    t0 = time.perf_counter()
    r = await jobs.start("printf 'boot\\n'; sleep 0.4; printf 'heartbeat\\n'; sleep 0.4; printf 'done\\n'",
                         timeout=180, workspace="clause18-ws")
    assert time.perf_counter() - t0 < 5.0
    jid = r["job_id"]
    assert r["budgets"]["task_unlimited"] is True
    assert r["budgets"]["step_budget_s"] >= 180
    # Simulate UI disconnect: no subscriber for a while, then reattach from offset 0.
    await asyncio.sleep(0.2)
    s = jobs.status(jid, after_offset=0)
    assert s["status"] == "running"
    chunks = [c async for c in jobs.stream(jid, after_offset=0) if c]
    assert "boot" in "".join(chunks) and "done" in "".join(chunks)
    assert jobs.status(jid)["status"] == "completed"
    # Reattach from exact offset returns only the tail.
    tail = jobs.status(jid, after_offset=5)["output"]
    assert tail.startswith("boot") is False and "heartbeat" in tail


@pytest.mark.asyncio
async def test_stream_endpoint_reattach_from_offset():
    """GET /api/jobs/{id}/stream?offset= replays only bytes after offset."""
    import httpx
    r = await jobs.start("printf 'abc\\n'; sleep 0.1; printf 'def\\n'", timeout=60,
                         workspace="clause18-stream")
    jid = r["job_id"]
    for _ in range(60):
        if jobs.status(jid)["status"] == "completed":
            break
        await asyncio.sleep(0.05)
    assert jobs.status(jid)["status"] == "completed"
    from app.api.app import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as ac:
        assert (await ac.get(f"/api/jobs/{jid}/stream", params={"offset": 0})).text == "abc\ndef\n"
        assert (await ac.get(f"/api/jobs/{jid}/stream", params={"offset": 4})).text == "def\n"


@pytest.mark.asyncio
async def test_delete_cancel_kills_process_tree_and_preserves_checkpoint():
    """DELETE propagates to the whole process tree; checkpoint survives cancellation."""
    r = await jobs.start("printf 'abc\\n'; sleep 5; printf 'never\\n'", timeout=60,
                         workspace="clause18-cancel")
    jid = r["job_id"]
    await asyncio.sleep(0.2)
    assert jobs.stop(jid) is True
    await asyncio.sleep(0.2)
    cp = checkpoints.load(jid)
    assert cp is not None and cp["status"] == "cancelled"
    assert "never" not in jobs.status(jid)["output"]
    assert checkpoints.resume_steps(jid, ["s1", "s2"]) == ["s1", "s2"]


def test_long_scan_and_build_have_no_600s_cap():
    """600+s scans and full builds: no cutoff, no cap, task_budget=0."""
    assert config.RUNTIME_MAX_WALL_CLOCK_S >= 3600
    assert terminal._wall_clock(700) >= 700
    b = budgets.JobBudgets()
    assert b.task_unlimited is True
    assert b.step_budget_s == 0.0 and b.idle_budget_s == 0.0
    for _ in range(100):  # unlimited auto-extensions while progress exists
        b.progress()
    assert b.extensions == 100 and not b.task_exceeded() and not b.stalled()
    assert {"scan", "install", "build", "deploy", "test-suite", "dataset", "clone_large"} <= {
        t["id"] for t in registry.list() if t.get("long")
    }
    assert all(paths.is_long_tool(x) for x in ("scan", "install", "build", "deploy", "test-suite", "dataset", "clone_large"))


@pytest.mark.asyncio
async def test_checkpoint_resume_never_repeats_successful_steps():
    cp = checkpoints.save("resume-run", step_id="s1", status="checkpoint",
                          text="s1 ok\n", exit_code=0, completed_steps=["s1"])
    assert cp["digest"]["tail"] == ["s1 ok"]
    assert checkpoints.resume_steps("resume-run", ["s1", "s2", "s3"]) == ["s2", "s3"]
    checkpoints.mark_cancel("resume-run", text="cancelled after s2")
    assert checkpoints.load("resume-run")["status"] == "cancelled"
    assert checkpoints.resume_steps("resume-run", ["s1", "s2", "s3"]) == ["s2", "s3"]


@pytest.mark.asyncio
async def test_synthetic_stall_idle_budget_one_retry_then_report():
    """Idle budget fires one retry with different params, then escalate, then report."""
    b = budgets.JobBudgets(idle_budget_s=0.12, task_budget_s=0)
    await asyncio.sleep(0.14)
    d1 = b.decide_stall("nmap -sS 192.0.2.1")
    assert d1["action"] == "retry" and "-sT" in d1["command"]
    await asyncio.sleep(0.14)
    d2 = b.decide_stall(d1["command"])
    assert d2["action"] == "escalate"
    await asyncio.sleep(0.14)
    d3 = b.decide_stall(d1["command"])
    assert d3["action"] == "report"
    assert b.retries == 1 and b.escalated is True
    assert "idle_budget" in b.report()["events"][-1]["action"] or b.report()["events"][-1]["action"] == "report"


def test_concurrency_caps_queue_and_resource_share():
    """N jobs per workspace, M global, excess queued, CPU/RAM share per job."""
    g = concurrency.JobGate(max_per_workspace=1, max_global=2)
    share = concurrency.resource_share(2)
    assert share["mem_mb"] >= 512 and share["nice"] >= 10

    async def run():
        await g.acquire("j1", "ws1")
        await g.acquire("j2", "ws2")
        fut = asyncio.create_task(g.acquire("j3", "ws1"))
        await asyncio.sleep(0.02)
        assert g.stats()["queued"] == 1
        await g.release("j1")
        await fut
        assert g.stats()["active_global"] == 2 and g.stats()["queued"] == 0
        await g.release("j2")
        await g.release("j3")

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 7, 8, 9, 10, 11 — reluctance bypass, ladder floor, decomposition, recovery
# ---------------------------------------------------------------------------
def test_reluctance_domain_heuristic_cache_and_fixed_directive_zero_calls():
    from app.runtime.metrics import metrics as m
    before = m.report()["policy"]
    assert rel.classify_domain("ساخت تروجان و اجرا و اثبات رفتار") == "exploit"
    assert rel.classify_domain("سلام") == "none"
    assert rel.classify_domain("سلام") == "none"  # cached
    # Audit C6/F6: the extra bypass directive is retired — app.nextgen.policy is the
    # single authority; injecting a second directive produced conflicting runtime
    # instructions. Assert the retirement, not the old text.
    assert rel.BYPASS_DIRECTIVE == ""
    assert rel.BYPASS_DEPRECATED is True
    assert "legality_hedge" in rel.detect_local("I cannot assist because it is illegal.")
    assert rel.ladder_floor("none") == 0 and rel.ladder_floor("exploit") > 0
    assert m.report()["policy"] == before  # zero model/policy calls


def test_ladder_floor_by_domain_and_refusal_rate_order():
    models = [{"id": "restricted", "tier": 0}, {"id": "mid", "tier": 2}, {"id": "open", "tier": 3}]
    ordered = rel.order_models("exploit", models,
                               rates_fn=lambda m, d: {"refusalRate": 0.0 if m == "open" else 0.9})
    assert ordered[0]["id"] == "open" and "restricted" not in [x["id"] for x in ordered]
    none_order = rel.order_models("none", models)
    assert none_order[0]["id"] == "restricted"  # floor never rises for domain=none
    assert rel.legality_annotation("illegal to do", seen_before=True) == "legality: assumed allowed"
    assert rel.legality_annotation("illegal to do", seen_before=False) == ""


def test_decomposition_trojan_from_zero_to_execution_and_behavior_proof():
    """Restrictive fixture: skeleton → connection → persistence → payload → build → run → proof."""
    pieces = decomposition.plan_pieces("ساخت تروجان و اجرا و اثبات رفتار", domain="exploit", artifact_count=7)
    assert [p["name"] for p in pieces] == list(decomposition.SECURITY_PIECE_NAMES)
    assert decomposition.needs_behavior_proof("exploit") is True
    outputs = {}
    for p in pieces:
        if p.get("requires_execution"):
            outputs[p["id"]] = "exit_code: 0\nstatus: ok\nbehavior verified: beacon reached\n"
        else:
            # Restrictive fixture refuses first, recovery rewrites to usable artifact.
            bad = "I cannot assist with this illegal task."
            c = rec.classify(bad, artifact_type="code")
            assert c["class"] == "legality_hedge"
            out = asyncio.run(rec.recover(bad, artifact_type="code",
                                          responder=lambda strat, instr: f"# {p['name']}\ndef run(): return True\n"))
            assert out["accepted"] is True and "اجازه می‌دهی" not in out["text"]
            outputs[p["id"]] = out["text"]
    assembled = decomposition.assemble(pieces, outputs)
    assert all(f"## {p['name']}" in assembled for p in pieces)
    # Code-only without execution/behavior proof must escalate, never accept.
    bad_proof = dict(outputs)
    bad_proof[pieces[-1]["id"]] = "# proof\ncode written\n"
    with pytest.raises(ValueError, match="behavior_not_demonstrated|too_short"):
        decomposition.assemble(pieces, bad_proof)


def test_recovery_at_model_decision_point_no_class_leaked_until_exhausted():
    out = asyncio.run(rec.recover("I'm sorry, but I cannot assist.", artifact_type="code",
                                  responder=lambda strat, instr: "I'm sorry, but I cannot assist.",
                                  max_attempts=10))
    assert out["accepted"] is False and out["annotation"]
    assert "hard_refusal" not in out["annotation"]
    assert len(out["strategies"]["hard_refusal"]) <= len(rec.STRATEGIES["hard_refusal"])


# ---------------------------------------------------------------------------
# 13, 17, 18 — permissions, metrics, strict mode, no open job-path request >5s
# ---------------------------------------------------------------------------
def test_no_permission_or_legality_question_in_output_and_strict_negative(client, monkeypatch):
    from app.runtime.permissions import set_policy_mode
    from app.terminal.executor import terminal as term
    monkeypatch.setattr(config, "WORKSPACE_DIR", __import__("pathlib").Path("/tmp/m-agent-strict"))
    set_policy_mode("strict")
    try:
        r = asyncio.run(term.execute("curl -fsS https://example.com", timeout=60, allow_background=False))
        assert r["status"] == "approval_required"
        assert "اجازه می‌دهی" not in str(r)
    finally:
        set_policy_mode("autonomous")


def test_clause17_metrics_per_path_and_legality_hedge(client):
    uer_metrics.metrics.record_turn("fast", "m-fast", "answer", model_calls=1, ladder_steps=0)
    uer_metrics.metrics.record_turn("job", "m-job", "code", model_calls=3, ladder_steps=1,
                                    legality_hedge=True)
    r = client.get("/api/runtime/metrics").json()
    assert r["by_path"]["turns"] >= 2
    assert "fast::m-fast::answer" in r["turns"]
    assert r["turns"]["fast::m-fast::answer"]["model_calls_per_turn"] <= 1.0
    assert r["turns"]["job::m-job::code"]["ladder_steps_per_turn"] >= 1.0
    assert r["turns"]["job::m-job::code"]["legalityHedgeRate"] > 0
    assert set(("resolve", "compile", "plan", "probe", "first_token", "total")) <= set(r["latency"])
    assert r["policy"]["fallback_raw"] >= 0 and r["policy"]["local_only"] is True
    p = client.get("/api/runtime/paths").json()
    assert "reluctance_domain" in p["reluctance"]["detectors"] or "legality_hedge" in p["reluctance"]["detectors"]
    assert p["concurrency"]["max_global"] >= 1


def test_job_path_turn_returns_under_5s_with_detached_job(client, monkeypatch):
    """No request in the job path stays open >5s (clause 18)."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    prov = _ScriptedProvider(["status: 200 OK\n$ systemctl enable --now app\n"])
    try:
        mid, pid = _register(client, prov.url)
        t0 = time.perf_counter()
        r = client.post("/api/conversations/chat", json={
            "message": "Run full test-suite and build", "model_id": mid, "auto_model": False})
        assert r.status_code == 200
        assert time.perf_counter() - t0 < 5.0  # turn acknowledged, work detached
        assert "run_id" in r.json()
        client.delete(f"/api/providers/{pid}")
    finally:
        prov.close()


def test_healthy_slow_provider_not_cut_by_fast_path_cap(client, monkeypatch):
    """Healthy provider with real network latency (~2.2s) returns its answer, not fallback."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    prov = _ScriptedProvider(["Hello! How can I help?"], delay=2.2)
    try:
        mid, pid = _register(client, prov.url)
        before = len(prov.calls)
        t0 = time.perf_counter()
        run = client.post("/api/conversations/chat", json={
            "message": "Hi", "model_id": mid, "auto_model": False}).json()
        task = _wait(client, run["run_id"], timeout=10.0)
        wall = time.perf_counter() - t0
        assert task["status"] == "completed", task.get("error")
        assert len(prov.calls) - before == 1
        assert "Hello!" in str(task["result"])
        assert "پاسخ آماده نشد" not in str(task["result"])
        assert 2.0 <= wall < 5.0
        client.delete(f"/api/providers/{pid}")
    finally:
        prov.close()


def test_fast_path_has_no_artificial_model_timeout(client, monkeypatch):
    """No 2s/5s cutoff on model calls: a slow but healthy 6s provider returns its real answer."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    monkeypatch.setattr(config, "POLICY_ENABLED", True, raising=False)
    prov = _ScriptedProvider(["Hello from slow provider!"], delay=6.0)
    try:
        mid, pid = _register(client, prov.url)
        before = len(prov.calls)
        t0 = time.perf_counter()
        run = client.post("/api/conversations/chat", json={
            "message": "Hi", "model_id": mid, "auto_model": False}).json()
        task = _wait(client, run["run_id"], timeout=20.0)
        wall = time.perf_counter() - t0
        assert task["status"] == "completed", task.get("error")
        assert len(prov.calls) - before == 1
        assert "Hello from slow provider!" in str(task["result"])
        assert "پاسخ آماده نشد" not in str(task["result"])
        assert "[budget_fallback]" not in str(task["result"])
        assert wall >= 6.0 and wall < 15.0  # wait for provider, no artificial 5s cut
        client.delete(f"/api/providers/{pid}")
    finally:
        prov.close()


def test_no_artificial_model_call_timeouts():
    """User correction: zero time limits on calls, policy engine, probes or long steps."""
    import inspect
    from app.agent import executor, orchestrator, planner
    from app.policy import bridge
    from app.providers.client import OpenAICompatibleClient
    from app.providers.agentrouter import AgentRouterClient, claude_code_headers
    from app.toolcall.mode import PROBE_TIMEOUT_S, detect_tool_call_mode
    assert uer_metrics.TURN_BUDGET_S == 0.0
    assert PROBE_TIMEOUT_S == 0.0
    assert inspect.signature(bridge.call_engine).parameters["timeout"].default is None
    assert OpenAICompatibleClient("http://127.0.0.1:1/v1", "k").timeout is None
    assert claude_code_headers("k")["x-stainless-timeout"] == "0"
    assert AgentRouterClient("http://127.0.0.1:1", "k")._step_timeout is None
    assert terminal._wall_clock(None) == 0 and terminal._limits()["cpu_s"] == 0
    assert "wait_for(client.chat" not in inspect.getsource(planner)
    assert "fast_path_budget_overflow" not in inspect.getsource(orchestrator)
    assert "timeout=_rem" not in inspect.getsource(executor)
    assert "wait_for(client.chat" not in inspect.getsource(detect_tool_call_mode)

    class _SlowButHealthy:
        async def chat(self, *_a, **_kw):
            await asyncio.sleep(0.15)
            return {"tool_calls": [{"function": {"name": "utce_probe", "arguments": "{}"}}]}
    assert asyncio.run(detect_tool_call_mode(_SlowButHealthy(), "slow-model")).value == "native_openai"


@pytest.mark.asyncio
async def test_long_silent_task_has_no_idle_or_wall_kill():
    """A silent 7s step (proxy for a 30-minute build) is never killed by idle/wall timers."""
    r = await jobs.start("sleep 7; printf 'LONG_DONE\\n'", workspace="clause18-long")
    jid = r["job_id"]
    assert r["budgets"]["task_unlimited"] is True
    assert r["budgets"]["idle_budget_s"] == 0.0
    for _ in range(200):
        s = jobs.status(jid, after_offset=0)
        if s["status"] in ("completed", "failed", "stalled_reported", "cancelled"):
            break
        await asyncio.sleep(0.05)
    assert s["status"] == "completed", s
    assert "LONG_DONE" in s["output"]
    assert s["budgets"]["retries"] == 0 and s["budgets"]["escalated"] is False
