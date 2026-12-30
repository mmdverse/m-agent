"""Repair-storm stopper (plan V2 C-2).

The rule, in plain words: a child knocking on a locked door should realize
after a couple of knocks that the door is LOCKED — ring the bell or use the
window, instead of knocking until night. Formally:

  * same failure CLASS + same step lineage → no new repair attempt with the
    same approach; the run moves on (remaining independent steps / final report)
  * a DIFFERENT failure class shows real progress → one more repair is allowed
  * hard cap: two repair attempts per original step, whatever the classes

This is a pure policy module so the contract is unit-testable; the orchestrator
just consults it and never inserts a step it disallows.
"""
from __future__ import annotations

from typing import Any

MAX_REPAIRS_PER_ORIGIN = 2


def decide(lineage: dict[str, Any], step_id: str, kind: str) -> dict[str, Any]:
    """Decide whether a failed step may spawn a new repair step.

    `lineage` maps repair-step-id -> {"origin": <original step id>, "kinds": [...]}
    (failure classes already seen in that lineage). It is MUTATED when a repair is
    allowed, so callers can pass the run-scoped registry straight through.
    """
    kind = str(kind or "unknown")
    entry = lineage.get(step_id)
    if entry is None:
        # An ordinary (non-repair) step failed: one repair attempt is allowed.
        return {"insert": True, "reason": "first_failure",
                "new_entry": {"origin": step_id, "kinds": [kind]}}
    origin = str(entry.get("origin") or step_id)
    seen = [str(k) for k in (entry.get("kinds") or [])]
    if kind in seen:
        return {"insert": False,
                "reason": (f"same failure class '{kind}' already had its repair attempt on "
                           f"step {origin}; no more knocking on the same locked door"),
                "new_entry": None}
    if len(seen) >= MAX_REPAIRS_PER_ORIGIN:
        return {"insert": False,
                "reason": (f"step {origin} already went through {len(seen)} different failure "
                           f"classes; a third repair attempt cannot plausibly fix it"),
                "new_entry": None}
    return {"insert": True, "reason": "different_failure_class",
            "new_entry": {"origin": origin, "kinds": seen + [kind]}}
