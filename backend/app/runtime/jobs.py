"""Background jobs with streaming output and reattach (UI disconnect safe)."""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any, AsyncIterator, Callable
from app.core import config
from app.core.credentials import credentials
from app.core.events import events


class Job:
    def __init__(self, job_id: str, command: str, *, timeout: int, run_id: str = "", agent_id: str = ""):
        self.id = job_id
        self.command = command
        self.timeout = timeout
        self.run_id = run_id
        self.agent_id = agent_id
        self.status = "starting"
        self.exit_code: int | None = None
        self.output: list[str] = []
        self.created_at = time.time()
        self.started_at = 0.0
        self.finished_at = 0.0
        self.error = ""
        self.proc: asyncio.subprocess.Process | None = None
        self._subscribers: list[asyncio.Queue[str | None]] = []

    def append(self, piece: str) -> None:
        self.output.append(piece)
        for q in list(self._subscribers):
            try:
                q.put_nowait(piece)
            except asyncio.QueueFull:
                pass

    def finish(self, status: str, *, exit_code: int | None = None, error: str = "") -> None:
        self.status = status
        self.exit_code = exit_code
        self.error = error
        self.finished_at = time.time()
        for q in list(self._subscribers):
            try:
                q.put_nowait(None)
            except asyncio.QueueFull:
                pass
        self._subscribers.clear()

    def text(self, after_offset: int = 0) -> str:
        return "".join(self.output)[after_offset:]

    @property
    def offset(self) -> int:
        return len("".join(self.output))

    def subscribe(self) -> asyncio.Queue[str | None]:
        q: asyncio.Queue[str | None] = asyncio.Queue(maxsize=4096)
        self._subscribers.append(q)
        return q

    def snapshot(self, *, after_offset: int = 0, include_output: bool = True) -> dict:
        out = {
            "job_id": self.id, "command": credentials.redact(self.command),
            "status": self.status, "exit_code": self.exit_code, "error": self.error,
            "timeout": self.timeout, "offset": self.offset,
            "created_at": self.created_at, "started_at": self.started_at,
            "finished_at": self.finished_at,
        }
        if include_output:
            out["output"] = credentials.redact(self.text(after_offset))[-config.MAX_TOOL_OUTPUT:]
        return out


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    async def start(self, command: str, *, cwd: str = "", timeout: int | None = None,
                    env: dict | None = None, run_id: str = "", agent_id: str = "") -> dict:
        from app.terminal.executor import terminal
        workdir = terminal.safe_cwd(cwd)
        wall = max(1, min(int(getattr(config, "RUNTIME_MAX_WALL_CLOCK_S", 3600)),
                          int(timeout or getattr(config, "RUNTIME_MAX_WALL_CLOCK_S", 3600))))
        job_id = "job-" + uuid.uuid4().hex[:12]
        job = Job(job_id, command, timeout=wall, run_id=run_id, agent_id=agent_id)
        self._jobs[job_id] = job
        clean_env = terminal._clean_env(env)
        try:
            proc = await terminal._spawn(command, workdir, clean_env, wall)
        except Exception as e:
            job.finish("failed", error=str(e)[:400])
            return job.snapshot()
        job.proc = proc
        job.status = "running"
        job.started_at = time.time()
        self._tasks[job_id] = asyncio.create_task(
            self._run(job, proc), name=f"uer-job-{job_id}"
        )
        return job.snapshot(include_output=False)

    async def _run(self, job: Job, proc: asyncio.subprocess.Process) -> None:
        from app.terminal.executor import terminal
        terminal._processes[job.id] = proc
        try:
            async def _pump() -> None:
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
            await asyncio.wait_for(_pump(), timeout=job.timeout)
            await proc.wait()
            job.finish("completed" if proc.returncode == 0 else "failed", exit_code=proc.returncode)
        except asyncio.TimeoutError:
            terminal._kill(proc)
            job.finish("timeout", exit_code=-1, error=f"Exceeded {job.timeout}s wall clock")
        except Exception as e:
            terminal._kill(proc)
            job.finish("failed", exit_code=-1, error=str(e)[:400])
        finally:
            terminal._processes.pop(job.id, None)
            try:
                await events.emit("job_done", f"Job {job.id} {job.status}", run_id=job.run_id,
                                  agent=job.agent_id, status=job.status, component="runtime",
                                  data=job.snapshot(include_output=False))
            except Exception:
                pass

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def status(self, job_id: str, *, after_offset: int = 0) -> dict | None:
        job = self._jobs.get(job_id)
        return job.snapshot(after_offset=after_offset) if job else None

    def list(self) -> list[dict]:
        return [j.snapshot(include_output=False) for j in self._jobs.values()]

    def stop(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job or not job.proc:
            return False
        from app.terminal.executor import terminal
        terminal._kill(job.proc)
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
        if job.status in ("completed", "failed", "timeout"):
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
        tail = job.text(start_offset)
        if tail:
            yield tail


jobs = JobManager()
