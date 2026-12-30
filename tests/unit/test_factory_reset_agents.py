"""Factory reset must not break the running backend: agents self-heal (bug fix).

User-visible failure this guards against: after a factory reset, every turn died with
``Task failed: 'NoneType' object has no attribute 'get'`` because the reset wiped the
database while the AgentRegistry (seeded only at import time) kept serving the live
process, so ``execute_step`` hit ``agent.get(...)`` on ``None``.
"""
from __future__ import annotations

import sqlite3

import pytest

from app.agent.executor import agent_or_fallback
from app.agent.registry import registry
from app.core import config
from app.database.models import Agent, SessionLocal


@pytest.fixture
def wiped_agents_db():
    """Simulate a factory reset: the live registry exists, the agents table is empty."""
    with SessionLocal() as db:
        db.query(Agent).delete(synchronize_session=False)
        db.commit()
    yield
    registry.seed()  # leave the sandbox DB healthy for other tests


def test_registry_self_heals_after_db_wipe(wiped_agents_db):
    assert registry.get("main") is not None
    assert registry.get("main")["available_tools"] == ["*"]
    # and the whole system set is back
    assert len(registry.list()) >= 28


def test_registry_still_returns_none_for_unknown_agents(wiped_agents_db):
    assert registry.get("does-not-exist") is None


def test_executor_agent_fallback_never_none(wiped_agents_db, monkeypatch):
    # Even if the registry (and its self-heal) somehow fails, execute_step must
    # receive a usable agent dict, never None.
    monkeypatch.setattr(registry, "get", lambda _aid: None)
    import app.agent.executor as ex

    agent = ex.agent_or_fallback("general_agent")
    assert agent is not None
    assert agent["available_tools"] == ["*"]
    assert agent["resource_budget"]["max_tool_calls"] == 8


def test_factory_reset_reseeds_agents(wiped_agents_db):
    from app.core.factory_reset import _reset_in_memory

    reset = _reset_in_memory()
    assert "agent_registry" in reset
    assert len(registry.list()) >= 28
    assert registry.get("main") is not None
