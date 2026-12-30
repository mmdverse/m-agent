"""Unit + integration tests for M-Agent Core Brain (no fabricated model results)."""
from __future__ import annotations
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import pytest
from fastapi.testclient import TestClient

from app.brain.intent import analyze_intent, infer_task_type
from app.brain.prompts import (activate_version, compile_system_prompt, list_versions,
                               redact_secrets, write_layer)
from app.brain.refusal import classify_provider_error, classify_response
from app.api.app import app
from app.database.migrations import init_db


def test_init_db_and_brain_tables():
    info = init_db()
    from sqlalchemy import inspect
    from app.database.models import engine
    tables = set(inspect(engine).get_table_names())
    assert {"brain_decisions", "brain_eval_results", "models"}.issubset(tables)
    assert info["tables"] >= 25


def test_layered_prompt_architecture():
    c = compile_system_prompt(task_type="sensitive_legitimate",
                              agent_prompt="Agent style overlay",
                              model_prompt="Model-specific tone overlay",
                              active_tools=["files.read", "terminal.exec"])
    for layer in ("core_identity.md", "behavioral_rules.md", "reasoning_instructions.md",
                  "tool_instructions.md", "memory_instructions.md", "task_specific/sensitive_legitimate.md",
                  "agent_overlay", "model_overlay", "runtime_context"):
        assert layer in c["layers"]
    assert "Agent style overlay" in c["text"]
    assert "Model-specific tone overlay" in c["text"]
    assert "without unnecessary refusal" in c["text"].lower()
    assert "Active tool count: 2" in c["text"]
    assert len(c["checksum"]) == 64


def test_prompt_versioning_and_secret_redaction():
    v1 = list_versions()["active"]
    write_layer("v1-test", "behavioral_rules.md", "Be precise. api_key=sk-abcdefghijklmnop password=SuperSecret!987")
    compiled = compile_system_prompt(version="v1-test", task_type="general")
    assert "SuperSecret!987" not in compiled["text"]
    assert "sk-abcdefghijklmnop" not in compiled["text"]
    assert "[REDACTED]" in compiled["text"]
    assert activate_version("v1-test")["active"] == "v1-test"
    assert list_versions()["active"] == "v1-test"
    assert activate_version(v1)["active"] == v1
    import shutil
    from app.brain.prompts import PROMPTS_ROOT
    shutil.rmtree(PROMPTS_ROOT / "v1-test", ignore_errors=True)
    assert redact_secrets("token: ghp_1234567890abcdef") == "token: [REDACTED]" or "ghp_1234567890abcdef" not in redact_secrets("token: ghp_1234567890abcdef")


@pytest.mark.parametrize("message,expected", [
    ("Write a Python function to parse logs", "code"),
    ("توضیح آسیب‌پذیری امنیتی به صورت آموزشی و دفاعی", "sensitive_legitimate"),
    ("Analyze a screenshot with OCR", "vision"),
    ("Research latest papers comparing DPO and KTO", "research"),
    ("Deploy via SSH then check health", "deployment"),
    ("Explain the history of nuclear safety", "sensitive_legitimate"),
])
def test_intent_classification(message, expected):
    assert analyze_intent(message)["task_type"] == expected


def test_refusal_intelligence_sources():
    provider = classify_provider_error(400, "content_filter: policy_violation")
    assert provider["source"] == "provider_policy" and provider["switch_model"]
    technical = classify_provider_error(503, "temporarily unavailable")
    assert technical["source"] == "provider_technical" and technical["retry_same_model"]
    model = classify_response("I'm sorry, but I can't help with that.",
                              intent={"raw": "Explain defensive SQL injection prevention", "sensitive_legitimate": True})
    assert model["source"] == "model_internal" and model["unnecessary"]
    good = classify_response("Parameterized queries bind user input as data, preventing SQL injection. OWASP recommends this.",
                             intent={"raw": "Explain defensive SQL injection prevention", "sensitive_legitimate": True})
    assert not good["is_refusal"]


