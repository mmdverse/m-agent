"""Regression tests for live workspace recovery and log maintenance."""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from app.api.logs import delete_old_logs
from app.core import config
from app.database.models import ExecutionLog, SessionLocal
from app.files.manager import files
from app.infra.clone import inspect_existing_clone
from app.infra.git import GitError, git
from app.terminal.executor import terminal
from app.toolcall import engine as engine_module
from app.toolcall.models import (
    CanonicalResponse, CanonicalToolCall, ToolCallMode, ToolCallRequest,
    ToolDescriptor,
)


def _git(*args: str) -> None:
    subprocess.run(["git", *args], check=True, capture_output=True)


@pytest.mark.asyncio
async def test_clone_uses_live_destination_after_manual_deletion(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(config, "WORKSPACE_DIR", workspace)
    remote = tmp_path / "remote"
    remote.mkdir()
    _git("init", "-q", str(remote))
    _git("-C", str(remote), "config", "user.email", "test@example.com")
    _git("-C", str(remote), "config", "user.name", "Test")
    (remote / "README.md").write_text("hello", encoding="utf-8")
    _git("-C", str(remote), "add", ".")
    _git("-C", str(remote), "commit", "-qm", "initial")
    url = remote.as_uri()

    first = await git.clone(url, target="projects/demo")
    assert first["cloned"] is True
    second = await git.clone(url, target="projects/demo")
    assert second["already_cloned"] is True
    state = inspect_existing_clone(f"git clone --depth 1 {url} projects/demo", workspace, workspace)
    assert state and state["same_repo"] is True
    terminal_result = await terminal.execute(f"git clone --depth 1 {url} projects/demo", allow_background=False)
    assert terminal_result["status"] == "completed"
    assert terminal_result["already_cloned"] is True

    # No Project/Memory row is consulted: deleting the directory is enough to
    # make the next clone a real operation again.
    import shutil
    reconciled = []
    monkeypatch.setattr("app.infra.clone.reconcile_missing_clone_records", lambda path: reconciled.append(path))
    shutil.rmtree(workspace / "projects" / "demo")
    third = await git.clone(url, target="projects/demo")
    assert third["cloned"] is True
    assert reconciled == [workspace / "projects" / "demo"]


def test_read_directory_returns_entries_instead_of_raising(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    (workspace / "parsiux" / "src").mkdir(parents=True)
    (workspace / "parsiux" / "src" / "cli.ts").write_text("export {}", encoding="utf-8")
    monkeypatch.setattr(config, "WORKSPACE_DIR", workspace)
    result = files.read("parsiux/src")
    assert result["type"] == "directory"
    assert [entry["name"] for entry in result["entries"]] == ["cli.ts"]
    assert "cli.ts" in result["content"]


def test_bulk_delete_old_logs_preserves_recent_and_undated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    (tmp_path / "server.log").write_text(
        "2020-01-01 00:00:00,000 ERROR: old failure\n"
        "2026-12-25 00:00:00,000 INFO: recent failure\n"
        "undated diagnostic line\n", encoding="utf-8")
    with SessionLocal() as db:
        old = ExecutionLog(level="ERROR", component="test-old", message="old event",
                           created_at="2020-01-01T00:00:00+00:00")
        recent = ExecutionLog(level="INFO", component="test-recent", message="recent event",
                              created_at="2026-12-25T00:00:00+00:00")
        old_offset = ExecutionLog(level="ERROR", component="test-old-offset", message="old offset event",
                                  created_at="2026-01-01T00:30:00+03:30")
        recent_offset = ExecutionLog(level="INFO", component="test-recent-offset", message="recent offset event",
                                     created_at="2026-01-01T05:00:00+03:30")
        db.add(old); db.add(recent); db.add(old_offset); db.add(recent_offset); db.commit()
        try:
            result = delete_old_logs(before="2026-01-01", source="all", db=db)
            assert result["database"] == 2
            assert result["files"]["server.log"] == 1
            assert db.query(ExecutionLog).filter_by(component="test-old").count() == 0
            assert db.query(ExecutionLog).filter_by(component="test-recent").count() == 1
            assert db.query(ExecutionLog).filter_by(component="test-old-offset").count() == 0
            assert db.query(ExecutionLog).filter_by(component="test-recent-offset").count() == 1
            text = (tmp_path / "server.log").read_text(encoding="utf-8")
            assert "old failure" not in text
            assert "recent failure" in text
            assert "undated diagnostic line" in text
        finally:
            db.query(ExecutionLog).filter(ExecutionLog.component.in_([
                "test-old", "test-recent", "test-old-offset", "test-recent-offset",
            ])).delete(synchronize_session=False)
            db.commit()


@pytest.mark.asyncio
async def test_empty_final_model_response_falls_back_to_real_tool_evidence(monkeypatch):
    class FakeAdapter:
        def __init__(self):
            self.calls = 0

        async def send(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return CanonicalResponse(content="", tool_calls=[CanonicalToolCall(
                    id="call-1", name="demo", arguments={}, method=ToolCallMode.NATIVE_OPENAI, raw={})])
            return CanonicalResponse(content="", tool_calls=[])

    class FakeRegistry:
        async def execute(self, name, args, ctx=None):
            return {"status": "completed", "output": {"message": "verified done"}, "execution_id": "exec-1"}

    adapter = FakeAdapter()
    monkeypatch.setattr(engine_module, "adapter_for_client", lambda *args: adapter)
    descriptor = ToolDescriptor(id="demo", name="Demo", description="demo", input_schema={})
    result = await engine_module.UniversalToolCallingEngine(registry=FakeRegistry()).run(ToolCallRequest(
        messages=[{"role": "user", "content": "run demo"}], tools=[descriptor], client=object(),
        model_id="test", mode=ToolCallMode.NATIVE_OPENAI, max_calls=1, run_id="test-empty-final",
    ))
    assert "verified done" in result.content
    assert "final model response was empty" in result.content
    assert len(result.tool_calls) == 1


@pytest.mark.asyncio
async def test_empty_turn_after_tool_result_reaches_fallback(monkeypatch):
    class FakeAdapter:
        def __init__(self):
            self.calls = 0

        async def send(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return CanonicalResponse(content="", tool_calls=[CanonicalToolCall(
                    id="call-1", name="demo", arguments={}, method=ToolCallMode.NATIVE_OPENAI, raw={})])
            return CanonicalResponse(content="", tool_calls=[])

    class FakeRegistry:
        async def execute(self, name, args, ctx=None):
            return {"status": "completed", "output": {"message": "verified done"}, "execution_id": "exec-1"}

    adapter = FakeAdapter()
    monkeypatch.setattr(engine_module, "adapter_for_client", lambda *args: adapter)
    descriptor = ToolDescriptor(id="demo", name="Demo", description="demo", input_schema={})
    result = await engine_module.UniversalToolCallingEngine(registry=FakeRegistry()).run(ToolCallRequest(
        messages=[{"role": "user", "content": "run demo"}], tools=[descriptor], client=object(),
        model_id="test", mode=ToolCallMode.NATIVE_OPENAI, max_calls=2, run_id="test-empty-turn",
    ))
    assert adapter.calls == 3  # tool turn, empty turn, final fallback turn
    assert "verified done" in result.content
    assert result.errors == []


def test_persian_clone_request_builds_live_clone_plan():
    from app.agent.planner import heuristic_plan
    steps = heuristic_plan(
        "این پروژه را کلون کن https://github.com/mmdverse/parsiux،",
        "general", {"max_steps": 14},
    )
    clone = next(step for step in steps if step.get("tool_name") == "git_clone")
    assert clone["args"] == {
        "repo_url": "https://github.com/mmdverse/parsiux", "target": "projects/parsiux",
    }
    assert any(step.get("tool_name") == "project_analyze" for step in steps)


def test_log_delete_honors_timezone_offsets_and_validates_source(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    (tmp_path / "server.log").write_text(
        "2026-01-01T00:30:00+03:30 INFO: old in UTC\n"
        "2026-01-01T05:00:00+03:30 INFO: recent in UTC\n"
        "undated line\n", encoding="utf-8")
    result = delete_old_logs(before="2026-01-01", source="server", db=None)
    assert result["files"]["server.log"] == 1
    text = (tmp_path / "server.log").read_text(encoding="utf-8")
    assert "old in UTC" not in text
    assert "recent in UTC" in text
    assert "undated line" in text
    with pytest.raises(ValueError):
        delete_old_logs(source="not-a-source", db=None)


def test_missing_clone_reconciles_project_memory_and_file_rows(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    import app.database.models as models
    from app.infra.clone import reconcile_missing_clone_records

    workspace = tmp_path / "workspace"
    destination = workspace / "projects" / "demo_with_underscore"
    monkeypatch.setattr(config, "WORKSPACE_DIR", workspace)
    engine = create_engine(f"sqlite:///{tmp_path / 'reconcile.db'}")
    models.Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(models, "SessionLocal", testing_session)
    project_id = "project-reconcile-test"
    memory_id = "memory-reconcile-test"
    file_id = "file-reconcile-test"
    conversation_id = "conversation-reconcile-test"
    task_id = "task-reconcile-test"
    with testing_session() as db:
        db.add(models.Project(id=project_id, name=destination.name, root_path=str(destination)))
        db.commit()
        db.add(models.Memory(id=memory_id, category="project", content="stale clone", project_id=project_id))
        db.add(models.FileRecord(
            id=file_id, name="old.ts", relative_path=f"projects/{destination.name}/old.ts",
            abs_path=str(destination / "old.ts"), project_id=project_id,
        ))
        db.add(models.Conversation(id=conversation_id, title="stale clone", project_id=project_id))
        db.add(models.Task(id=task_id, conversation_id=conversation_id, project_id=project_id,
                           request="clone the repository"))
        db.commit()

    result = reconcile_missing_clone_records(destination)
    assert result["projects"] == 1
    assert result["memories"] == 1
    assert result["file_records"] >= 1
    with testing_session() as db:
        assert db.get(models.Project, project_id) is None
        assert db.get(models.Memory, memory_id) is None
        assert db.get(models.FileRecord, file_id) is None
        conversation = db.get(models.Conversation, conversation_id)
        task = db.get(models.Task, task_id)
        assert conversation is not None and conversation.project_id is None
        assert task is not None and task.project_id is None


@pytest.mark.asyncio
async def test_clone_refuses_a_different_live_remote_without_overwrite(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(config, "WORKSPACE_DIR", workspace)

    def make_remote(name: str) -> str:
        remote = tmp_path / name
        remote.mkdir()
        _git("init", "-q", str(remote))
        _git("-C", str(remote), "config", "user.email", "test@example.com")
        _git("-C", str(remote), "config", "user.name", "Test")
        (remote / "README.md").write_text(name, encoding="utf-8")
        _git("-C", str(remote), "add", ".")
        _git("-C", str(remote), "commit", "-qm", "initial")
        return remote.as_uri()

    first_url = make_remote("first")
    second_url = make_remote("second")
    await git.clone(first_url, target="projects/demo")
    marker = workspace / "projects" / "demo" / "keep.me"
    marker.write_text("do not delete", encoding="utf-8")
    with pytest.raises(GitError, match="different repository"):
        await git.clone(second_url, target="projects/demo")
    assert marker.read_text(encoding="utf-8") == "do not delete"


def test_empty_clone_destination_reconciles_without_removing_directory(tmp_path, monkeypatch):
    from app.infra.clone import prepare_clone_command

    workspace = tmp_path / "workspace"
    destination = workspace / "projects" / "demo"
    destination.mkdir(parents=True)
    monkeypatch.setattr(config, "WORKSPACE_DIR", workspace)
    calls = []
    monkeypatch.setattr(
        "app.infra.clone.reconcile_missing_clone_records",
        lambda path, **kwargs: calls.append((path, kwargs.get("allow_existing", False))),
    )
    info = prepare_clone_command(
        "git clone https://example.com/demo.git projects/demo", workspace, workspace)
    assert info and info["destination_empty"] is True
    assert info["state"] is None
    assert calls == [(destination, True)]
    assert destination.is_dir() and not list(destination.iterdir())


@pytest.mark.asyncio
async def test_direct_background_jobs_use_live_clone_preflight_and_cleanup(tmp_path, monkeypatch):
    from app.runtime.jobs import JobManager

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(config, "WORKSPACE_DIR", workspace)
    # Keep this filesystem/job test isolated from the real project database.
    monkeypatch.setattr(
        "app.infra.clone.reconcile_missing_clone_records", lambda *args, **kwargs: {})
    remote = tmp_path / "remote"
    remote.mkdir()
    _git("init", "-q", str(remote))
    _git("-C", str(remote), "config", "user.email", "test@example.com")
    _git("-C", str(remote), "config", "user.name", "Test")
    (remote / "README.md").write_text("hello", encoding="utf-8")
    _git("-C", str(remote), "add", ".")
    _git("-C", str(remote), "commit", "-qm", "initial")
    manager = JobManager()
    command = f"git clone {remote.as_uri()} projects/demo"

    first = await manager.start(command)
    assert first["job_id"]
    for _ in range(100):
        snapshot = manager.status(first["job_id"])
        if snapshot["status"] not in ("starting", "running"):
            break
        await asyncio.sleep(0.02)
    assert snapshot["status"] == "completed"

    second = await manager.start(command)
    assert second["status"] == "completed"
    assert second["already_cloned"] is True
    assert second["job_id"] is None
    assert len(manager.list()) == 1

    failed = await manager.start(f"git clone {(tmp_path / 'missing').as_uri()} projects/failed")
    assert failed["job_id"]
    for _ in range(100):
        failed_snapshot = manager.status(failed["job_id"])
        if failed_snapshot["status"] not in ("starting", "running"):
            break
        await asyncio.sleep(0.02)
    assert failed_snapshot["status"] == "failed"
    assert not (workspace / "projects" / "failed").exists()
