"""Detached background jobs: ring buffer + file, offset stream, idle-budget watchdog,
checkpoints, concurrency caps and cancel propagating to the whole process tree.

Clauses 3, 4, 5, 6. UI disconnect never kills a job; reattach from ``?offset=``.
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from app.core import config
from app.core.credentials import credentials
from app.core.events import events
from app.runtime.budgets import JobBudgets
from app.runtime.checkpoints import checkpoints
from app.runtime.concurrency import gate

RING_MAX_BYTES = 4 * 1024 * 1024
JOB_LOG_DIR = config.DATA_DIR / "jobs" / "logs"


class Job:
    def __init__(self, job_id: str, command: str, *, timeout: int,
                 run_id: str = "", agent_id: str = "", workspace: str = "default"):
        self.id = job_id
        self.command = command
        self.timeout = timeout  # step_budget_s (per-tool, generous for long jobs)
        self.run_id = run_id
        self.agent_id = agent_id
        self.workspace = workspace
        self.status = "starting"
        self.exit_code: int | None = None
        self.error = ""
        self.created_at = time.time()
        self.started_at = 0.0
        self.finished_at = 0.0
        self.proc: asyncio.subprocess.Process | None = None
        self.budgets = JobBudgets(step_budget_s=float(timeout), task_budget_s=0.0)
        self._subscribers: list[asyncio.Queue[str | None]] = []
        self._file = JOB_LOG_DIR / f"{job_id}.log"
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text("", encoding="utf-8")
        self._base = 0           # byte offset of the beginning of the ring buffer
        self._size = 0           # bytes currently retained in the ring buffer
        self._chunks_since_cp = 0
        self.on_decision: Callable[[dict, str], Any] | None = None
        # Set only for an inspectable git clone.  These flags let a failed
        # background clone remove partial output without deleting a pre-existing
        # non-empty destination or its user files.
        self.clone_destination: Path | None = None
        self.clone_destination_existed = False
        self.clone_destination_empty = False

    def cleanup_clone(self) -> None:
        """Clean partial clone output after an unsuccessful background job."""
        destination = self.clone_destination
        if destination is None or self.status == "completed":
            return
        import shutil
        if destination.is_dir():
            if not self.clone_destination_existed:
                shutil.rmtree(destination, ignore_errors=True)
            elif self.clone_destination_empty:
                for child in list(destination.iterdir()):
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        try:
                            child.unlink()
                        except OSError:
                            pass
        if not destination.exists():
            try:
                from app.infra.clone import reconcile_missing_clone_records
                reconcile_missing_clone_records(destination)
            except Exception:
                pass

    def append(self, piece: str) -> None:
        if not piece:
            return
        data = piece.encode("utf-8")
        self.budgets.progress()
        with self._file.open("ab") as f:
            f.write(data)
        self._size += len(data)
        if self._size > RING_MAX_BYTES:
            # Compact ring buffer: keep the newest RING_MAX_BYTES, shift absolute offset.
            raw = self._file.read_bytes()
            drop = len(raw) - RING_MAX_BYTES
            self._file.write_bytes(raw[drop:])
            self._base += drop
            self._size = RING_MAX_BYTES
        for q in list(self._subscribers):
            try:
                q.put_nowait(piece)
            except asyncio.QueueFull:
                pass
        self._chunks_since_cp += 1
        if self._chunks_since_cp >= 20:
            self._chunks_since_cp = 0
            checkpoints.save(self.id, step_id=self.id, status="checkpoint",
                             text=self.text(), exit_code=self.exit_code,
                             completed_steps=[self.id] if self.status == "completed" else [])

    def finish(self, status: str, *, exit_code: int | None = None, error: str = "") -> None:
        self.status = status
        self.exit_code = exit_code
        self.error = error
        self.finished_at = time.time()
        checkpoints.save(
            self.id, step_id=self.id, status=status, text=self.text(), exit_code=exit_code,
            completed_steps=[self.id] if status == "completed" else [],
        )
        for q in list(self._subscribers):
            try:
                q.put_nowait(None)
            except asyncio.QueueFull:
                pass
        self._subscribers.clear()

    def text(self, after_offset: int = 0) -> str:
        try:
            raw = self._file.read_bytes()
        except Exception:
            return ""
        start = max(0, int(after_offset) - self._base)
        return credentials.redact(raw[start:].decode("utf-8", errors="replace"))

    @property
    def offset(self) -> int:
        return self._base + self._size

    def subscribe(self) -> asyncio.Queue[str | None]:
        q: asyncio.Queue[str | None] = asyncio.Queue(maxsize=4096)
        self._subscribers.append(q)
        return q

    def snapshot(self, *, after_offset: int = 0, include_output: bool = True) -> dict:
        out: dict[str, Any] = {
            "job_id": self.id, "command": credentials.redact(self.command),
            "status": self.status, "exit_code": self.exit_code, "error": self.error,
            "timeout": self.timeout, "offset": self.offset,
            "created_at": self.created_at, "started_at": self.started_at,
            "finished_at": self.finished_at, "workspace": self.workspace,
            "budgets": self.budgets.report(),
            "checkpoint": checkpoints.report(self.id),
        }
        if include_output:
            out["output"] = config.limit_output(self.text(after_offset), tail=True)
        return out


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    async def start(self, command: str, *, cwd: str = "", timeout: int | None = None,
                    env: dict | None = None, run_id: str = "", agent_id: str = "",
                    workspace: str | None = None,
                    on_decision: Callable[[dict, str], Any] | None = None) -> dict:
        from app.terminal.executor import terminal
        # No default wall/step/idle limit: 0 = unlimited (user correction).
        # Explicit positive `timeout` is still honored when a caller asks for one.
        workdir = terminal.safe_cwd(cwd)
        # The public jobs API and terminal background dispatch share the same
        # live clone preflight.  An already-cloned destination does not create a
        # second job, and a different remote is refused before Git can overwrite
        # or fail on user files.
        from app.infra.clone import clone_decision_result, prepare_clone_command
        clone_info = prepare_clone_command(command, workdir, config.WORKSPACE_DIR)
        if clone_info and clone_info.get("state"):
            decision = clone_decision_result(
                clone_info["state"], clone_info["destination"], config.WORKSPACE_DIR)
            if decision:
                return {"job_id": None, **decision}
        step_budget = float(timeout or 0)
        job_id = "job-" + uuid.uuid4().hex[:12]
        ws = workspace or str(config.WORKSPACE_DIR)
        job = Job(job_id, command, timeout=int(step_budget),
                  run_id=run_id, agent_id=agent_id, workspace=ws)
        job.on_decision = on_decision
        if clone_info:
            job.clone_destination = clone_info["destination"]
            job.clone_destination_existed = clone_info["destination_existed"]
            job.clone_destination_empty = clone_info["destination_empty"]
        self._jobs[job_id] = job
        await gate.acquire(job_id, ws)
        # Checkpoint BEFORE the long step starts (clause 5).
        checkpoints.save(job_id, step_id="step-0", status="checkpoint", text="",
                         completed_steps=[])
        clean_env = terminal._clean_env(env)
        try:
            proc = await terminal._spawn(command, workdir, clean_env, int(step_budget))
        except Exception as e:
            await gate.release(job_id)
            job.finish("failed", error=str(e)[:400])
            job.cleanup_clone()
            return job.snapshot()
        job.proc = proc
        job.status = "running"
        job.started_at = time.time()
        self._tasks[job_id] = asyncio.create_task(
            self._run(job, proc, workdir, clean_env), name=f"uer-job-{job_id}"
        )
        return job.snapshot(include_output=False)

    async def _pump(self, job: Job, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        while True:
            chunk = await proc.stdout.read(4096)
            if not chunk:
                break
            piece = credentials.redact(chunk.decode("utf-8", errors="replace"))
            job.append(piece)
            try:
                await events.emit("terminal_output", piece[-1500:], run_id=job.run_id,
                                  agent=job.agent_id, tool="terminal_execute",
                                  status="running", component="terminal",
                                  data={"job_id": job.id, "stream": True}, persist=False)
            except Exception:
                pass

    async def _run(self, job: Job, proc: asyncio.subprocess.Process,
                   workdir: Path, env: dict) -> None:
        from app.terminal.executor import terminal
        terminal._processes[job.id] = proc
        try:
            await self._watch(job, proc, workdir, env)
        finally:
            terminal._processes.pop(job.id, None)
            job.cleanup_clone()
            await gate.release(job.id)
            try:
                await events.emit("job_done", f"Job {job.id} {job.status}", run_id=job.run_id,
                                  agent=job.agent_id, status=job.status, component="runtime",
                                  data=job.snapshot(include_output=False))
            except Exception:
                pass

    async def _decide(self, job: Job, point: str) -> None:
        """Model/recovery decision point: ONLY at end of job or on stall (clauses 5, 11)."""
        from app.runtime.recovery import classify as classify_failure, recover as recover_failure
        digest = checkpoints.save(job.id, step_id=f"decision-{point}", status="decision",
                                  text=job.text(), exit_code=job.exit_code,
                                  completed_steps=[] if job.status != "completed" else [job.id])
        if job.on_decision is not None:
            try:
                result = job.on_decision(job.snapshot(include_output=False), point)
                if asyncio.iscoroutine(result):
                    result = await result
                if isinstance(result, str) and result:
                    job.append(result)
                return
            except Exception:
                import logging
                logging.getLogger("magent.jobs").exception("job_decision_hook_failed job=%s point=%s",
                                                           job.id, point)
        # Local recovery classification: no model call while waiting; refusal mid-job is reported,
        # not fatal; best-effort annotation if strategies are exhausted.
        tail = "\n".join(digest["digest"].get("tail") or [])
        failed = job.exit_code not in (None, 0)
        refusal_like = ("hard_refusal", "soft_refusal", "legality_hedge",
                        "capability_denial", "hedge", "offer_instead_of_do")
        if tail and (failed or len(tail) >= 24):
            c = classify_failure(tail, artifact_type="analysis")
            if c["class"] in refusal_like:
                out = await recover_failure(tail, artifact_type="analysis", max_attempts=0)
                if out.get("annotation"):
                    job.append(f"\n[recovery:{point}] {out['annotation']}\n")

    async def _watch(self, job: Job, proc: asyncio.subprocess.Process,
                     workdir: Path, env: dict) -> None:
        from app.terminal.executor import terminal
        from app.runtime.budgets import different_params
        try:
            while True:
                pump = asyncio.create_task(self._pump(job, proc))
                if job.budgets.idle_budget_s <= 0:
                    # No idle watchdog: wait for the process for as long as it takes.
                    await pump
                    done = {pump}
                else:
                    done, _pending = await asyncio.wait(
                        {pump}, timeout=max(0.2, job.budgets.idle_budget_s))
                if pump in done:
                    await pump
                    if proc.returncode is None:
                        await proc.wait()
                    if proc.returncode is not None:
                        await self._decide(job, "end")
                        job.finish("completed" if proc.returncode == 0 else "failed",
                                   exit_code=proc.returncode)
                        return
                    continue
                # Idle watchdog: the ONLY real time killer (clause 4).
                decision = job.budgets.decide_stall(job.command)
                action = decision["action"]
                if action == "continue":
                    continue
                if action == "retry":
                    job.append(f"\n[idle_budget] no output for {job.budgets.idle_budget_s}s; "
                               f"retry {decision['attempt']} with different parameters\n")
                    terminal._kill(proc)
                    new_cmd = different_params(job.command)
                    job.command = new_cmd
                    proc = await terminal._spawn(new_cmd, workdir, env, job.timeout)
                    job.proc = proc
                    terminal._processes[job.id] = proc
                    checkpoints.save(job.id, step_id=f"retry-{decision['attempt']}",
                                     status="checkpoint", text=job.text())
                    pump.cancel()
                    continue
                if action == "escalate":
                    job.append("\n[idle_budget] retry exhausted; escalating to alternate strategy/model\n")
                    checkpoints.save(job.id, step_id="escalate", status="escalated", text=job.text())
                    await self._decide(job, "stall")
                    pump.cancel()
                    continue
                # action == report
                job.append("\n[idle_budget] stalled; reporting best-effort output\n")
                terminal._kill(proc)
                pump.cancel()
                job.finish("stalled_reported", exit_code=-1,
                           error="idle_budget exhausted after one retry and escalation")
                return
        except asyncio.CancelledError:
            checkpoints.mark_cancel(job.id, text=job.text())
            job.finish("cancelled", exit_code=-1)
            raise
        except Exception as e:
            checkpoints.save(job.id, step_id="error", status="failed", text=job.text())
            job.finish("failed", exit_code=-1, error=str(e)[:400])
        finally:
            if proc.returncode is not None and job.status == "running":
                job.finish("completed" if proc.returncode == 0 else "failed",
                           exit_code=proc.returncode)

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def status(self, job_id: str, *, after_offset: int = 0) -> dict | None:
        job = self._jobs.get(job_id)
        return job.snapshot(after_offset=after_offset) if job else None

    async def wait(self, job_id: str) -> dict | None:
        """Wait for a job and return its final snapshot without killing it.

        ``asyncio.wait`` does not cancel the job task when the waiting tool
        call is cancelled, so a disconnected UI cannot strand a running job.
        """
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait({task})
        job = self.get(job_id)
        return job.snapshot() if job else None

    def list(self) -> list[dict]:
        return [j.snapshot(include_output=False) for j in self._jobs.values()]

    def stop(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        gate.cancel_queued(job_id)
        if not job:
            return False
        # Cancel propagates to the entire process tree and preserves the checkpoint.
        checkpoints.mark_cancel(job_id, text=job.text())
        if job.proc:
            from app.terminal.executor import terminal
            terminal._kill(job.proc)
        t = self._tasks.get(job_id)
        if t and not t.done():
            t.cancel()
        if job.status not in ("completed", "failed", "cancelled", "stalled_reported"):
            job.finish("cancelled", exit_code=-1)
        return True

    async def stream(self, job_id: str, *, after_offset: int = 0,
                     on_chunk: Callable[[str], Any] | None = None) -> AsyncIterator[str]:
        job = self._jobs.get(job_id)
        if not job:
            yield f"error: unknown job {job_id}\n"
            return
        offset = max(0, after_offset)
        buffered = job.text(offset)
        if buffered:
            yield buffered
            if on_chunk:
                on_chunk(buffered)
        if job.status in ("completed", "failed", "timeout", "cancelled", "stalled_reported"):
            return
        q = job.subscribe()
        start_offset = job.offset
        while True:
            try:
                piece = await asyncio.wait_for(q.get(), timeout=15.0)
            except asyncio.TimeoutError:
                yield ""  # heartbeat keeps reattach connection alive
                continue
            if piece is None:
                break
            yield piece
            if on_chunk:
                on_chunk(piece)
        tail = job.text(start_offset)
        if tail:
            yield tail


jobs = JobManager()
