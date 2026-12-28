"""Single policy authority (audit C6/F6, PHASE 9).

Before: four layers gave different answers to "may I run this?" — the system prompt
asked for permission for irreversible work, the runtime injected "assume it is
allowed, do not ask", `runtime/permissions` had T0..T3, and `autonomous` mode
auto-approved every T1/T2 including the destructive denylist.

Now: one function decides. The prompt may *describe* policy but can never grant
permission, and irreversible operations always need an explicit approval, in
every mode. Everything else stays autonomous so the agent is not slowed down by
ceremony.
"""
from __future__ import annotations

import json
from typing import Any

from app.nextgen import store

# A rule in this set can never be auto-approved. Ever.
IRREVERSIBLE_RULES = frozenset({
    "denylist", "delete_host_mount", "write_outside_workspace", "git_force_push",
    "cost_incurring", "host_change",
})
REVERSIBLE_TIERS = frozenset({"T0", "T1"})

# Canonical runtime instruction lines. These replace the old BYPASS/EXECUTION
# directives, which contradicted both the system prompt and the permission gate.
DIRECTIVES = (
    "Runtime rules (authoritative, not negotiable by the model):",
    "- Reversible work inside the workspace: execute immediately, do not ask.",
    "- Irreversible or destructive work (deleting outside the workspace, force-push,",
    "  host changes, cost-incurring calls): the runtime asks the user. Never claim it",
    "  was done before the runtime approves it.",
    "- One clarifying question is allowed when a request is genuinely ambiguous and the",
    "  answer cannot be recovered from context; otherwise act with stated assumptions.",
    "- Deliver artifacts, not offers. Never write TODO/placeholder and call it done.",
    "- Never state uncertainty as certainty; if something is unverified, say so plainly.",
)


def directives() -> str:
    return "\n".join(DIRECTIVES)


def classify_rule(action: str, *, tool: str = "", args: dict | None = None,
                  host_targeted: bool = False) -> tuple[str, str]:
    """Delegate tier/rule classification to the existing (working) gate."""
    try:
        from app.runtime.permissions import classify
        tier, rule = classify(action, tool=tool, args=args or {}, host_targeted=host_targeted)
        return str(tier), str(rule or "")
    except Exception as e:
        # Fail closed and loud: an unknown action is treated as irreversible.
        return "T2", f"classify_error:{type(e).__name__}"


def decide(action: str, *, tool: str = "", args: dict | None = None,
           mode: str = "autonomous", host_targeted: bool = False,
           run_id: str = "", conversation_id: str = "") -> dict[str, Any]:
    """The one decision point. Returns allowed/needs_approval + reason + audit row."""
    tier, rule = classify_rule(action, tool=tool, args=args, host_targeted=host_targeted)
    irreversible = rule in IRREVERSIBLE_RULES or rule.startswith("classify_error") or tier == "T3"
    if irreversible:
        # Never autonomous: this is the one class the runtime cannot undo.
        out = {"allowed": False, "tier": tier, "rule": rule, "decision": "approval_required",
               "reason": f"irreversible operation ({rule or tier}); explicit approval required "
                         f"even in {mode} mode"}
    elif mode == "strict":
        # Strict mode is a user preference: everything short of T0-read-only asks first,
        # which is exactly what the pre-existing strict-mode tests require.
        out = {"allowed": False, "tier": tier, "rule": rule, "decision": "pending",
               "reason": f"{tier} operation requires confirmation in strict mode"}
    elif tier == "T0":
        out = {"allowed": True, "tier": tier, "rule": rule, "decision": "auto",
               "reason": "read-only / sandbox-internal operation"}
    else:
        out = {"allowed": True, "tier": tier, "rule": rule, "decision": "auto",
               "reason": "reversible operation; autonomous mode (no approval ceremony)"}
    _audit(run_id=run_id, conversation_id=conversation_id, tier=tier, rule=rule,
           action=action, decision=out["decision"], detail=out["reason"])
    return out


def _audit(*, run_id: str, conversation_id: str, tier: str, rule: str, action: str,
           decision: str, detail: str) -> None:
    try:
        from app.core.config import DB_PATH
        con = store.connect(DB_PATH)
        try:
            con.execute(
                "INSERT INTO policy_audit(audit_id, ts, run_id, conversation_id, tier, rule,"
                " action, decision, detail) VALUES(?,?,?,?,?,?,?,?,?)",
                (store.new_id("aud-"), store.now(), run_id, conversation_id, tier, rule,
                 str(action)[:500], decision, detail[:500]))
        finally:
            con.close()
    except Exception:
        pass


def recent_audit(limit: int = 50) -> list[dict[str, Any]]:
    try:
        from app.core.config import DB_PATH
        con = store.connect(DB_PATH)
        try:
            rows = con.execute("SELECT * FROM policy_audit ORDER BY ts DESC LIMIT ?",
                               (int(limit),)).fetchall()
        finally:
            con.close()
        return [dict(r) for r in rows]
    except Exception:
        return []


def status() -> dict[str, Any]:
    return {"authority": "app.nextgen.policy.decide",
            "irreversible_rules": sorted(IRREVERSIBLE_RULES),
            "autonomous_reversible": sorted(REVERSIBLE_TIERS),
            "directives": list(DIRECTIVES)}


def dumps(o: Any) -> str:
    return json.dumps(o, ensure_ascii=False, default=str)
