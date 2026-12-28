"""Fixtures for the Next Generation Core test suite (isolated DB per test)."""
from __future__ import annotations

import pytest


@pytest.fixture()
def db(tmp_path):
    """A fresh NextGen database (schema created on first use)."""
    from app.nextgen import store
    path = str(tmp_path / "ng.sqlite")
    store.init(path)
    return path


@pytest.fixture()
def log(db):
    from app.nextgen.eventlog import EventLog
    return EventLog(db)


@pytest.fixture()
def mem(db):
    from app.nextgen.memory import MemoryEngine
    return MemoryEngine(db)


@pytest.fixture()
def plan(db):
    from app.nextgen.planner import Planner
    return Planner(db)


@pytest.fixture()
def arts(db, tmp_path, monkeypatch):
    monkeypatch.setenv("M_AGENT_WORKSPACE_DIR", str(tmp_path / "ws"))
    from app.nextgen.artifacts import ArtifactStore
    return ArtifactStore(db)


@pytest.fixture(scope="session", autouse=True)
def legacy_schema():
    """Production always has the legacy schema next to the NextGen one."""
    from app.database.migrations import init_db
    init_db()
    yield
