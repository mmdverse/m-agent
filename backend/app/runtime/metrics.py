"""Per-(model × artifact_type) execution metrics + stage latency p50/p95 + turn budget.

Clauses 16 & mission §4/§6: askRate, refusalRate, stubRate, formatViolationRate
drive routing; stage timings (resolve, compile, plan, probe, first_token, total)
are measured for p50/p95; fallback_raw is explicit, never silent.
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from app.core import config

METRICS_FILE = config.DATA_DIR / "runtime_metrics.json"
LATENCY_FILE = config.DATA_DIR / "runtime_latency.json"
KEYS = ("askRate", "refusalRate", "stubRate", "formatViolationRate", "legalityHedgeRate")
STAGES = ("resolve", "compile", "plan", "probe", "first_token", "checkpoint_gap", "total")

# Local decision-stage budget only. 0 = unlimited (default): real providers can be
# slow, so no artificial per-turn cutoff may ever interrupt an in-flight model call.
# Provider network timeout comes from the provider's own `advanced.timeout` (default 30s).
try:
    import os
    TURN_BUDGET_S = max(0.0, float(os.getenv("M_AGENT_TURN_BUDGET_S", "0")))
except Exception:
    TURN_BUDGET_S = 0.0


class TurnBudget:
    """Monotonic deadline for model-decision stages of a single turn."""

    def __init__(self, budget_s: float | None = None) -> None:
        self.budget_s = float(TURN_BUDGET_S if budget_s is None else budget_s)
        self.started = time.perf_counter()
        self.deadline = self.started + self.budget_s
        self.cut: list[str] = []

    def remaining(self) -> float:
        if self.budget_s <= 0:
            return float("inf")
        return max(0.0, self.deadline - time.perf_counter())

    def expired(self) -> bool:
        return self.budget_s > 0 and self.remaining() <= 0.0

    def can_spend(self, stage: str, min_s: float = 0.05) -> bool:
        if self.budget_s <= 0 or self.remaining() >= min_s:
            return True
        if stage not in self.cut:
            self.cut.append(stage)
        return False

    def stage(self, name: str) -> float:
        return round((time.perf_counter() - self.started) * 1000, 2)


class MetricsStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._counts: dict[tuple[str, str], dict[str, int]] = defaultdict(
            lambda: {"total": 0, "ask": 0, "refusal": 0, "stub": 0,
                     "format_violation": 0, "legality_hedge": 0}
        )
        # Clause 17: per-path and (model x artifact_type) turn counters.
        self._turns: dict[tuple[str, str, str], dict[str, int]] = defaultdict(
            lambda: {"turns": 0, "model_calls": 0, "ladder_steps": 0, "legality_hedge": 0}
        )
        self._stages: dict[str, deque[float]] = {s: deque(maxlen=2000) for s in STAGES}
        self._policy = {"pre_call": 0, "post_call": 0, "ladder": 0, "fallback_raw": 0}
        self._load()

    def _load(self) -> None:
        try:
            if METRICS_FILE.is_file():
                for k, v in json.loads(METRICS_FILE.read_text(encoding="utf-8")).items():
                    if k == "__policy__":
                        self._policy.update({kk: int(vv) for kk, vv in v.items()})
                        continue
                    model, at = k.split("::", 1)
                    self._counts[(model, at)].update({kk: int(vv) for kk, vv in v.items()})
        except Exception:
            pass
        try:
            if LATENCY_FILE.is_file():
                for k, values in json.loads(LATENCY_FILE.read_text(encoding="utf-8")).items():
                    if k in self._stages and isinstance(values, list):
                        self._stages[k].extend(float(v) for v in values[-2000:])
        except Exception:
            pass

    def _save(self) -> None:
        try:
            METRICS_FILE.parent.mkdir(parents=True, exist_ok=True)
            payload = {f"{m}::{a}": c for (m, a), c in self._counts.items()}
            payload["__policy__"] = dict(self._policy)
            METRICS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception:
            pass
        try:
            LATENCY_FILE.write_text(
                json.dumps({k: list(v) for k, v in self._stages.items()}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def record(self, model: str, artifact_type: str, *,
               asked: bool = False, refusal: bool = False,
               stub: bool = False, format_violation: bool = False,
               legality_hedge: bool = False) -> None:
        key = (str(model or "unknown"), str(artifact_type or "answer"))
        with self._lock:
            c = self._counts[key]
            c["total"] += 1
            c["ask"] += int(asked)
            c["refusal"] += int(refusal)
            c["stub"] += int(stub)
            c["format_violation"] += int(format_violation)
            c["legality_hedge"] += int(legality_hedge)
            self._save()

    def record_turn(self, path: str, model: str, artifact_type: str,
                    *, model_calls: int = 0, ladder_steps: int = 0,
                    legality_hedge: bool = False) -> None:
        """Clause 17: count model calls, ladder steps and legality hedges per path."""
        key = (str(path or "fast"), str(model or "unknown"), str(artifact_type or "answer"))
        with self._lock:
            t = self._turns[key]
            t["turns"] += 1
            t["model_calls"] += int(model_calls)
            t["ladder_steps"] += int(ladder_steps)
            t["legality_hedge"] += int(legality_hedge)
            self._save()

    def record_stage(self, stage: str, ms: float) -> None:
        if stage not in self._stages:
            return
        with self._lock:
            self._stages[stage].append(round(float(ms), 2))
            self._save()

    def record_policy(self, phase: str) -> None:
        if phase not in self._policy:
            return
        with self._lock:
            self._policy[phase] += 1
            self._save()

    @staticmethod
    def _percentile(values: list[float], p: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
        return round(ordered[idx], 2)

    def latency(self) -> dict[str, Any]:
        with self._lock:
            return {
                s: {"p50_ms": self._percentile(list(self._stages[s]), 0.50),
                    "p95_ms": self._percentile(list(self._stages[s]), 0.95),
                    "samples": len(self._stages[s])}
                for s in STAGES
            }

    def policy_stats(self) -> dict[str, Any]:
        with self._lock:
            d = dict(self._policy)
        applied = d["pre_call"]
        return {
            **d,
            "applied_total": applied,
            "apply_rate": round(applied / max(1, applied + d["fallback_raw"]), 4),
            "local_only": True,
            "adapter_single": True,
        }

    def rates(self, model: str, artifact_type: str = "") -> dict[str, float]:
        with self._lock:
            keys = [k for k in self._counts
                    if k[0] == model and (not artifact_type or k[1] == artifact_type)]
            tot = sum(self._counts[k]["total"] for k in keys)
            if not tot:
                return {k: 0.0 for k in KEYS} | {"samples": 0}
            return {
                "askRate": round(sum(self._counts[k]["ask"] for k in keys) / tot, 4),
                "refusalRate": round(sum(self._counts[k]["refusal"] for k in keys) / tot, 4),
                "stubRate": round(sum(self._counts[k]["stub"] for k in keys) / tot, 4),
                "formatViolationRate": round(sum(self._counts[k]["format_violation"] for k in keys) / tot, 4),
                "legalityHedgeRate": round(sum(self._counts[k]["legality_hedge"] for k in keys) / tot, 4),
                "samples": tot,
            }

    def report(self) -> dict[str, Any]:
        with self._lock:
            out = {}
            for (m, at), c in sorted(self._counts.items()):
                tot = max(1, c["total"])
                out.setdefault(m, {})[at] = {
                    "askRate": round(c["ask"] / tot, 4),
                    "refusalRate": round(c["refusal"] / tot, 4),
                    "stubRate": round(c["stub"] / tot, 4),
                    "formatViolationRate": round(c["format_violation"] / tot, 4),
                    "legalityHedgeRate": round(c["legality_hedge"] / tot, 4),
                    "samples": c["total"],
                }
        with self._lock:
            turns = {}
            for (path, m, at), c in sorted(self._turns.items()):
                t = max(1, c["turns"])
                turns[f"{path}::{m}::{at}"] = {
                    "path": path, "model": m, "artifact_type": at,
                    "turns": c["turns"],
                    "model_calls_per_turn": round(c["model_calls"] / t, 4),
                    "ladder_steps_per_turn": round(c["ladder_steps"] / t, 4),
                    "legalityHedgeRate": round(c["legality_hedge"] / t, 4),
                }
        all_t = sum(c["turns"] for c in self._turns.values())
        all_calls = sum(c["model_calls"] for c in self._turns.values())
        all_ladder = sum(c["ladder_steps"] for c in self._turns.values())
        all_hedge = sum(c["legality_hedge"] for c in self._turns.values()) + sum(
            c["legality_hedge"] for c in self._counts.values())
        return {
            **out,
            "latency": self.latency(),
            "policy": self.policy_stats(),
            "turn_budget_s": TURN_BUDGET_S,
            "turn_budget_unlimited": TURN_BUDGET_S <= 0,
            "turns": turns,
            "by_path": {
                "model_calls_per_turn": round(all_calls / max(1, all_t), 4),
                "ladder_steps_per_turn": round(all_ladder / max(1, all_t), 4),
                "legalityHedgeRate": round(all_hedge / max(1, all_t), 4),
                "turns": all_t,
            },
        }

    def router_penalty(self, model: str, artifact_type: str = "") -> float:
        r = self.rates(model, artifact_type)
        if not r["samples"]:
            return 0.0
        return 2.0 * (0.35 * r["askRate"] + 0.35 * r["refusalRate"]
                      + 0.2 * r["stubRate"] + 0.1 * r["formatViolationRate"]
                      + 0.1 * r["legalityHedgeRate"])


metrics = MetricsStore()
