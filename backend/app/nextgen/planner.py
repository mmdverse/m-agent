"""Persistent planning + evidence-based replanning (audit A4/F9, PHASE 6).

The legacy planner produced a single JSON plan and never looked at it again: if a
step failed, the same step was re-executed from scratch and dependent steps ran
with their `depends_on` stripped.

Here a plan is a persisted object with revisions. After a failure the runtime
diagnoses the failure using the *real* tool output, keeps everything that already
succeeded, and inserts only the repair steps that are needed.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from app.nextgen import store
from app.nextgen.eventlog import EventLog

STEP_STATUSES = ("pending", "running", "completed", "failed", "skipped", "interrupted")


def _key(run_id: str) -> str:
    return hashlib.sha256(str(run_id).encode()).hexdigest()[:16]


class Planner:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        store.init(self.db_path)
        self.log = EventLog(self.db_path)

    # ------------------------------------------------------------------ write
    def save_plan(self, *, run_id: str, conversation_id: str, objective: str,
                  steps: list[dict[str, Any]], criteria: list[str] | None = None,
                  status: str = "active") -> dict[str, Any]:
        pid = "plan-" + _key(run_id)
        now = store.now()
        normalized = []
        for i, s in enumerate(steps):
            normalized.append({
                "id": s.get("id") or f"{pid}-s{i}",
                "order_index": s.get("order_index", i),
                "title": str(s.get("title") or "")[:300],
                "description": str(s.get("description") or "")[:4000],
                "agent_id": s.get("agent_id") or "main",
                "tool_name": s.get("tool_name"),
                "args": s.get("args") or {},
                "depends_on": list(s.get("depends_on") or []),
                "parallel_group": s.get("parallel_group"),
                "status": s.get("status") if s.get("status") in STEP_STATUSES else "pending",
                "attempts": int(s.get("attempts") or 0),
                "evidence": s.get("evidence") or [],
                "artifacts": s.get("artifacts") or [],
                "verification": s.get("verification") or "",
                "error": s.get("error") or "",
            })
        plan = {"plan_id": pid, "run_id": run_id, "objective": objective[:600],
                "steps": normalized, "completion_criteria": list(criteria or []),
                "created_at": now}
        con = store.connect(self.db_path)
        try:
            row = con.execute("SELECT plan_id, revision FROM plans WHERE plan_id=?", (pid,)).fetchone()
            if row:
                con.execute("UPDATE plans SET plan=?, objective=?, status=?, updated_at=?,"
                            " revision=revision+1 WHERE plan_id=?",
                            (store.dumps(plan), plan["objective"], status, now, pid))
                revision = int(row["revision"]) + 1
            else:
                con.execute(
                    "INSERT INTO plans(plan_id, run_id, conversation_id, revision, objective, status,"
                    " plan, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (pid, run_id, conversation_id, 1, plan["objective"], status,
                     store.dumps(plan), now, now))
                revision = 1
        finally:
            con.close()
        self.log.append(conversation_id=conversation_id, event_type="task_state", run_id=run_id,
                        role="system", content=f"plan v{revision}: {len(normalized)} steps",
                        payload={"plan_id": pid, "steps": [s["title"] for s in normalized][:20]})
        return {**plan, "revision": revision, "status": status}

    def load_plan(self, run_id: str) -> dict[str, Any] | None:
        con = store.connect(self.db_path)
        try:
            row = con.execute("SELECT * FROM plans WHERE run_id=? ORDER BY revision DESC LIMIT 1",
                              (str(run_id),)).fetchone()
        finally:
            con.close()
        if not row:
            return None
        plan = store.loads(row["plan"], {}) or {}
        plan.update({"plan_id": row["plan_id"], "revision": row["revision"],
                     "status": row["status"], "conversation_id": row["conversation_id"]})
        return plan

    def update_step(self, *, run_id: str, step_id: str, status: str, **fields: Any) -> dict[str, Any] | None:
        plan = self.load_plan(run_id)
        if not plan:
            return None
        for s in plan["steps"]:
            if s["id"] == step_id:
                s["status"] = status if status in STEP_STATUSES else s["status"]
                for k in ("evidence", "artifacts", "verification", "error", "attempts"):
                    if k in fields and fields[k] not in (None, ""):
                        s[k] = fields[k]
                break
        self._persist(plan)
        return plan

    def _persist(self, plan: dict[str, Any]) -> None:
        con = store.connect(self.db_path)
        try:
            con.execute("UPDATE plans SET plan=?, status=?, revision=?, updated_at=? WHERE plan_id=?",
                        (store.dumps({k: v for k, v in plan.items()
                                      if k not in ("revision", "status", "conversation_id")}),
                         plan.get("status", "active"), int(plan.get("revision") or 1),
                         store.now(), plan["plan_id"]))
        finally:
            con.close()

    # ------------------------------------------------------------------ execute order
    def ready_steps(self, plan: dict[str, Any]) -> list[dict[str, Any]]:
        done = {s["id"] for s in plan["steps"] if s["status"] == "completed"}
        failed = {s["id"] for s in plan["steps"] if s["status"] in ("failed", "skipped")}
        ready = []
        for s in plan["steps"]:
            if s["status"] != "pending":
                continue
            deps = [d for d in s.get("depends_on") or [] if d]
            if any(d in failed for d in deps):
                continue
            if all(d in done or d not in {x["id"] for x in plan["steps"]} for d in deps):
                ready.append(s)
        return ready

    # ------------------------------------------------------------------ replan
    # Ordered rules: the first kind whose pattern matches wins. Order matters --
    # "ModuleNotFoundError: No module named x" must not be read as a missing file.
    DIAGNOSIS_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("missing_binary", ("command not found", "exit code 127", "no such command",
                            "executable file not found", "is not recognized as an internal")),
        ("missing_dependency", ("no module named", "modulenotfounderror", "cannot find module",
                                "npm err! missing", "package not found", "importerror")),
        ("missing_file", ("no such file", "file not found", "does not exist",
                          "cannot open", "enoent")),
        ("permission", ("permission denied", "eacces", "operation not permitted",
                        "read-only file system")),
        ("timeout", ("timed out", "timeout", "deadline exceeded")),
        ("syntax_error", ("syntaxerror", "syntax error", "unexpected token",
                          "indentationerror", "parse error")),
        ("context_overflow", ("context length", "maximum context", "too many tokens",
                              "context_length_exceeded", "prompt is too long")),
        ("network", ("connection refused", "could not resolve", "name or service not known",
                     "network is unreachable", "ssl error", "temporary failure in name resolution")),
        ("rate_limit", ("rate limit", "429", "quota exceeded", "too many requests")),
        ("disk_full", ("no space left", "disk full")),
        ("verification_failed", ("unverified", "verification failed", "criteria not met")),
    )

    def diagnose(self, *, failed_step: dict[str, Any], outcome: dict[str, Any]) -> dict[str, Any]:
        """Classify a failure from the real tool output (no model call)."""
        err = str(outcome.get("error") or outcome.get("output") or outcome.get("content") or "")
        low = err.lower()
        kind = "unknown"
        for name, patterns in self.DIAGNOSIS_RULES:
            if any(p in low for p in patterns):
                kind = name
                break
        return {"kind": kind, "detail": err[:400],
                "tool": failed_step.get("tool_name"), "step": failed_step.get("id")}

    def replan(self, *, run_id: str, failed_step_id: str, diagnosis: dict[str, Any],
               new_steps: list[dict[str, Any]] | None = None, reason: str = "") -> dict[str, Any]:
        """Keep completed work, quarantine the failure, insert a repair step."""
        plan = self.load_plan(run_id)
        if not plan:
            raise KeyError(f"no plan for run {run_id}")
        conv = plan.get("conversation_id", "")
        old_rev = int(plan.get("revision") or 1)
        steps = plan["steps"]
        by_id = {s["id"]: s for s in steps}
        failed = by_id.get(failed_step_id)
        completed = [s for s in steps if s["status"] == "completed"]
        dependents = [s for s in steps if failed_step_id in (s.get("depends_on") or [])]

        if failed is not None:
            failed["status"] = "failed"
            failed["error"] = diagnosis.get("detail", "")[:500]
            failed["evidence"] = (failed.get("evidence") or []) + [diagnosis]

        repair_key = f"repair-{failed_step_id[-6:]}"
        repair: list[dict[str, Any]] = []
        if new_steps:
            for i, s in enumerate(new_steps):
                repair.append({**s, "id": s.get("id") or f"{repair_key}-{i}",
                               "status": "pending", "order_index": len(steps) + i,
                               "depends_on": s.get("depends_on") or [c["id"] for c in completed][-2:]})
        elif failed is not None:
            kind = diagnosis.get("kind")
            hint = {
                "missing_binary": "install the missing binary/dependency first, then retry",
                "missing_dependency": "install the missing dependency, then retry",
                "missing_file": "locate or create the missing file, then retry",
                "syntax_error": "fix the syntax error in the produced file, then retry",
                "timeout": "reduce scope / raise the timeout, then retry",
                "permission": "fix permissions or choose a writable target, then retry",
                "context_overflow": "split the step's input into smaller pieces, then retry",
                "network": "the network call failed: check connectivity/DNS, then retry",
                "rate_limit": "the provider rate-limited us: back off, then retry",
                "disk_full": "free disk space or write to another volume, then retry",
                "verification_failed": "the step reported success without evidence: re-run with a real check",
            }.get(kind, "re-read the failure, adjust the approach, then retry with new arguments")
            repair.append({
                "id": f"{repair_key}-0", "order_index": len(steps), "status": "pending",
                "title": f"Repair after {kind}: {str(failed.get('title') or '')[:120]}",
                "description": (f"The previous attempt failed. Failure class: {kind}.\n"
                                f"Evidence:\n{diagnosis.get('detail', '')[:800]}\n\n"
                                f"Action: {hint}. Do not repeat the exact same command; "
                                f"change the approach and produce real evidence of success."),
                "agent_id": failed.get("agent_id") or "main", "tool_name": None, "args": {},
                "depends_on": [s["id"] for s in completed][-2:], "parallel_group": None,
                "attempts": 0, "evidence": [], "artifacts": [], "verification": "", "error": "",
            })
        for s in dependents:
            s["depends_on"] = [d for d in (s.get("depends_on") or []) if d != failed_step_id]
            if repair:
                s["depends_on"].append(repair[-1]["id"])

        plan["steps"] = steps + repair
        plan["revision"] = old_rev + 1
        plan["status"] = "active"
        self._persist(plan)
        diff = {"kept_completed": [s["id"] for s in completed],
                "failed": failed_step_id, "inserted": [s["id"] for s in repair],
                "dependents_rewired": [s["id"] for s in dependents], "reason": reason or diagnosis.get("kind")}
        con = store.connect(self.db_path)
        try:
            con.execute("INSERT INTO plan_revisions(rev_id, plan_id, revision, reason, diff, created_at)"
                        " VALUES(?,?,?,?,?,?)",
                        (store.new_id("rev-"), plan["plan_id"], plan["revision"],
                         (reason or diagnosis.get("kind") or "replan")[:300], store.dumps(diff), store.now()))
        finally:
            con.close()
        if conv:
            self.log.plan_revision(conversation_id=conv, run_id=run_id, revision=plan["revision"],
                                   reason=(reason or diagnosis.get("kind") or "replan"), diff=diff)
        return plan

    def revisions(self, run_id: str) -> list[dict[str, Any]]:
        plan = self.load_plan(run_id)
        if not plan:
            return []
        con = store.connect(self.db_path)
        try:
            rows = con.execute("SELECT * FROM plan_revisions WHERE plan_id=? ORDER BY revision",
                               (plan["plan_id"],)).fetchall()
        finally:
            con.close()
        return [dict(r) for r in rows]

    def set_status(self, run_id: str, status: str) -> None:
        con = store.connect(self.db_path)
        try:
            con.execute("UPDATE plans SET status=?, updated_at=? WHERE run_id=?",
                        (status, store.now(), str(run_id)))
        finally:
            con.close()

    # ------------------------------------------------------------------ crash recovery
    def mark_stale_running(self, *, max_age_seconds: int = 0) -> list[dict[str, Any]]:
        """Steps left in `running` by a dead process become `interrupted` (never immortal)."""
        con = store.connect(self.db_path)
        try:
            rows = con.execute("SELECT * FROM plans WHERE status IN ('active','running')").fetchall()
        finally:
            con.close()
        touched = []
        for row in rows:
            plan = store.loads(row["plan"], {}) or {}
            changed = False
            for s in plan.get("steps") or []:
                if s.get("status") == "running":
                    s["status"] = "interrupted"
                    changed = True
                    touched.append({"run_id": row["run_id"], "step_id": s["id"],
                                    "title": s.get("title")})
            if changed:
                con = store.connect(self.db_path)
                try:
                    con.execute("UPDATE plans SET plan=?, status='interrupted', updated_at=? WHERE plan_id=?",
                                (store.dumps(plan), store.now(), row["plan_id"]))
                finally:
                    con.close()
        return touched

    def resumable(self) -> list[dict[str, Any]]:
        con = store.connect(self.db_path)
        try:
            rows = con.execute("SELECT run_id, plan_id, status, updated_at FROM plans"
                              " WHERE status IN ('interrupted','active','failed')"
                              " ORDER BY updated_at DESC LIMIT 100").fetchall()
        finally:
            con.close()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        con = store.connect(self.db_path)
        try:
            plans = con.execute("SELECT COUNT(*) FROM plans").fetchone()[0]
            revs = con.execute("SELECT COUNT(*) FROM plan_revisions").fetchone()[0]
            by_status = {r[0]: r[1] for r in con.execute(
                "SELECT status, COUNT(*) FROM plans GROUP BY status")}
        finally:
            con.close()
        return {"plans": int(plans), "revisions": int(revs), "by_status": by_status}


def json_diff(a: Any, b: Any) -> str:  # small helper for trace payloads
    return json.dumps({"before": a, "after": b}, ensure_ascii=False, default=str)[:2000]
