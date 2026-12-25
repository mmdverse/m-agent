"""Real terminal execution engine with workspace jailing, timeouts, cancellation, redaction."""
from __future__ import annotations
import asyncio, os, shutil, signal, sys, time, uuid
from pathlib import Path
from typing import Any
from app.core import config
from app.core.events import events
from app.core.security import is_destructive_command, check_permission
from app.core.credentials import credentials
def redact_secrets(t): return credentials.redact(t)
from app.database.models import ToolExecution, utcnow


class PermissionDenied(Exception):
    pass


class TerminalEngine:
    def __init__(self) -> None:
        self._processes: dict[str, asyncio.subprocess.Process] = {}
        self._history: dict[str, dict] = {}

    def safe_cwd(self, cwd: str = "") -> Path:
        base = config.WORKSPACE_DIR.resolve()
        target = (base / cwd).resolve() if cwd else base
        if not (target == base or base in target.parents):
            raise PermissionDenied("Working directory must remain inside the m-agent Workspace")
        if not target.exists():
            raise FileNotFoundError(f"Directory does not exist: {target}")
        return target

    async def execute(self, command: str, *, cwd: str = "", timeout: int | None = None,
                      env: dict | None = None, authorized_destructive: bool = False,
                      task_id: str | None = None, agent_id: str | None = None) -> dict:
        exec_id = uuid.uuid4().hex[:16]
        timeout = max(1, min(600, int(timeout or config.DEFAULT_TIMEOUT)))
        started = time.perf_counter()
        start_time = utcnow()
        record: dict[str, Any] = {
            "execution_id": exec_id, "command": redact_secrets(command), "cwd": cwd or ".",
            "start_time": start_time, "end_time": None, "exit_code": None, "output": "",
            "status": "running", "error": "",
        }
        self._history[exec_id] = record
        try:
            if is_destructive_command(command):
                ok, reason = check_permission("destructive", authorized_destructive=authorized_destructive)
                if not ok:
                    raise PermissionDenied(reason)
            else:
                ok, reason = check_permission("execute")
                if not ok:
                    raise PermissionDenied(reason)
            workdir = self.safe_cwd(cwd)
        except (PermissionDenied, FileNotFoundError) as e:
            record["status"] = "denied" if isinstance(e, PermissionDenied) else "error"
            record["error"] = str(e)
            record["end_time"] = utcnow()
            record["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return record

        # Scrub inbound secret env values
        clean_env = {k: v for k, v in (os.environ | (env or {})).items()
                     if not any(s in k.upper() for s in config.SECRET_ENV_KEYS)}
        clean_env["M_AGENT_HOME"] = str(config.ROOT)
        await events.emit("terminal_start", f"Executing: {record['command']}",
                          run_id=task_id, agent=agent_id, tool="terminal_execute",
                          status="running", component="terminal", data={"execution_id": exec_id})

        proc = await asyncio.create_subprocess_exec(
            "/bin/bash", "-lc", command,
            cwd=str(workdir), env=clean_env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        self._processes[exec_id] = proc
        try:
            raw, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            output = redact_secrets(raw.decode("utf-8", errors="replace") if raw else "")
            if len(output) > config.MAX_TOOL_OUTPUT:
                output = output[:config.MAX_TOOL_OUTPUT] + f"\n…[truncated {len(output) - config.MAX_TOOL_OUTPUT} chars]"
            record["output"] = output
            record["exit_code"] = proc.returncode
            record["status"] = "completed" if proc.returncode == 0 else "failed"
        except asyncio.TimeoutError:
            self._kill(proc)
            record["output"] = redact_secrets((await proc.communicate())[0].decode("utf-8", errors="replace") if proc.stdout else "")
            record["status"] = "timeout"
            record["error"] = f"Command exceeded {timeout}s timeout and was terminated"
            record["exit_code"] = -1
        except asyncio.CancelledError:
            self._kill(proc)
            record["status"] = "cancelled"
            record["exit_code"] = -1
            raise
        finally:
            self._processes.pop(exec_id, None)
            record["end_time"] = utcnow()
            record["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
            try:
                from app.database.models import SessionLocal
                with SessionLocal() as db:
                    db.add(ToolExecution(id=exec_id, task_id=task_id, tool_id="terminal_execute",
                                         agent_id=agent_id, arguments={"command": record["command"]},
                                         output=record["output"][:config.MAX_TOOL_OUTPUT],
                                         status=record["status"], error=record["error"],
                                         duration_ms=record["duration_ms"],
                                         started_at=start_time, finished_at=record["end_time"]))
                    db.commit()
            except Exception:
                pass
            await events.emit("terminal_done", f"Exit {record['exit_code']} ({record['duration_ms']}ms)",
                              run_id=task_id, agent=agent_id, tool="terminal_execute",
                              status=record["status"], component="terminal", data={"execution_id": exec_id})
        return record

    @staticmethod
    def _kill(proc: asyncio.subprocess.Process) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def cancel(self, execution_id: str) -> bool:
        proc = self._processes.get(execution_id)
        if not proc:
            return False
        self._kill(proc)
        return True

    def get(self, execution_id: str) -> dict | None:
        return self._history.get(execution_id)

    def list_processes(self) -> list[dict]:
        from app.core.psutil_compat import get_psutil
        psutil = get_psutil()
        me = psutil.Process()
        children = []
        for c in me.children(recursive=True):
            try:
                children.append({"pid": c.pid, "name": c.name(), "status": c.status(),
                                 "cpu_percent": c.cpu_percent(interval=0),
                                 "memory_mb": round(c.memory_info().rss / (1024 * 1024), 1)})
            except Exception:
                pass
        return children

    def stop_pid(self, pid: int) -> dict:
        from app.core.psutil_compat import get_psutil
        psutil = get_psutil()
        try:
            p = psutil.Process(pid)
            if p.pid != os.getpid() and os.getpid() not in [x.pid for x in p.parents()]:
                raise PermissionDenied("Can only stop child processes of m-agent")
            p.terminate()
            return {"stopped": True, "pid": pid}
        except (PermissionDenied, psutil.NoSuchProcess) as e:
            return {"stopped": False, "error": str(e)}


terminal = TerminalEngine()
