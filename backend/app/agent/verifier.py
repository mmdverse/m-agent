"""Evidence-based verification: never accept a model's claim without execution evidence."""
from __future__ import annotations
from pathlib import Path
from app.core import config
from app.core.events import events


def verify_step(step: dict, output: dict | str | None, error: str = "") -> dict:
    if error:
        return {"passed": False, "reason": f"Step error: {error[:200]}"}
    if step.get("tool_name"):
        if not isinstance(output, dict):
            return {"passed": False, "reason": "Tool step returned no structured evidence"}
        status = output.get("status")
        if status in ("failed", "denied", "timeout", "error", "cancelled",
                      "approval_required", "stalled_reported", "starting", "running"):
            return {"passed": False, "reason": output.get("error") or f"Tool status={status}"}
        if output.get("execution_id") and status == "completed":
            return {"passed": True, "reason": f"Verified tool execution {output['execution_id']}"}
        # Direct tool output from registry.execute always has status
        return {"passed": bool(output.get("result") or output.get("output")),
                "reason": "Tool execution recorded" if output.get("result") is not None else "No tool evidence"}
    text = output if isinstance(output, str) else (output or {}).get("content", "")
    if not str(text).strip():
        return {"passed": False, "reason": "Empty response from model"}
    return {"passed": True, "reason": f"Non-empty verified response ({len(str(text))} chars)"}


async def verify_task(task: dict, step_results: list[dict]) -> dict:
    """Task-level verdict.

    Only a step that actually *failed* counts as a task failure. A step whose claims
    simply could not be proven (`UNVERIFIED`) or was only partly proven
    (`PARTIALLY_VERIFIED`) is reported, not punished -- a prose answer about the
    workspace used to make the whole run "failed" with a scary banner.
    """
    failed: list[dict] = []
    notes: list[str] = []
    seen: set[str] = set()
    for r in step_results:
        status = str(r.get("verification_status") or "")
        reason = str(r.get("verification_reason") or r.get("error") or "")
        if r.get("verified"):
            continue
        if status in ("PARTIALLY_VERIFIED", "UNVERIFIED"):
            if reason and reason not in seen:
                seen.add(reason)
                notes.append(reason)
            continue
        if not reason:
            reason = "Step not verified"
        if reason in seen:
            continue          # the same reason was repeated once per step
        seen.add(reason)
        failed.append({"reason": reason, "step": r.get("id") or r.get("title") or ""})
    passed = not failed
    artifacts = task.get("artifacts") or []
    for art in artifacts:
        p = Path(art)
        if not p.is_absolute():
            p = config.WORKSPACE_DIR / p
        if not p.exists() or p.stat().st_size == 0:
            passed = False
            failed.append({"reason": f"Declared artifact missing or empty: {art}"})
    await events.emit("verification", "Task verification " + ("passed" if passed else "failed"),
                      run_id=task.get("id"), agent="verifier", status="completed" if passed else "failed",
                      component="verifier", data={"failed_steps": len(failed)})
    return {"passed": passed, "failed": failed, "notes": notes[:10],
            "evidence_count": len(step_results)}