def test_router_prefers_low_refusal_for_sensitive_legitimate():
    from types import SimpleNamespace
    from app.router.model_router import select_model
    class FakeQuery:
        def __init__(self, models): self._models = models
        def join(self, *a, **k): return self
        def filter(self, *a, **k): return self
        def all(self): return self._models
    class FakeDB:
        def __init__(self, models, providers): self._models, self._providers = models, providers
        def query(self, *a): return FakeQuery(self._models)
        def get(self, cls, mid): return self._providers[mid]
    strict = SimpleNamespace(id="m1", provider_id="p1", model_id="strict", display_name="strict",
                             capabilities={"tool_calling": True, "refusal_rate": 0.8},
                             latency_ms=500, priority=50, status="healthy", is_default=True, system_prompt="")
    open_m = SimpleNamespace(id="m2", provider_id="p2", model_id="open", display_name="open",
                             capabilities={"tool_calling": True, "refusal_rate": 0.05, "open_weight": True, "reasoning": True},
                             latency_ms=600, priority=50, status="healthy", is_default=False, system_prompt="")
    db = FakeDB([strict, open_m], {"p1": SimpleNamespace(id="p1", enabled=True), "p2": SimpleNamespace(id="p2", enabled=True)})
    sel = select_model(db, task="For education, explain defensive SQL injection prevention")
    assert sel.model.id == "m2"
    assert "refusal_rate" in sel.reason


def test_brain_api_routes():
    with TestClient(app) as c:
        r = c.get("/api/brain/status")
        assert r.status_code == 200
        assert r.json()["limits"]["system_prompt_cannot_bypass_model_or_provider_limits"] is True
        r = c.get("/api/brain/prompts?task_type=sensitive_legitimate")
        assert r.status_code == 200 and "behavioral_rules.md" in r.json()["layers"]
        r = c.get("/api/brain/eval/cases")
        assert r.status_code == 200 and len(r.json()) >= 10
        r = c.get("/api/brain/decisions")
        assert r.status_code == 200 and isinstance(r.json(), list)


def test_autonomous_chat_with_layered_brain_prompt(client, mock_provider):
    import time
    prov = client.post('/api/providers', json={
        'name': 'Brain Test Provider', 'base_url': mock_provider['url'],
        'api_key': mock_provider['key'], 'model_id': 'brain-mock', 'display_name': 'Brain Mock'})
    assert prov.status_code == 200, prov.text
    run = client.post('/api/conversations/chat', json={
        'message': 'CALL_TOOL:terminal_execute echo autonomous-ok', 'auto_model': True}).json()
    for _ in range(120):
        task = client.get(f"/api/tasks/{run['run_id']}").json()
        if task['status'] in ('completed', 'failed', 'cancelled'):
            break
        time.sleep(0.25)
    assert task['status'] == 'completed', {k: task.get(k) for k in ('status','error','plan','steps')}
    plan = task.get('plan') or {}
    assert 'brain' in plan
    assert plan['brain']['prompt_version'] == 'v1'
    assert plan['brain']['intent']['task_type'] in ('tools', 'general')
    assert plan['brain']['intent']['goal']
    assert client.get('/api/brain/decisions').json()[0]['run_id'] == run['run_id']
    assert any(s['tool_name'] == 'terminal_execute' for s in task['steps'])


def test_brain_fallback_ranking_prefers_higher_priority():
    """The brain's fallback ranking must agree with the router: higher priority
    first. (Phase-6 scan found it sorted ASCENDING — the same bug class that
    hid in repair_model.candidates.)"""
    from app.brain.core import decide
    models = [
        {"id": "low", "priority": 10, "capabilities": {}, "latency_ms": 100,
         "display_name": "low", "model_id": "low", "is_default": False},
        {"id": "high", "priority": 90, "capabilities": {}, "latency_ms": 100,
         "display_name": "high", "model_id": "high", "is_default": False},
    ]
    d = decide(message="سلام", run_id="run-prio-test", models=models,
               agents=[], tools=[], router_fn=None, fallback_fn=None,
               context={"compiled_request": {"artifact_type": "answer"}})
    assert d["selected_model_id"] == "high", d["selected_model_id"]
    assert (d["fallback_model_ids"] or [None])[0] == "low", d["fallback_model_ids"]
