"""PHASE 6/7 — persistent plans, evidence-driven replanning, real verification."""
from __future__ import annotations

import json


def _plan(plan, run_id="r1", steps=None):
    steps = steps or [
        {"id": "s1", "title": "inspect project", "status": "pending"},
        {"id": "s2", "title": "write module", "status": "pending", "depends_on": ["s1"]},
        {"id": "s3", "title": "run tests", "status": "pending", "depends_on": ["s2"]},
    ]
    return plan.save_plan(run_id=run_id, conversation_id="c1", objective="build a thing",
                          steps=steps, criteria=["tests pass"])


def test_plan_persists_with_revision_and_criteria(plan):
    saved = _plan(plan)
    assert saved["plan_id"].startswith("plan-")
    loaded = plan.load_plan("r1")
    assert loaded["objective"] == "build a thing"
    assert loaded["completion_criteria"] == ["tests pass"]
    assert len(loaded["steps"]) == 3
    assert int(loaded.get("revision") or 1) >= 1


def test_ready_steps_respects_dependencies(plan):
    _plan(plan)
    ready = [s["id"] for s in plan.ready_steps(plan.load_plan("r1"))]
    assert ready == ["s1"]
    plan.update_step(run_id="r1", step_id="s1", status="completed")
    ready = [s["id"] for s in plan.ready_steps(plan.load_plan("r1"))]
    assert ready == ["s2"]


def test_replan_keeps_completed_work_and_inserts_repair(plan):
    _plan(plan)
    plan.update_step(run_id="r1", step_id="s1", status="completed")
    diag = plan.diagnose(failed_step={"id": "s2", "title": "write module", "args": {}},
                        outcome={"status": "failed", "error": "python: command not found"})
    assert diag["kind"] == "missing_binary"
    out = plan.replan(run_id="r1", failed_step_id="s2", diagnosis=diag)
    loaded = plan.load_plan("r1")
    by_id = {s["id"]: s for s in loaded["steps"]}
    assert by_id["s1"]["status"] == "completed", "successful steps must not be repeated"
    assert by_id["s2"]["status"] == "failed"
    repairs = [s for s in loaded["steps"] if s["id"].startswith("repair-")]
    assert repairs, "a repair step must be inserted"
    assert int(loaded.get("revision") or 1) > 1
    assert plan.revisions("r1")


def test_replan_rejects_unknown_run(plan):
    import pytest
    with pytest.raises(KeyError):
        plan.replan(run_id="nope", failed_step_id="x", diagnosis={"kind": "unknown"})


def test_mark_stale_running_recovers_crashed_steps(plan):
    _plan(plan)
    plan.update_step(run_id="r1", step_id="s1", status="running")
    recovered = plan.mark_stale_running(max_age_seconds=0)
    assert recovered, "a step left running by a crash must be reset"
    statuses = {s["id"]: s["status"] for s in plan.load_plan("r1")["steps"]}
    assert statuses["s1"] in ("pending", "interrupted", "failed")
    assert plan.resumable() is not None


def test_set_status_and_stats(plan):
    _plan(plan)
    plan.set_status("r1", "completed")
    assert plan.load_plan("r1")["status"] == "completed"
    assert plan.stats()["plans"] >= 1


# ---------------------------------------------------------------- verifier
def test_verifier_failed_on_tool_error():
    from app.nextgen.verifier import verify_step_result, FAILED
    out = verify_step_result(step={"id": "s", "tool_name": "terminal_execute"},
                             outcome={"status": "failed", "error": "exit 1"})
    assert out["status"] == FAILED and out["checks"][0]["ok"] is False


def test_verifier_verified_when_file_exists(tmp_path):
    from app.nextgen.verifier import verify_step_result, VERIFIED
    f = tmp_path / "made.py"
    f.write_text("print('hi')\n")
    out = verify_step_result(step={"id": "s", "tool_name": "file_write"},
                             outcome={"status": "completed", "output": {"path": str(f)}},
                             criteria=["create made.py"])
    assert out["status"] in (VERIFIED, "PARTIALLY_VERIFIED")
    assert any(c["ok"] for c in out["checks"])


def test_verifier_unverified_for_claims_without_evidence():
    from app.nextgen.verifier import verify_step_result, UNVERIFIED
    out = verify_step_result(step={"id": "s", "tool_name": "answer"},
                             outcome={"status": "completed", "content": "همه چیز انجام شد ✅"})
    assert out["status"] in (UNVERIFIED, "PARTIALLY_VERIFIED")


def test_verifier_detects_syntax_error(tmp_path):
    from app.nextgen.verifier import verify_step_result
    bad = tmp_path / "broken.py"
    bad.write_text("def f(:\n    pass\n")
    out = verify_step_result(step={"id": "s", "tool_name": "file_write"},
                             outcome={"status": "completed", "output": {"path": str(bad)}})
    assert out["status"] != "VERIFIED"
    assert any("syntax" in str(c.get("check", "")).lower() or "syntax" in str(c.get("detail", "")).lower()
               for c in out["checks"]) or out["status"] == "FAILED"


