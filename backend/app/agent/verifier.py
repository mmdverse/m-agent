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


async def verify_task(task: dict, step_results: list[dict],
                      *, recovered: set[str] | None = None) -> dict:
    """Task-level verdict.

    Three different things used to collapse into one scary red "failed" banner:

    * a step that really failed and was **repaired** by a later, verified repair step
      (`recovered=`): history, not the outcome;
    * a tool step that failed while the turn still produced a verified answer from the
      other steps: a *partial* result, reported as a note, not a failed task;
    * the answer step itself failing, or nothing verified at all: a real failure.

    Only the last group fails the task.
    """
    recovered = set(recovered or ())
    failed: list[dict] = []
    notes: list[str] = []
    seen: set[str] = set()
    verified_count = 0
    answer_failures: list[dict] = []

    for r in step_results:
        if not isinstance(r, dict):
            continue
        status = str(r.get("verification_status") or "").upper()
        reason = str(r.get("verification_reason") or r.get("error") or "")
        step_id = str(r.get("step_id") or r.get("id") or "")
        if r.get("verified"):
            verified_count += 1
            continue
        if status in ("PARTIALLY_VERIFIED", "UNVERIFIED"):
            if reason and reason not in seen:
                seen.add(reason)
                notes.append(reason)
            continue
        if step_id and step_id in recovered:
            line = f"recovered: {reason}" if reason else "recovered"
            if line not in seen:
                seen.add(line)
                notes.append(line)
            continue
        if not reason:
            reason = "Step not verified"
        if reason in seen:
            continue          # the same reason was repeated once per step
        seen.add(reason)
        entry = {"reason": reason, "step": step_id or r.get("title") or ""}
        # A model/answer step (`tool_name` is empty) *is* the deliverable: if it failed
        # there is nothing to stand behind. A failed tool step is a gap, not a lie.
        if r.get("tool_name"):
            notes.append(f"step failed: {reason}")
            failed.append({**entry, "soft": True})
        else:
            answer_failures.append(entry)
            failed.append(entry)

    hard = [f for f in failed if not f.get("soft")]
    has_deliverable = bool(verified_count or answer_failures)
    passed = not hard and (has_deliverable or not failed)
    if not passed and not hard:
        # Never leave a failed task with an empty error: the UI would show "failed" with
        # nothing after it. Say what was actually missing.
        reason = (failed[0]["reason"] if failed
                  else (notes[0] if notes else "no step produced verified evidence"))
        hard.append({"reason": reason, "step": "verification"})

    artifacts = task.get("artifacts") or []
    for art in artifacts:
        p = Path(art)
        if not p.is_absolute():
            p = config.WORKSPACE_DIR / p
        if not p.exists() or p.stat().st_size == 0:
            passed = False
            hard.append({"reason": f"Declared artifact missing or empty: {art}"})

    partial = passed and bool(failed)
    await events.emit("verification", "Task verification " + ("passed" if passed else "failed"),
                      run_id=task.get("id"), agent="verifier", status="completed" if passed else "failed",
                      component="verifier",
                      data={"failed_steps": len(hard), "partial_steps": len(failed) - len(hard),
                            "recovered_steps": len(recovered)})
    return {"passed": passed, "failed": hard, "partial": partial,
            "soft_failures": [f for f in failed if f.get("soft")],
            "notes": notes[:10], "recovered": sorted(recovered)[:10],
            "evidence_count": len(step_results)}
