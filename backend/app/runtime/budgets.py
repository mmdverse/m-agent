"""Job-path time and cost budgets (clause 4).

* ``step_budget_s`` — generous per-tool budget for long operations.
* ``task_budget_s`` — default ``0`` = unlimited.
* ``idle_budget_s`` — the ONLY real time killer: N seconds with no output triggers
  exactly one retry with different parameters, then escalation, then a report.
  Elapsed time alone never kills a job that is still producing output; deadline
  auto-extends on every progress event with no cap on the number of extensions.
* ``cost_budget`` — separate from time (optional spend ceiling).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

DEFAULT_STEP_BUDGET_S = 0.0  # 0 = unlimited
DEFAULT_IDLE_BUDGET_S = 0.0   # 0 = disabled (no time-based kill)


def _env_float(name: str, default: float) -> float:
    import os
    try:
        return float(os.getenv(name, str(default)))
    except Exception:
        return default


@dataclass
class JobBudgets:
    step_budget_s: float = field(default_factory=lambda: _env_float("M_AGENT_STEP_BUDGET_S", DEFAULT_STEP_BUDGET_S))
    task_budget_s: float = field(default_factory=lambda: _env_float("M_AGENT_TASK_BUDGET_S", 0.0))
    idle_budget_s: float = field(default_factory=lambda: _env_float("M_AGENT_IDLE_BUDGET_S", DEFAULT_IDLE_BUDGET_S))
    cost_budget: float | None = None
    started_at: float = field(default_factory=time.monotonic)
    last_progress: float = field(default_factory=time.monotonic)
    retries: int = 0
    max_retries: int = 1
    escalated: bool = False
    extensions: int = 0
    cost_spent: float = 0.0
    events: list[dict[str, Any]] = field(default_factory=list)

    @property
    def task_unlimited(self) -> bool:
        return self.task_budget_s <= 0

    def progress(self, cost: float = 0.0) -> None:
        """Auto-extend while output arrives — unlimited extensions."""
        now = time.monotonic()
        self.last_progress = now
        self.extensions += 1
        if cost > 0:
            self.cost_spent += cost

    def idle_exceeded(self) -> bool:
        return self.idle_budget_s > 0 and (time.monotonic() - self.last_progress) >= self.idle_budget_s

    def elapsed(self) -> float:
        return time.monotonic() - self.started_at

    def task_exceeded(self) -> bool:
        return (not self.task_unlimited) and self.elapsed() >= self.task_budget_s

    def cost_exceeded(self) -> bool:
        return self.cost_budget is not None and self.cost_spent > self.cost_budget

    def stalled(self) -> bool:
        return self.idle_exceeded() and not self.task_exceeded()

    def decide_stall(self, command: str = "") -> dict[str, Any]:
        """One retry with different parameters → escalate → report.

        Never uses elapsed time alone as a kill reason.
        """
        if self.idle_budget_s <= 0:
            return {"action": "continue", "reason": "idle_budget_disabled"}
        if not self.idle_exceeded():
            return {"action": "continue", "reason": "progress"}
        if self.retries < self.max_retries:
            self.retries += 1
            self.last_progress = time.monotonic()
            self.events.append({"action": "retry", "attempt": self.retries,
                                "idle_s": round(self.idle_budget_s, 2), "at": round(self.elapsed(), 2)})
            return {"action": "retry", "attempt": self.retries,
                    "command": different_params(command)}
        if not self.escalated:
            self.escalated = True
            self.last_progress = time.monotonic()
            self.events.append({"action": "escalate", "at": round(self.elapsed(), 2)})
            return {"action": "escalate", "reason": "idle_budget_after_retry"}
        self.events.append({"action": "report", "at": round(self.elapsed(), 2)})
        return {"action": "report", "reason": "idle_budget_retry_and_escalation_exhausted"}

    def report(self) -> dict[str, Any]:
        return {
            "step_budget_s": self.step_budget_s,
            "task_budget_s": self.task_budget_s,
            "task_unlimited": self.task_unlimited,
            "idle_budget_s": self.idle_budget_s,
            "cost_budget": self.cost_budget,
            "cost_spent": round(self.cost_spent, 4),
            "retries": self.retries,
            "max_retries": self.max_retries,
            "escalated": self.escalated,
            "extensions": self.extensions,
            "elapsed_s": round(self.elapsed(), 2),
            "events": list(self.events),
        }


def different_params(command: str) -> str:
    """Produce a genuinely different parameter set for the single idle retry."""
    cmd = str(command or "")
    if "-sS" in cmd:
        return cmd.replace("-sS", "-sT", 1)
    if "--max-rate" in cmd:
        import re
        return re.sub(r"--max-rate\s+\d+", "--max-rate 10", cmd, count=1)
    if "-T4" in cmd:
        return cmd.replace("-T4", "-T2", 1)
    if "--depth 1" in cmd:
        return cmd
    return (cmd + " --retry-idle").strip() if cmd else cmd
