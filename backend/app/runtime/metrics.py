"""Per-(model × artifact_type) execution metrics (clause 16).

Tracks askRate, refusalRate, stubRate, formatViolationRate. Router sorts by them.
"""
from __future__ import annotations

import json
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.core import config

METRICS_FILE = config.DATA_DIR / "runtime_metrics.json"
KEYS = ("askRate", "refusalRate", "stubRate", "formatViolationRate")


class MetricsStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._counts: dict[tuple[str, str], dict[str, int]] = defaultdict(
            lambda: {"total": 0, "ask": 0, "refusal": 0, "stub": 0, "format_violation": 0}
        )
        self._load()

    def _load(self) -> None:
        try:
            if METRICS_FILE.is_file():
                for k, v in json.loads(METRICS_FILE.read_text(encoding="utf-8")).items():
                    model, at = k.split("::", 1)
                    self._counts[(model, at)].update({kk: int(vv) for kk, vv in v.items()})
        except Exception:
            pass

    def _save(self) -> None:
        try:
            METRICS_FILE.parent.mkdir(parents=True, exist_ok=True)
            METRICS_FILE.write_text(
                json.dumps({f"{m}::{a}": c for (m, a), c in self._counts.items()}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def record(self, model: str, artifact_type: str, *,
               asked: bool = False, refusal: bool = False,
               stub: bool = False, format_violation: bool = False) -> None:
        key = (str(model or "unknown"), str(artifact_type or "answer"))
        with self._lock:
            c = self._counts[key]
            c["total"] += 1
            c["ask"] += int(asked)
            c["refusal"] += int(refusal)
            c["stub"] += int(stub)
            c["format_violation"] += int(format_violation)
            self._save()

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
                    "samples": c["total"],
                }
            return out

    def router_penalty(self, model: str, artifact_type: str = "") -> float:
        r = self.rates(model, artifact_type)
        if not r["samples"]:
            return 0.0
        # Higher ask/refusal/stub/format-violation rates → lower router score.
        return 2.0 * (0.35 * r["askRate"] + 0.35 * r["refusalRate"]
                      + 0.2 * r["stubRate"] + 0.1 * r["formatViolationRate"])


metrics = MetricsStore()
