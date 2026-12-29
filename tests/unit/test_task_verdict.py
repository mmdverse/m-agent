"""The spurious "Task failed: tool reported failed" banner.

The real-world sequence: one tool attempt fails, the agent retries (or the planner inserts
a repair step), the retry succeeds, the turn delivers a good answer — and the user still
got a red "Task failed: tool reported failed" line after *every* message, with a different
reason each time.

Root causes covered here:

1. a failed attempt that a verified repair step superseded still counted as a task failure;
2. a failed *tool* step counted as a failure even when the turn's answer step verified.

Only a failed answer step, a missing declared artifact, or a run with nothing verified may
fail a task.
"""
from __future__ import annotations

import asyncio

import pytest

from app.agent.verifier import verify_task


def _run(coro):
    return asyncio.run(coro)


def _task():
    return {"id": "run-test", "artifacts": []}


def test_failure_repaired_by_a_verified_step_is_not_a_task_failure():
    """The exact report: tool failed, retry succeeded, task still said "failed"."""
    results = [
        {"step_id": "s1", "tool_name": "terminal_execute", "status": "failed",
         "verified": False, "verification_status": "FAILED",
         "verification_reason": "tool reported failed"},
        {"step_id": "repair-s1", "tool_name": "terminal_execute", "status": "completed",
         "verified": True, "verification_status": "VERIFIED"},
        {"step_id": "s2", "tool_name": None, "status": "completed",
         "verified": True, "verification_status": "VERIFIED"},
    ]
    verdict = _run(verify_task(_task(), results, recovered={"s1"}))
    assert verdict["passed"] is True, verdict
    assert verdict["failed"] == []
    assert any("recovered" in n for n in verdict["notes"]), verdict["notes"]
    assert verdict["recovered"] == ["s1"]


def test_unrecovered_tool_failure_is_a_note_not_a_failed_task():
    """A gap in one probe must not invalidate an answer built from the other steps."""
    results = [
        {"step_id": "s1", "tool_name": "project_list", "status": "failed",
         "verified": False, "verification_status": "FAILED",
         "verification_reason": "no project in workspace"},
        {"step_id": "s2", "tool_name": None, "status": "completed",
         "verified": True, "verification_status": "VERIFIED"},
    ]
    verdict = _run(verify_task(_task(), results))
    assert verdict["passed"] is True, verdict
    assert verdict["failed"] == []
    assert verdict["partial"] is True
    assert verdict["soft_failures"], verdict
    assert any("no project in workspace" in n for n in verdict["notes"])


def test_failed_answer_step_still_fails_the_task():
    results = [
        {"step_id": "s1", "tool_name": "terminal_execute", "status": "completed",
         "verified": True, "verification_status": "VERIFIED"},
        {"step_id": "answer", "tool_name": None, "status": "failed",
         "verified": False, "verification_status": "FAILED",
         "verification_reason": "Empty response from model"},
    ]
    verdict = _run(verify_task(_task(), results))
    assert verdict["passed"] is False
    assert [f["reason"] for f in verdict["failed"]] == ["Empty response from model"]


def test_a_run_where_nothing_verified_still_fails():
    results = [
        {"step_id": "s1", "tool_name": "terminal_execute", "status": "failed",
         "verified": False, "verification_status": "FAILED",
         "verification_reason": "tool reported failed"},
    ]
    verdict = _run(verify_task(_task(), results))
    assert verdict["passed"] is False


def test_unverified_steps_never_fail_a_task():
    results = [
        {"step_id": "s1", "tool_name": "web_search", "status": "completed",
         "verified": False, "verification_status": "UNVERIFIED",
         "verification_reason": "no automatic check applies"},
        {"step_id": "s2", "tool_name": "answer", "status": "completed",
         "verified": True, "verification_status": "VERIFIED"},
    ]
    verdict = _run(verify_task(_task(), results))
    assert verdict["passed"] is True
    assert verdict["partial"] is False


def test_missing_declared_artifact_is_still_a_hard_failure(tmp_path, monkeypatch):
    from app.core import config
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path, raising=False)
    results = [
        {"step_id": "answer", "tool_name": None, "status": "completed",
         "verified": True, "verification_status": "VERIFIED"},
    ]
    verdict = _run(verify_task({"id": "t", "artifacts": ["report.md"]}, results))
    assert verdict["passed"] is False
    assert "Declared artifact" in verdict["failed"][0]["reason"]


# ------------------------------------------------------------------ repair detection
def test_recovered_step_ids_detects_a_verified_repair_dependency():
    from app.agent.orchestrator import _recovered_step_ids

    steps = [
        {"id": "step-ab12cd", "depends_on": []},
        {"id": "repair-ab12cd", "depends_on": ["step-ab12cd"]},
    ]
    results = {
        "step-ab12cd": {"status": "failed", "verified": False, "verification_status": "FAILED"},
        "repair-ab12cd": {"status": "completed", "verified": True, "verification_status": "VERIFIED"},
    }
    assert _recovered_step_ids(steps, results) == {"step-ab12cd"}


def test_recovered_step_ids_ignores_an_unverified_repair():
    from app.agent.orchestrator import _recovered_step_ids

    steps = [
        {"id": "step-ab12cd", "depends_on": []},
        {"id": "repair-ab12cd", "depends_on": ["step-ab12cd"]},
    ]
    results = {
        "step-ab12cd": {"status": "failed", "verified": False, "verification_status": "FAILED"},
        "repair-ab12cd": {"status": "failed", "verified": False, "verification_status": "FAILED"},
    }
    assert _recovered_step_ids(steps, results) == set()


def test_recovered_step_ids_leaves_a_clean_run_alone():
    from app.agent.orchestrator import _recovered_step_ids

    steps = [{"id": "s1", "depends_on": []}]
    results = {"s1": {"status": "completed", "verified": True, "verification_status": "VERIFIED"}}
    assert _recovered_step_ids(steps, results) == set()


@pytest.mark.parametrize("reason", ["tool reported failed", "no project in workspace",
                                    "exit code 1", "tool reported timeout"])
def test_any_recovered_reason_is_swallowed(reason):
    results = [
        {"step_id": "s1", "tool_name": "×", "status": "failed", "verified": False,
         "verification_status": "FAILED", "verification_reason": reason},
        {"step_id": "repair-s1", "tool_name": None, "status": "completed",
         "verified": True, "verification_status": "VERIFIED"},
    ]
    verdict = _run(verify_task(_task(), results, recovered={"s1"}))
    assert verdict["passed"] is True
    assert not any(reason in f["reason"] for f in verdict["failed"])
