"""Job-path checkpoints, compact digests and resume without repeating steps (clause 5).

Model calls happen only at decision points (end of job, or stall); each round
writes a checkpoint carrying a compact digest (last N lines, exit code, successful
steps). Successful steps are skipped on resume; cancellation preserves the checkpoint.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from app.core import config

CHECKPOINT_DIR = config.DATA_DIR / "jobs"


def compact_digest(text: str, *, exit_code: int | None = None,
                   completed_steps: list[str] | None = None, tail_lines: int = 8) -> dict[str, Any]:
    lines = [ln for ln in str(text or "").splitlines() if ln.strip()]
    return {
        "exit_code": exit_code,
        "successful_steps": list(completed_steps or []),
        "tail": lines[-tail_lines:],
        "chars": len(str(text or "")),
    }


class CheckpointStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else CHECKPOINT_DIR
        self._lock = threading.RLock()

    def _path(self, job_id: str) -> Path:
        return self.root / str(job_id) / "checkpoint.json"

    def save(self, job_id: str, *, step_id: str = "", status: str = "checkpoint",
             text: str = "", exit_code: int | None = None,
             completed_steps: list[str] | None = None, tail_lines: int = 8) -> dict[str, Any]:
        """Persist a checkpoint; successful steps are deduplicated and never repeated."""
        prev = self.load(job_id) or {}
        done = list(prev.get("completed_steps") or [])
        for s in (completed_steps or []):
            if s and s not in done:
                done.append(s)
        rec = {
            "job_id": job_id,
            "step_id": step_id or prev.get("step_id", ""),
            "status": status,
            "exit_code": exit_code,
            "completed_steps": done,
            "digest": compact_digest(text, exit_code=exit_code,
                                     completed_steps=done, tail_lines=tail_lines),
            "updated_at": time.time(),
            "rounds": int(prev.get("rounds") or 0) + 1,
        }
        with self._lock:
            p = self._path(job_id)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        return rec

    def load(self, job_id: str) -> dict[str, Any] | None:
        try:
            with self._lock:
                p = self._path(job_id)
                return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        except Exception:
            return None

    def resume_steps(self, job_id: str, steps: list[str]) -> list[str]:
        """Steps not yet marked successful — successful steps are never repeated."""
        cp = self.load(job_id) or {}
        done = set(cp.get("completed_steps") or [])
        return [s for s in steps if s not in done]

    def mark_cancel(self, job_id: str, *, text: str = "") -> dict[str, Any]:
        """Cancellation keeps the checkpoint intact (never deletes it)."""
        return self.save(job_id, status="cancelled", text=text)

    def report(self, job_id: str) -> dict[str, Any]:
        return self.load(job_id) or {"job_id": job_id, "status": "none", "completed_steps": []}


checkpoints = CheckpointStore()
