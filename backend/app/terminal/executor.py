"""Real terminal execution engine with workspace jailing, timeouts, cancellation, redaction."""
from __future__ import annotations
import asyncio, os, shutil, signal, sys, time, uuid
from typing import Callable, Awaitable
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
                      task_id: str | None = None, agent_id: str | None = None,
                      on_output: Callable[[str], Awaitable[None] | None] | None = None) -> dict:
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

        # Auto-install a missing CLI once, only when permitted, then retry the real command.
        if getattr(config, "RUNTIME_AUTO_INSTALL", True) and self._is_missing_tool(command):
            installed = await self.ensure_command(command, task_id=task_id, agent_id=agent_id)
            if installed.get("installed"):
                await events.emit("runtime_tool_install", installed["message"],
                                  run_id=task_id, agent=agent_id, tool="runtime_install",
                                  status="completed", component="runtime", data=installed)
            else:
                record["install_attempt"] = installed

        proc = await self._spawn(command, workdir, clean_env, timeout)
        self._processes[exec_id] = proc
        chunks: list[str] = []
        emitted = 0
        try:
            async def _pump() -> None:
                nonlocal emitted
                assert proc.stdout is not None
                while True:
                    chunk = await proc.stdout.read(4096)
                    if not chunk:
                        break
                    piece = redact_secrets(chunk.decode("utf-8", errors="replace"))
                    chunks.append(piece)
                    if on_output:
                        res = on_output(piece)
                        if res is not None and hasattr(res, "__await__"):
                            await res
                    if "".join(chunks).count("\n") - emitted >= 8:
                        emitted = "".join(chunks).count("\n")
                        await events.emit("terminal_output", "".join(chunks)[-1500:],
                                          run_id=task_id, agent=agent_id, tool="terminal_execute",
                                          status="running", component="terminal",
                                          data={"execution_id": exec_id, "stream": True}, persist=False)
            await asyncio.wait_for(_pump(), timeout=timeout)
            await proc.wait()
            output = "".join(chunks)
            if len(output) > config.MAX_TOOL_OUTPUT:
                output = output[:config.MAX_TOOL_OUTPUT] + f"\n…[truncated {len(output) - config.MAX_TOOL_OUTPUT} chars]"
            record["output"] = output
            record["exit_code"] = proc.returncode
            record["status"] = "completed" if proc.returncode == 0 else "failed"
        except asyncio.TimeoutError:
            self._kill(proc)
            try:
                rest = await asyncio.wait_for(proc.communicate(), timeout=3)
                chunks.append(redact_secrets((rest[0] or b"").decode("utf-8", errors="replace")))
            except Exception:
                pass
            record["output"] = "".join(chunks)[:config.MAX_TOOL_OUTPUT]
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



    # --- Universal Execution Runtime helpers ---------------------------------

    @staticmethod
    def _limits() -> dict[str, int]:
        from app.core import config as cfg
        return {
            "cpu_s": max(1, int(getattr(cfg, "RUNTIME_MAX_CPU_SECONDS", 300))),
            "mem_mb": max(32, int(getattr(cfg, "RUNTIME_MAX_MEMORY_MB", 1024))),
            "file_mb": max(1, int(getattr(cfg, "RUNTIME_MAX_FILE_MB", 2048))),
        }

    @staticmethod
    def _preexec() -> Callable[[], None] | None:
        if os.name != "posix":
            return None
        lim = TerminalEngine._limits()
        try:
            import resource
        except ImportError:
            return None

        def apply() -> None:
            try:
                resource.setrlimit(resource.RLIMIT_CPU, (lim["cpu_s"], lim["cpu_s"] + 5))
            except Exception:
                pass
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE,
                                   (lim["file_mb"] * 1024 * 1024, lim["file_mb"] * 1024 * 1024))
            except Exception:
                pass
            # Address-space limits are skipped when unavailable/unreliable (e.g. Android/Termux).
            if getattr(config, "RUNTIME_LIMIT_MEMORY", True):
                try:
                    cap = lim["mem_mb"] * 1024 * 1024
                    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
                    if hard == resource.RLIM_INFINITY or hard > cap:
                        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
                except Exception:
                    pass
        return apply

    async def _spawn(self, command: str, workdir: Path, env: dict, timeout: int) -> asyncio.subprocess.Process:
        container = bool(getattr(config, "RUNTIME_CONTAINER", False))
        docker = shutil.which("docker") or shutil.which("podman")
        if container and docker:
            lim = self._limits()
            # Container-first isolation: workspace-only mount, no host root, CPU/RAM/PID caps.
            argv = [docker, "run", "--rm", "-i", "--network=host" if getattr(config, "RUNTIME_CONTAINER_NETWORK", True) else "--network=none",
                    "--cpus=2", f"--memory={lim['mem_mb']}m", "--pids-limit=128",
                    "-v", f"{workdir}:/workspace", "-w", "/workspace",
                    getattr(config, "RUNTIME_CONTAINER_IMAGE", "python:3.12-slim"),
                    "/bin/bash", "-lc", command]
            return await asyncio.create_subprocess_exec(*argv, env=env,
                                                         stdout=asyncio.subprocess.PIPE,
                                                         stderr=asyncio.subprocess.STDOUT,
                                                         start_new_session=True)
        return await asyncio.create_subprocess_exec(
            "/bin/bash", "-lc", command, cwd=str(workdir), env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True, preexec_fn=self._preexec(),
        )

    INSTALLABLE = {
        "nmap": ("nmap", None, None), "git": ("git", None, None),
        "gh": ("gh", None, None), "curl": ("curl", None, None),
        "wget": ("wget", None, None), "zip": ("zip", None, None),
        "unzip": ("unzip", None, None), "tar": ("tar", None, None),
        "ffmpeg": ("ffmpeg", None, None), "tesseract": ("tesseract", "pytesseract", None),
        "jq": ("jq", None, None), "python3": ("python", None, None),
        "node": ("nodejs", None, None), "npm": ("npm", None, None),
    }

    @classmethod
    def _install_commands(cls, tool: str) -> list[str]:
        """Return real package-manager commands for a missing CLI (open-source first)."""
        pkg = cls.INSTALLABLE
        if tool not in pkg:
            return []
        sys_pkg, pip_pkg, npm_pkg = pkg[tool]
        pm = (shutil.which("pkg") or shutil.which("apt-get") or shutil.which("apk")
              or shutil.which("dnf") or shutil.which("pacman"))
        out: list[str] = []
        if pm:
            name = os.path.basename(pm)
            if name == "pkg":
                out.append(f"yes | pkg install -y {sys_pkg}")
            elif name == "apt-get":
                out.append(f"DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq {sys_pkg}")
            elif name == "apk":
                out.append(f"apk add --no-cache {sys_pkg}")
            elif name == "dnf":
                out.append(f"dnf install -y {sys_pkg}")
            elif name == "pacman":
                out.append(f"pacman -Sy --noconfirm {sys_pkg}")
        if pip_pkg and os.path.isfile(f"{config.ROOT}/.venv/bin/pip"):
            out.append(f"{config.ROOT}/.venv/bin/pip install {pip_pkg}")
        if npm_pkg:
            out.append(f"npm install -g {npm_pkg}")
        return out

    @classmethod
    def _is_missing_tool(cls, command: str) -> bool:
        import shlex
        try:
            tokens = shlex.split(command or "")
        except ValueError:
            return False
        if not tokens:
            return False
        first = os.path.basename(tokens[0])
        return first in cls.INSTALLABLE and not shutil.which(first)

    async def ensure_command(self, command: str, *, task_id: str | None = None,
                             agent_id: str | None = None) -> dict:
        """Detect the first missing CLI in a command and install it with the right PM."""
        import re, shlex
        tokens = shlex.split(command or "")
        if not tokens:
            return {"installed": False, "message": "Empty command"}
        first = os.path.basename(tokens[0])
        if shutil.which(first):
            return {"installed": False, "message": f"{first} already available"}
        candidates = self._install_commands(first)
        if not candidates:
            return {"installed": False, "message": f"No automatic installer for '{first}'"}
        ok, reason = check_permission("execute")
        if not ok:
            return {"installed": False, "message": f"Installation blocked: {reason}"}
        from app.core.events import events as _events
        await _events.emit("runtime_install_start", f"Installing missing tool: {first}",
                           run_id=task_id, agent=agent_id, tool=first, status="running",
                           component="runtime")
        last = ""
        for cmd in candidates:
            try:
                r = await self.execute(cmd, timeout=min(600, int(getattr(config, "RUNTIME_INSTALL_TIMEOUT", 420))),
                                       task_id=task_id, agent_id=agent_id)
                last = f"{r.get('command')} -> exit {r.get('exit_code')}: {(r.get('error') or r.get('output') or '')[:300]}"
                if r.get("exit_code") == 0 and (shutil.which(first) or first == "npm"):
                    return {"installed": True, "tool": first,
                            "message": f"Installed {first} via package manager", "detail": last}
            except Exception as e:
                last = str(e)[:300]
        await _events.emit("runtime_install_error", f"Could not install {first}: {last[:200]}",
                           run_id=task_id, agent=agent_id, tool=first, status="failed",
                           component="runtime")
        return {"installed": False, "tool": first, "message": f"Failed to install {first}", "detail": last}

    @staticmethod
    def isolation_report() -> dict:
        docker = shutil.which("docker") or shutil.which("podman")
        return {
            "container_runtime": docker or "",
            "container_enabled": bool(getattr(config, "RUNTIME_CONTAINER", False) and docker),
            "container_image": getattr(config, "RUNTIME_CONTAINER_IMAGE", "python:3.12-slim"),
            "workspace_jail": str(config.WORKSPACE_DIR),
            "resource_limits": TerminalEngine._limits(),
            "uploads_directory": "uploads",
            "temp_directory": "temp",
        }


terminal = TerminalEngine()
