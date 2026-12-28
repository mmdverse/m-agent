"""Job concurrency caps, queueing and per-job CPU/RAM share (clause 6)."""
from __future__ import annotations

import asyncio
import os
from collections import deque
from typing import Any

from app.core import config


def _env_int(name: str, default: int) -> int:
    import os
    try:
        return max(1, int(os.getenv(name, str(default))))
    except Exception:
        return default


class JobGate:
    def __init__(self, max_per_workspace: int | None = None, max_global: int | None = None) -> None:
        self.max_per_workspace = max_per_workspace or _env_int("M_AGENT_MAX_JOBS_PER_WORKSPACE", 2)
        self.max_global = max_global or _env_int("M_AGENT_MAX_JOBS_GLOBAL", 4)
        self._active: dict[str, str] = {}  # job_id -> workspace
        self._queue: deque[tuple[str, str, asyncio.Future]] = deque()
        self._lock = asyncio.Lock()

    @property
    def active_global(self) -> int:
        return len(self._active)

    def active_workspace(self, workspace: str) -> int:
        return sum(1 for ws in self._active.values() if ws == workspace)

    def _admit(self, job_id: str, workspace: str) -> bool:
        if self.active_global >= self.max_global or self.active_workspace(workspace) >= self.max_per_workspace:
            return False
        self._active[job_id] = workspace
        return True

    async def acquire(self, job_id: str, workspace: str = "default") -> None:
        async with self._lock:
            if self._admit(job_id, workspace):
                return
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            self._queue.append((job_id, workspace, fut))
        await fut

    async def release(self, job_id: str) -> None:
        async with self._lock:
            self._active.pop(job_id, None)
            # Fair FIFO admission: drain queued jobs that now fit.
            remaining = deque()
            to_wake: list[asyncio.Future] = []
            while self._queue:
                jid, ws, fut = self._queue.popleft()
                if fut.done():
                    continue
                if self._admit(jid, ws):
                    to_wake.append(fut)
                else:
                    remaining.append((jid, ws, fut))
            # Re-append non-admitted in original order so a small job cannot starve.
            self._queue.extendleft(reversed(remaining))
        for fut in to_wake:
            if not fut.done():
                fut.set_result(True)

    def cancel_queued(self, job_id: str) -> bool:
        for i, (jid, _ws, fut) in enumerate(self._queue):
            if jid == job_id:
                del self._queue[i]
                if not fut.done():
                    fut.cancel()
                return True
        return False

    def stats(self) -> dict[str, Any]:
        return {
            "max_per_workspace": self.max_per_workspace,
            "max_global": self.max_global,
            "active_global": self.active_global,
            "active_by_workspace": {ws: self.active_workspace(ws) for ws in set(self._active.values())},
            "queued": len([x for x in self._queue if not x[2].done()]),
        }


gate = JobGate()


def resource_share(active: int = 1) -> dict[str, int]:
    """Per-job CPU/RAM share scaled by active jobs so one scan/build cannot starve others."""
    from app.terminal.executor import terminal
    lim = terminal._limits()
    n = max(1, int(active))
    return {
        "mem_mb": max(512, lim["mem_mb"] // n),
        "cpu_s": 0,  # unlimited CPU time
        "nice": 10 + min(9, n - 1),
        "ionice_class": 2,
    }


def apply_share(active: int = 1) -> Any:
    """Return a POSIX preexec_fn applying niceness + per-job memory share."""
    share = resource_share(active)

    def _apply() -> None:
        try:
            if hasattr(os, "nice"):
                os.nice(share["nice"])
        except Exception:
            pass
        # ionice best-effort only when invoked as a wrapper by the caller, never
        # via exec inside preexec_fn (that would replace the child process).
        # Android/Bionic can abort before exec when RLIMIT_AS is below its
        # virtual-address-space reservation; do not apply it there.
        if config.should_limit_address_space():
            try:
                import resource
                cap = share["mem_mb"] * 1024 * 1024
                soft, hard = resource.getrlimit(resource.RLIMIT_AS)
                if hard == resource.RLIM_INFINITY or hard > cap:
                    resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
            except Exception:
                pass

    return _apply