def test_task_level_verification():
    from app.nextgen.verifier import verify_task_result
    out = verify_task_result(step_results=[
        {"status": "VERIFIED", "step_id": "s1"},
        {"status": "UNVERIFIED", "step_id": "s2"},
    ])
    assert out["status"] in ("PARTIALLY_VERIFIED", "UNVERIFIED")


# ------------------------------------------------ false-alarm regressions (real bug)
def _ws(tmp_path, monkeypatch):
    from app.core import config
    from app.nextgen import verifier as v
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path, raising=False)
    v._FIND_CACHE.clear()
    return tmp_path


def test_answer_mentioning_workspace_files_is_not_a_failure(tmp_path, monkeypatch):
    """The reported bug: an answer listing workspace files made the task "failed"."""
    ws = _ws(tmp_path, monkeypatch)
    (ws / "projects" / "main").mkdir(parents=True)
    (ws / "projects" / "main" / "main.py").write_text("print('hi')\n")
    (ws / "projects" / "main" / "README.md").write_text("# hi\n")
    from app.nextgen.verifier import verify_step_result
    out = verify_step_result(
        step={"id": "s", "tool_name": "answer"},
        outcome={"status": "completed",
                 "content": "در ورک‌اسپیس این‌ها را داریم:\n- main.py\n- README.md\n- Node.js\n- package.json"})
    assert out["status"] != "FAILED", out
    assert not [c for c in out["checks"] if not c["ok"] and not c["check"].startswith("mentioned_")]


def test_nested_workspace_file_is_found_not_reported_missing(tmp_path, monkeypatch):
    ws = _ws(tmp_path, monkeypatch)
    (ws / "projects" / "main").mkdir(parents=True)
    (ws / "projects" / "main" / "main.py").write_text("x = 1\n")
    from app.nextgen.verifier import verify_step_result
    out = verify_step_result(step={"id": "s", "tool_name": "answer"},
                             outcome={"status": "completed", "content": "فایل main.py آماده است"})
    exists = [c for c in out["checks"] if c["check"] == "file_exists"]
    assert exists and all(c["ok"] for c in exists), out["checks"]
    assert any("workspace search" in c["detail"] for c in exists)


def test_library_names_are_not_treated_as_files(tmp_path, monkeypatch):
    _ws(tmp_path, monkeypatch)
    from app.nextgen.verifier import _scan_paths
    assert _scan_paths("با Node.js و Next.js و Vue.js کار می‌کنیم") == []
    assert _scan_paths("فایل app.py را بساز") == ["app.py"]


def test_claimed_output_that_does_not_exist_still_fails(tmp_path, monkeypatch):
    _ws(tmp_path, monkeypatch)
    from app.nextgen.verifier import verify_step_result, FAILED
    out = verify_step_result(step={"id": "s", "tool_name": "file_write"},
                             outcome={"status": "completed", "output": {"path": "nope/missing.py"}})
    assert out["status"] == FAILED, out


def test_duplicate_file_reasons_are_collapsed(tmp_path, monkeypatch):
    _ws(tmp_path, monkeypatch)
    from app.nextgen.verifier import verify_step_result
    out = verify_step_result(step={"id": "s", "tool_name": "answer"},
                             outcome={"status": "completed",
                                      "content": "main.py main.py src/main.py همین‌جا هست"})
    keys = [c["detail"] for c in out["checks"] if c["check"].startswith("mentioned_")]
    assert len(keys) <= 2, out["checks"]


def test_task_is_not_failed_by_unproven_steps():
    from app.agent.verifier import verify_task
    import asyncio
    res = asyncio.run(verify_task({"id": "t", "artifacts": []}, [
        {"id": "s1", "verified": True, "verification_status": "VERIFIED"},
        {"id": "s2", "verified": False, "verification_status": "UNVERIFIED",
         "verification_reason": "no automatic check applies"},
        {"id": "s3", "verified": False, "verification_status": "PARTIALLY_VERIFIED",
         "verification_reason": "mentioned_file_exists: missing: x"},
    ]))
    assert res["passed"] is True, res
    assert res["failed"] == []
    assert res["notes"]


def test_task_failure_reasons_are_deduped():
    from app.agent.verifier import verify_task
    import asyncio
    same = "file_exists: missing: /w/main.py"
    res = asyncio.run(verify_task({"id": "t", "artifacts": []}, [
        {"id": "s1", "verified": False, "verification_status": "FAILED", "verification_reason": same},
        {"id": "s2", "verified": False, "verification_status": "FAILED", "verification_reason": same},
        {"id": "s3", "verified": False, "verification_status": "FAILED", "verification_reason": same},
    ]))
    assert res["passed"] is False
    assert len(res["failed"]) == 1, res["failed"]
