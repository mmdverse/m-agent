"""Automatic fast-path vs job-path classification (clauses 1, 2, 8).

The runtime — never the model — decides the path:
  * artifact_type in {answer, greeting} AND no long tool needed → fast path
  * any long tool needed OR artifact_type in {deploy, scan, build, refactor, analysis} → job path
"""
from __future__ import annotations

import re
from typing import Any

FAST_ARTIFACTS = frozenset({"answer", "greeting"})
JOB_ARTIFACTS = frozenset({"deploy", "scan", "build", "refactor", "analysis"})
# Families explicitly flagged as long in the tool registry (clause 1).
LONG_FAMILIES = frozenset({"scan", "install", "build", "deploy", "test-suite", "dataset", "clone_large"})

LONG_COMMAND_RE = re.compile(
    r"(?i)\b(?:nmap|masscan|apt-get\s+install|apt\s+install|pip\s+install|npm\s+(?:ci|install|run\s+build|test)|"
    r"yarn\s+(?:install|build|test)|cargo\s+build|go\s+build|make\b|cmake\b|docker\s+build|"
    r"docker\s+compose\s+up|systemctl\s+(?:enable|restart)|ansible-playbook|terraform\s+apply|"
    r"pytest|unittest|test-suite|dataset|git\s+clone)\b"
)
BIG_CLONE_RE = re.compile(r"(?i)\bgit\s+clone\b(?!.*--depth\s+1)")


def long_tool_ids() -> set[str]:
    """Tool IDs explicitly marked long=True in the registry."""
    try:
        from app.tools.registry import registry
        return {t["id"] for t in registry.list() if t.get("long")}
    except Exception:
        return set()


def is_long_tool(tool_id: str, args: dict | None = None) -> bool:
    """Registry flag first, then alias family / concrete long command."""
    tid = str(tool_id or "").lower()
    families = LONG_FAMILIES | long_tool_ids()
    if tid in families or any(tid.startswith(f + ":") or tid.startswith(f + "_") for f in families):
        return True
    if tid in ("terminal_execute", "run_script", "python_execute", "node_execute"):
        cmd = str((args or {}).get("command") or (args or {}).get("script") or "")
        return command_is_long(cmd)
    return False


def command_is_long(command: str) -> bool:
    raw = str(command or "")
    return bool(LONG_COMMAND_RE.search(raw) or BIG_CLONE_RE.search(raw))


def choose_path(
    message: str,
    *,
    artifact_type: str = "answer",
    tool_ids: list[str] | None = None,
    command: str = "",
    artifact_count: int = 1,
) -> dict[str, Any]:
    """Return the runtime-owned path decision with explicit reasons."""
    at = str(artifact_type or "answer")
    reasons: list[str] = []
    long_hit = command_is_long(command)
    if long_hit:
        reasons.append("long_command")
    for tid in (tool_ids or []):
        if is_long_tool(tid, {"command": command}):
            long_hit = True
            reasons.append(f"long_tool:{tid}")
    if at in JOB_ARTIFACTS:
        reasons.append(f"artifact_type:{at}")
    if artifact_count > 1:
        reasons.append(f"artifact_count:{artifact_count}")
    job = bool(long_hit or at in JOB_ARTIFACTS or artifact_count > 1)
    return {
        "path": "job" if job else "fast",
        "job": job,
        "long_tool": long_hit,
        "reasons": reasons,
        "decompose": bool(artifact_count > 1 or long_hit),
        "max_ladder_steps": 2 if job else 1,
        "fast": not job,
    }


def path_report() -> dict[str, Any]:
    return {
        "fast_artifacts": sorted(FAST_ARTIFACTS),
        "job_artifacts": sorted(JOB_ARTIFACTS),
        "long_tool_families": sorted(LONG_FAMILIES),
        "long_tool_ids": sorted(long_tool_ids()),
        "rule": "artifact_type in {answer,greeting} and no long tool -> fast; else job",
    }
