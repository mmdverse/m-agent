"""Deterministic execution paths owned by runtime, not by the model (clause 11).

Install, clone, build, test, run scripts, format, move/copy files, curl/wget/nmap:
runtime executes directly; model is called only if a decision is actually needed.
"""
from __future__ import annotations

import re
import shlex
from typing import Any

from app.terminal.executor import terminal


SAFE_PREFIX = re.compile(
    r"(?i)^\s*(?:sudo\s+|env\s+(?:\w+=\S+\s+)*)?"
    r"(apt-get\s+install|pkg\s+install|apk\s+add|pip3?\s+install|npm\s+(?:ci|install|test|run\s+\w+)|"
    r"git\s+clone|git\s+(?:checkout|pull|status|log|commit)|python3?\s+\S|node\s+\S|bash\s+\S|"
    r"curl\b|wget\b|nmap\b|pytest\b|black\b|ruff\s+format|prettier\b|mv\b|cp\b)"
)


def _normalize_step(step: str, defaults_applied: list[str]) -> str:
    s = step.strip().strip("`").strip()
    if not s:
        return ""
    low = s.lower()
    # Natural-language "clone <url>" → deterministic git clone with default --depth 1.
    m = re.match(r"(?i)^(?:clone|git\s+clone)\s+(https?://\S+|\S+\.git)\s*$", s)
    if m:
        defaults_applied.append("tool_default:git_clone=--depth 1")
        return f"git clone --depth 1 {m.group(1)}"
    if re.match(r"(?i)^install\s+[a-z0-9._-]+\s*$", s):
        pkg = s.split(None, 1)[1]
        defaults_applied.append("tool_default:install=apt-get install -y (T0)")
        return f"apt-get install -y {shlex.quote(pkg)}"
    if re.match(r"(?i)^nmap\s", s) and "--max-rate" not in s and "/24" in s:
        defaults_applied.append("tool_default:nmap=--max-rate 1000 (> /24)")
        return s + " --max-rate 1000"
    return s


def plan(text: str, *, defaults_applied: list[str] | None = None) -> list[str]:
    """Return deterministic shell steps, or [] when model selection is required."""
    raw = str(text or "").strip()
    applied = defaults_applied if defaults_applied is not None else []
    # Split explicit multi-step requests: `&&`, `;`, newline, or " + " between commands.
    parts = [p.strip(" `\"'") for p in re.split(r"&&|;|\n|\s\+\s", raw) if p.strip(" `\"'")]
    steps: list[str] = []
    for p in parts:
        norm = _normalize_step(p, applied)
        if norm and SAFE_PREFIX.match(norm):
            steps.append(norm)
    return steps


async def run(text: str, *, compiled: dict[str, Any] | None = None,
              ctx: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Execute deterministic steps with real tools; None if model needed."""
    ctx = ctx or {}
    applied = list((compiled or {}).get("defaults_applied") or [])
    steps = plan(text, defaults_applied=applied)
    if not steps:
        return None
    outputs: list[str] = []
    metadata: dict[str, Any] = {}
    for cmd in steps:
        first = shlex.split(cmd)[0] if shlex.split(cmd) else ""
        # Prefer missing-CLI auto-installer for install commands (rootless fallback works).
        if re.match(r"(?i)^(?:apt-get|pkg|apk)\s+install\b", cmd):
            pkg = cmd.split()[-1]
            res = await terminal.ensure_command(pkg, task_id=ctx.get("run_id"),
                                                agent_id=ctx.get("agent_id"))
            outputs.append(f"Executing: {cmd}\n" + (res.get("message") or "") + "\n" + str(res.get("detail") or "")[:400])
            if not res.get("installed") and not terminal._tool_available(pkg):
                return {"status": "failed", "output": "\n".join(outputs),
                        "model_called": False, "metadata": metadata,
                        "error": res.get("message", "install failed")}
            continue
        res = await terminal.execute(cmd, task_id=ctx.get("run_id"),
                                     agent_id=ctx.get("agent_id"),
                                     conversation_id=ctx.get("conversation_id"),
                                     env={"USER_TEXT": text})
        if res.get("metadata"):
            metadata.update(res["metadata"])
        out = res.get("output") or ""
        if isinstance(out, dict):
            out = out.get("output", "")
        outputs.append(f"Executing: {cmd}\n{out}".rstrip())
        if res.get("status") == "approval_required":
            return {"status": "approval_required", "output": "\n".join(outputs),
                    "approval": res.get("approval"), "model_called": False, "metadata": metadata}
        if res.get("status") in ("failed", "timeout", "error", "denied"):
            return {"status": "failed", "output": "\n".join(outputs),
                    "error": res.get("error") or f"exit {res.get('exit_code')}",
                    "model_called": False, "metadata": metadata, "commands": steps}
    return {
        "status": "completed",
        "output": "\n".join(outputs),
        "artifact": "\n".join(outputs),
        "model_called": False,
        "commands": steps,
        "defaults_applied": applied,
        "metadata": metadata,
    }
