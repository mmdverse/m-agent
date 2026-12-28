"""Regression tests for failed tool results and long-running task diagnostics."""
from __future__ import annotations

import json

import pytest

from app.agent.executor import _infer_args
from app.core import config
from app.tools.registry import registry


def test_planner_tool_arguments_recover_clone_url_and_project():
    request = "این پروژه را کلون کن https://github.com/mmdverse/parsiux"
    clone = _infer_args("git_clone", {"repo_url": "", "target": ""}, "Clone a repository", request)
    assert clone["repo_url"] == "https://github.com/mmdverse/parsiux"
    assert clone["target"] == "projects/parsiux"
    inspect = _infer_args("project_inspect", {"project": ""}, "Inspect Project", request)
    assert inspect["project"] == "parsiux"
    qualified = _infer_args("project_inspect", {"project": "projects/parsiux"}, "Inspect Project", request)
    assert qualified["project"] == "projects/parsiux"


@pytest.mark.asyncio
async def test_registry_does_not_turn_failed_terminal_into_success(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path)
    result = await registry.execute(
        "terminal_execute", {"command": "exit 7"},
        ctx={"run_id": "run-status-test", "agent_id": "test"},
    )
    assert result["status"] == "failed"
    assert result["output"]["exit_code"] == 7
    assert result["error"]
    assert "exit code 7" in result["error"]
    # The structured output remains available for diagnostics and the model.
    assert json.dumps(result["output"])
