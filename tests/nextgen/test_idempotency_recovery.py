"""PHASE 6 — idempotent side effects, crash recovery, resumable tasks."""
from __future__ import annotations


def test_side_effect_replay(tmp_path, monkeypatch):
    from app.core import config
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "sl.sqlite", raising=False)
    from app.nextgen import idempotency, store
    store.init(str(config.DB_PATH))
    key, cached = idempotency.begin(tool="install_local_dependency",
                                    args={"package": "requests"}, run_id="r1")
    assert cached is None and key
    idempotency.finish(key, {"status": "completed", "output": "installed"})
    key2, cached2 = idempotency.begin(tool="install_local_dependency",
                                      args={"package": "requests"}, run_id="r1")
    assert key2 == key
    assert cached2 and cached2["replayed"] is True
    assert cached2["output"] == "installed"


def test_side_effect_is_per_run(tmp_path, monkeypatch):
    from app.core import config
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "sl2.sqlite", raising=False)
    from app.nextgen import idempotency, store
    store.init(str(config.DB_PATH))
    k1, _ = idempotency.begin(tool="git_push", args={"remote": "origin"}, run_id="run-a")
    idempotency.finish(k1, {"status": "completed", "output": "pushed"})
    k2, cached = idempotency.begin(tool="git_push", args={"remote": "origin"}, run_id="run-b")
    assert k2 != k1 and cached is None, "a new run must be allowed to do the same side effect"


def test_failed_side_effect_is_not_replayed(tmp_path, monkeypatch):
    from app.core import config
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "sl3.sqlite", raising=False)
    from app.nextgen import idempotency, store
    store.init(str(config.DB_PATH))
    key, _ = idempotency.begin(tool="deploy_start", args={}, run_id="r1")
    idempotency.finish(key, {"status": "failed", "error": "boom"})
    key2, cached = idempotency.begin(tool="deploy_start", args={}, run_id="r1")
    assert cached is None, "a failed attempt must be retryable"


def test_non_side_effect_tool_is_not_keyed():
    from app.nextgen.idempotency import begin
    key, cached = begin(tool="file_read", args={"path": "x"}, run_id="r1")
    assert key == "" and cached is None


def test_crash_recovery_marks_interrupted():
    """A task left `running` by a crash must become resumable, never stay running."""
    from app.core import config
    from app.database.models import SessionLocal, Task
    from app.nextgen.boot import recover_stale_tasks
    from app.nextgen.planner import Planner
    from app.nextgen import store
    ng_db = str(config.DB_PATH)
    store.init(ng_db)
    with SessionLocal() as s:
        s.add(Task(id="task-crash", request="do work", status="running"))
        s.commit()
    Planner(ng_db).save_plan(run_id="task-crash", conversation_id="c1", objective="x",
                             steps=[{"id": "s1", "title": "a", "status": "running"},
                                    {"id": "s2", "title": "b", "status": "pending"}])
    out = recover_stale_tasks()
    assert "task-crash" in out["tasks"]
    with SessionLocal() as s:
        assert s.get(Task, "task-crash").status == "interrupted"
    plan = Planner(ng_db).load_plan("task-crash")
    assert plan["steps"][0]["status"] in ("pending", "interrupted", "failed")


def test_resume_lists_interrupted_tasks():
    from app.core import config
    from app.nextgen.planner import Planner
    from app.nextgen import store
    ng_db = str(config.DB_PATH)
    store.init(ng_db)
    p = Planner(ng_db)
    p.save_plan(run_id="task-resume", conversation_id="c1", objective="y",
                steps=[{"id": "s1", "title": "a", "status": "interrupted"}])
    assert p.load_plan("task-resume") is not None
    assert p.mark_stale_running(max_age_seconds=0) is not None


def test_boot_is_idempotent():
    from app.nextgen.boot import boot
    first = boot(start_workers=False, migrate=True)
    second = boot(start_workers=False, migrate=True)
    assert first["migrate"] is True
    assert "workers" in first and "recovery" in second
    assert isinstance(second["recovery"], dict)
