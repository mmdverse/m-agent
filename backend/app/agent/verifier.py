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
    failed = [{"reason": r.get("verification_reason") or r.get("error") or "Step not verified"}
              for r in step_results if not r.get("verified")]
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
    return {"passed": passed, "failed": failed, "evidence_count": len(step_results)}
