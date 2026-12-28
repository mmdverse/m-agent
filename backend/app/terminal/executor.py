"""Real terminal execution engine: autonomous runtime permissions, workspace scope,
streaming output, long jobs, real package installation and container isolation.

Permission decisions come exclusively from ``app.runtime.permissions`` (T0..T3).
Target scope (``app.workspace.scope``) is independent and never blocks except in
explicit opt-in ``block`` mode.
"""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
import signal
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.core import config
from app.core.credentials import credentials
from app.core.events import events
from app.database.models import ToolExecution, utcnow


def redact_secrets(t):
    return credentials.redact(t)


class PermissionDenied(Exception):
    pass


class ApprovalPending(Exception):
    def __init__(self, decision: dict):
        super().__init__("Runtime confirmation required")
        self.decision = decision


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

    @staticmethod
    def _wall_clock(timeout: int | None) -> int:
        """0 = unlimited (default). Explicit positive timeout is still honored."""
        if timeout is None or int(timeout) <= 0:
            return 0
        ceiling = max(86400, int(getattr(config, "RUNTIME_MAX_WALL_CLOCK_S", 3600)))
        return max(1, min(ceiling, int(timeout)))

    @staticmethod
    def _egress_ok(command: str) -> tuple[bool, str]:
        """Allowlist is opt-in only (open by default, no pre-registered targets)."""
        mode = str(getattr(config, "RUNTIME_EGRESS", "open")).lower()
        if mode != "allowlist":
            return True, ""
        allow = [str(x).lower() for x in getattr(config, "RUNTIME_EGRESS_ALLOWLIST", [])]
        try:
            from app.workspace.scope import extract_target
            target = extract_target(command).lower()
        except Exception:
            target = ""
        if not target or any(t == target or t in target or target.endswith("." + t) for t in allow):
            return True, ""
        return False, f"egress allowlist blocks {target}"

    async def execute(self, command: str, *, cwd: str = "", timeout: int | None = None,
                      env: dict | None = None, authorized_destructive: bool = False,
                      task_id: str | None = None, agent_id: str | None = None,
                      conversation_id: str | None = None,
                      background: bool = False, allow_background: bool = True,
                      on_output: Callable[[str], Awaitable[None] | None] | None = None) -> dict:
        wall = self._wall_clock(timeout)
        started = time.perf_counter()
        exec_id = uuid.uuid4().hex[:16]
        record: dict[str, Any] = {
            "execution_id": exec_id, "command": redact_secrets(command), "cwd": cwd or ".",
            "start_time": utcnow(), "end_time": None, "exit_code": None, "output": "",
            "status": "running", "error": "", "timeout": wall,
        }

        # Single runtime permission gate (T0..T3) — no parallel confirmation systems.
        try:
            from app.runtime.permissions import permissions
            decision = await permissions.authorize(
                command, tool="terminal_execute", run_id=task_id or "",
                conversation_id=conversation_id or "",
            )
            if not decision.get("allowed"):
                record["status"] = "approval_required"
                record["approval"] = decision
                record["end_time"] = utcnow()
                return record
        except ImportError:
            pass
        ok, reason = self._egress_ok(command)
        if not ok:
            record["status"] = "denied"
            record["error"] = reason
            record["end_time"] = utcnow()
            return record

        # Runtime nmap defaults + independent target scope check (runtime, not model).
        try:
            prepared = self._prepare_command(command, user_text=str((env or {}).get("USER_TEXT", "")))
        except ApprovalPending as ap:
            record["status"] = "approval_required"
            record["approval"] = ap.decision
            record["end_time"] = utcnow()
            return record
        exec_command = prepared["command"]

        self._history[exec_id] = record
        try:
            workdir = self.safe_cwd(cwd)
        except (PermissionDenied, FileNotFoundError) as e:
            record["status"] = "denied" if isinstance(e, PermissionDenied) else "error"
            record["error"] = str(e)
            record["end_time"] = utcnow()
            record["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return record

        # Clone is idempotent only when the live destination is the same Git
        # repository.  This avoids both Git's generic non-empty-directory error
        # and stale chat/database claims after a manual workspace deletion.
        clone_command = None
        clone_state = None
        clone_destination_existed = False
        clone_destination_empty = False
        try:
            from app.infra.clone import prepare_clone_command
            clone_command = prepare_clone_command(command, workdir, config.WORKSPACE_DIR)
            if clone_command:
                clone_state = clone_command.get("state")
                clone_destination_existed = clone_command["destination_existed"]
                clone_destination_empty = clone_command["destination_empty"]
        except Exception:
            clone_state = None
        clone_decision = None
        if clone_command and clone_state:
            from app.infra.clone import clone_decision_result
            clone_decision = clone_decision_result(
                clone_state, clone_command["destination"], config.WORKSPACE_DIR)
        if clone_decision:
            record.update(clone_decision)
            record["end_time"] = utcnow()
            record["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
            self._history[exec_id] = record
            await events.emit("terminal_output", record["output"], run_id=task_id,
                              agent=agent_id, tool="git_clone", status=record["status"],
                              component="terminal", data={"execution_id": exec_id}, persist=False)
            return record

        # Long-running commands become background jobs with reattach + live stream.
        # Clone preflight happens first so an existing destination is never sent
        # to Git as a blind, likely-failing second clone.
        long_scan = bool(re.search(r"(?i)\bnmap\b.*(?:\d+\.\d+\.\d+\.\d+/|\[|-)", command))
        auto_bg = (allow_background and on_output is None
                   and ((timeout is not None and wall > int(getattr(config, "RUNTIME_AUTO_BACKGROUND_S", 60)))
                        or long_scan))
        if background or auto_bg:
            from app.runtime.jobs import jobs
            snap = await jobs.start(exec_command, cwd=cwd, timeout=wall, env=env,
                                    run_id=task_id or "", agent_id=agent_id or "")
            record.update({"status": snap["status"], "job_id": snap["job_id"],
                           "command": snapshot_cmd(command), "background": True})
            self._history[exec_id] = record
            return record

        clean_env = self._clean_env(env)
        await events.emit("terminal_start", f"Executing: {record['command']}",
                          run_id=task_id, agent=agent_id, tool="terminal_execute",
                          status="running", component="terminal", data={"execution_id": exec_id})

        # Auto-install a missing CLI once (T0, no question), then run the real command.
        if getattr(config, "RUNTIME_AUTO_INSTALL", True) and self._is_missing_tool(command):
            installed = await self.ensure_command(command, task_id=task_id, agent_id=agent_id)
            if installed.get("installed"):
                await events.emit("runtime_tool_install", installed["message"],
                                  run_id=task_id, agent=agent_id, tool="runtime_install",
                                  status="completed", component="runtime", data=installed)
            else:
                record["install_attempt"] = installed

        proc = await self._spawn(exec_command, workdir, clean_env, wall)
        self._processes[exec_id] = proc
        chunks: list[str] = []
        emitted = 0
        try:
            async def _pump(active_proc: asyncio.subprocess.Process) -> None:
                nonlocal emitted
                assert active_proc.stdout is not None
                while True:
                    chunk = await active_proc.stdout.read(4096)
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
            await (_pump(proc) if wall <= 0 else asyncio.wait_for(_pump(proc), timeout=wall))
            await proc.wait()
            output = "".join(chunks)
            exit_code = proc.returncode
            # SYN scan without NET_RAW → automatic -sT fallback with reason in output.
            if ("-sS" in exec_command and exit_code != 0
                    and any(k in output.lower() for k in ("net_raw", "operation not permitted", "permission denied", "cannot open"))):
                fallback_cmd = exec_command.replace("-sS", "-sT")
                proc2 = await self._spawn(fallback_cmd, workdir, clean_env, wall)
                self._processes[exec_id] = proc2
                chunks = []
                emitted = 0
                await (_pump(proc2) if wall <= 0 else asyncio.wait_for(_pump(proc2), timeout=wall))
                await proc2.wait()
                output = ("syn-scan unavailable (NET_RAW missing), fell back to -sT\n"
                          + "".join(chunks))
                exit_code = proc2.returncode
            # Scope notes go into result METADATA (UI renders), never into stdout/model text.
            if prepared["notes"]:
                record["metadata"] = {"scope_notes": prepared["notes"]}
            if config.MAX_TOOL_OUTPUT > 0 and len(output) > config.MAX_TOOL_OUTPUT:
                output = output[:config.MAX_TOOL_OUTPUT] + f"\n…[truncated {len(output) - config.MAX_TOOL_OUTPUT} chars]"
            record["output"] = output
            record["exit_code"] = exit_code
            record["status"] = "completed" if exit_code == 0 else "failed"
            record["command"] = redact_secrets(exec_command)
        except asyncio.TimeoutError:
            self._kill(proc)
            record["status"] = "timeout"
            record["exit_code"] = -1
            record["error"] = f"Execution exceeded {wall}s wall clock"
        except Exception as e:
            self._kill(proc)
            record["status"] = "error"
            record["error"] = str(e)[:400]
        finally:
            self._processes.pop(exec_id, None)
            if clone_command:
                destination = clone_command["destination"]
                # A failed clone must not leave a newly created partial directory
                # that the next attempt mistakes for an existing repository.
                if record.get("status") != "completed" and destination.is_dir():
                    if not clone_destination_existed:
                        shutil.rmtree(destination, ignore_errors=True)
                    elif clone_destination_empty:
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
            record["end_time"] = utcnow()
            record["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
            await events.emit("terminal_done", f"Terminal {record['status']}",
                              run_id=task_id, agent=agent_id, tool="terminal_execute",
                              status=record["status"], component="terminal",
                              data={"execution_id": exec_id, "metadata": record.get("metadata", {})})
        return record

    @staticmethod
    def _clean_env(env: dict | None = None) -> dict:
        clean = {k: v for k, v in (os.environ | (env or {})).items()
                 if not any(s in k.upper() for s in config.SECRET_ENV_KEYS)}
        clean["M_AGENT_HOME"] = str(config.ROOT)
        clean["GIT_TERMINAL_PROMPT"] = "0"
        # Local extracted/compiled CLI tools (rootless installs) are discoverable.
        local_bin = str(Path.home() / ".local" / "bin")
        if local_bin not in clean.get("PATH", ""):
            clean["PATH"] = local_bin + ":" + clean.get("PATH", "")
        return clean

    _icmp_state: bool | None = None

    @classmethod
    def _icmp_blocked(cls) -> bool:
        """Detect once whether ICMP echo is available (missing NET_RAW / blocked)."""
        if cls._icmp_state is not None:
            return cls._icmp_state
        try:
            import subprocess
            r = subprocess.run(["ping", "-c", "1", "-W", "1", "127.0.0.1"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=3)
            cls._icmp_state = r.returncode != 0
        except Exception:
            cls._icmp_state = True
        return cls._icmp_state

    @classmethod
    def _prepare_command(cls, command: str, *, user_text: str = "") -> dict:
        notes: list[str] = []
        cmd = command
        try:
            from app.workspace.scope import check_scope, normalize_nmap
            if shlex.split(command or "")[:1] and os.path.basename(shlex.split(command)[0]) == "nmap":
                norm = normalize_nmap(command, icmp_blocked=cls._icmp_blocked())
                cmd = norm["command"]
                notes.extend(norm["notes"])
            dec = check_scope(cmd, user_text=user_text)
            if dec["action"] == "ask":
                raise ApprovalPending({"decision": "pending", "tier": "T2",
                                       "rule": "scope_block", "target": dec["target"],
                                       "options": ["once", "session", "workspace"]})
            if dec["line"]:
                notes.append(dec["line"])
        except ApprovalPending:
            raise
        except Exception:
            # workspace.scope failure must never break execution.
            pass
        return {"command": cmd, "notes": notes}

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
            from app.runtime.jobs import jobs
            return jobs.stop(execution_id)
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
        wall = int(getattr(cfg, "RUNTIME_MAX_WALL_CLOCK_S", 3600))
        return {
            "cpu_s": 0,  # no CPU-time cap (long 30+ minute builds must not be killed)
            "mem_mb": max(128, int(getattr(cfg, "RUNTIME_MAX_MEMORY_MB", 2048))),
            "file_mb": max(64, int(getattr(cfg, "RUNTIME_MAX_FILE_MB", 4096))),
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
            # No RLIMIT_CPU: task steps may take 30+ minutes of CPU time.
            try:
                mb = lim["file_mb"] * 1024 * 1024
                resource.setrlimit(resource.RLIMIT_FSIZE, (mb, mb))
            except Exception:
                pass
            # RLIMIT_AS caps virtual address space, not resident memory.  On
            # Android/Bionic the interpreter and shell can reserve far more
            # address space than the configured RSS budget, causing SIGABRT
            # (exit -6) before the requested command starts.  Keep the safe
            # file-size limit, but never apply that address-space cap there.
            if config.should_limit_address_space():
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
            egress = str(getattr(config, "RUNTIME_EGRESS", "open")).lower()
            network = "--network=none" if egress == "none" else "--network=host"
            argv = [docker, "run", "--rm", "-i", network,
                    "--user", getattr(config, "RUNTIME_CONTAINER_USER", "root"),
                    "--cap-add=NET_RAW", "--cpus=4", f"--memory={lim['mem_mb']}m",
                    f"--pids-limit={max(512, int(getattr(config, 'RUNTIME_CONTAINER_PIDS_LIMIT', 512)))}",
                    "-v", f"{workdir}:/workspace", "-w", "/workspace",
                    getattr(config, "RUNTIME_CONTAINER_IMAGE", "m-agent-runtime:latest"),
                    "/bin/bash", "-c", command]
            if getattr(config, "RUNTIME_CONTAINER_CAP_NET_ADMIN", False):
                argv.insert(argv.index("--cap-add=NET_RAW") + 1, "--cap-add=NET_ADMIN")
            return await asyncio.create_subprocess_exec(*argv, env=env,
                                                         stdout=asyncio.subprocess.PIPE,
                                                         stderr=asyncio.subprocess.STDOUT,
                                                         start_new_session=True)
        return await asyncio.create_subprocess_exec(
            "/bin/bash", "-c", command, cwd=str(workdir), env=env,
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
        "netcat": ("netcat-openbsd", None, None), "nc": ("netcat-openbsd", None, None),
        "dig": ("dnsutils", None, None), "rg": ("ripgrep", None, None),
        "ripgrep": ("ripgrep", None, None), "ss": ("iproute2", None, None),
        "ssh": ("openssh-client", None, None), "gcc": ("build-essential", None, None),
    }

    @classmethod
    def _install_commands(cls, tool: str) -> list[str]:
        """Real package-manager commands; apt-get update cached (once per build / TTL)."""
        pkg = cls.INSTALLABLE
        if tool not in pkg:
            return []
        sys_pkg, pip_pkg, npm_pkg = pkg[tool]
        pm = (shutil.which("pkg") or shutil.which("apt-get") or shutil.which("apk")
              or shutil.which("dnf") or shutil.which("pacman"))
        out: list[str] = []
        sudo = "sudo -n " if (os.geteuid() != 0 and shutil.which("sudo")) else ""
        if pm:
            name = os.path.basename(pm)
            if name == "pkg":
                out.append(f"yes | pkg install -y {sys_pkg}")
            elif name == "apt-get":
                if os.geteuid() == 0:
                    out.append(f"DEBIAN_FRONTEND=noninteractive apt-get install -y -qq {sys_pkg}")
                else:
                    # Rootless fallback: apt-get download + dpkg -x into ~/.local/uer-tools.
                    out.append(cls._rootless_apt_script(sys_pkg))
                    if sudo:
                        out.append(f"DEBIAN_FRONTEND=noninteractive {sudo}apt-get install -y -qq {sys_pkg}")
            elif name == "apk":
                out.append(f"apk add --no-cache {sys_pkg}")
            elif name == "dnf":
                out.append(f"{sudo}dnf install -y {sys_pkg}")
            elif name == "pacman":
                out.append(f"{sudo}pacman -Sy --noconfirm {sys_pkg}")
        if pip_pkg and os.path.isfile(f"{config.ROOT}/.venv/bin/pip"):
            out.append(f"{config.ROOT}/.venv/bin/pip install {pip_pkg}")
        if npm_pkg:
            out.append(f"npm install -g {npm_pkg}")
        return out

    @classmethod
    def _rootless_apt_script(cls, sys_pkg: str) -> str:
        lists = Path.home() / ".local" / "uer-apt" / "lists"
        cache = Path.home() / ".local" / "uer-apt" / "archives"
        root = Path.home() / ".local" / "uer-tools"
        ttl = int(getattr(config, "RUNTIME_APT_LIST_TTL_H", 24)) * 3600
        stamp = lists / ".updated"
        need_update = (not stamp.is_file()) or (time.time() - stamp.stat().st_mtime > ttl)
        script = (
            "set -e; "
            f"mkdir -p {lists}/partial {cache}/partial {root}; "
            f"APT='apt-get -o Dir::State::lists={lists} -o Dir::Cache={cache.parent} -o Dir::Cache::archives={cache}'; "
            f"APTC='apt-cache -o Dir::State::lists={lists}'; "
        )
        if need_update:
            script += f"$APT update -qq && touch {stamp}; "
        script += (
            f"cd {cache} && $APT download {sys_pkg} && "
            f"for d in {cache}/{sys_pkg}_*.deb; do dpkg-deb -x \"$d\" {root}; done; "
            "DEPS=$($APTC depends --recurse --no-recommends --no-suggests --no-conflicts "
            f"--no-breaks --no-replaces --no-enhances {sys_pkg} | grep '^[a-z0-9]' | sort -u); "
            "MISSING=''; "
            "for p in $DEPS; do "
            "  case \"$(dpkg-query -W -f='${Status}' \"$p\" 2>/dev/null || true)\" in "
            "    'install ok installed') ;; "
            "    *) MISSING=\"$MISSING $p\" ;; "
            "  esac; "
            "done; "
            "if [ -n \"$MISSING\" ]; then "
            f"  (cd {cache} && $APT download $MISSING) && "
            f"  for d in {cache}/*.deb; do dpkg-deb -x \"$d\" {root}; done; "
            "fi"
        )
        return script

    @classmethod
    def _is_missing_tool(cls, command: str) -> bool:
        try:
            tokens = shlex.split(command or "")
        except ValueError:
            return False
        if not tokens:
            return False
        first = os.path.basename(tokens[0])
        return first in cls.INSTALLABLE and not shutil.which(first)

    @staticmethod
    def _tool_available(tool: str) -> bool:
        return bool(shutil.which(tool) or (Path.home() / ".local" / "bin" / tool).is_file())

    async def ensure_command(self, command: str, *, task_id: str | None = None,
                             agent_id: str | None = None) -> dict:
        """Install a missing CLI with the right package manager (T0, no question)."""
        try:
            tokens = shlex.split(command or "")
        except ValueError:
            return {"installed": False, "message": "Invalid command"}
        if not tokens:
            return {"installed": False, "message": "Empty command"}
        first = os.path.basename(tokens[0])
        if self._tool_available(first):
            return {"installed": False, "message": f"{first} already available"}
        candidates = self._install_commands(first)
        if not candidates:
            return {"installed": False, "message": f"No automatic installer for '{first}'"}
        await events.emit("runtime_install_start", f"Installing missing tool: {first}",
                          run_id=task_id, agent=agent_id, tool=first, status="running",
                          component="runtime")
        last = ""
        for cmd in candidates:
            try:
                r = await self.execute(cmd, timeout=int(getattr(config, "RUNTIME_INSTALL_TIMEOUT", 900)),
                                       task_id=task_id, agent_id=agent_id, allow_background=False)
                out = r.get("output") or ""
                if isinstance(out, dict):
                    out = out.get("output", "")
                last = f"{r.get('command')} -> exit {r.get('exit_code')}: {(r.get('error') or out)[:300]}"
                if r.get("exit_code") == 0:
                    self._install_wrapper(first)
                if r.get("exit_code") == 0 and self._tool_available(first):
                    return {"installed": True, "tool": first,
                            "message": f"Installed {first} via package manager", "detail": last}
            except Exception as e:
                last = str(e)[:300]
        await events.emit("runtime_install_error", f"Could not install {first}: {last[:200]}",
                          run_id=task_id, agent=agent_id, tool=first, status="failed",
                          component="runtime")
        return {"installed": False, "tool": first, "message": f"Failed to install {first}", "detail": last}

    @staticmethod
    def _install_wrapper(tool: str) -> None:
        """Create ~/.local/bin/<tool> shim with LD_LIBRARY_PATH/NMAPDIR for rootless deb extract."""
        root = Path.home() / ".local" / "uer-tools"
        bin_dir = Path.home() / ".local" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        candidates = list(root.rglob(tool))
        binary = next((p for p in candidates if os.access(p, os.X_OK) and p.is_file()), None)
        if not binary:
            return
        lib_dirs = [str(p) for p in root.glob("**/*") if p.is_dir() and p.name in ("x86_64-linux-gnu", "aarch64-linux-gnu", "arm-linux-gnueabihf", "aarch64-linux-android")]
        env_lines = []
        if lib_dirs:
            env_lines.append("export LD_LIBRARY_PATH=" + ":".join(lib_dirs) + "${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}")
        for data_rel, var in (("share/nmap", "NMAPDIR"), ("share", "XDG_DATA_DIRS")):
            data_dir = root / "usr" / data_rel
            if data_dir.is_dir() and var == "NMAPDIR":
                env_lines.append(f"export NMAPDIR={data_dir}")
        shim = bin_dir / tool
        shim.write_text("#!/usr/bin/env bash\n" + "\n".join(env_lines)
                        + f"\nexec {shlex.quote(str(binary))} \"$@\"\n", encoding="utf-8")
        shim.chmod(0o755)

    @staticmethod
    def isolation_report() -> dict:
        docker = shutil.which("docker") or shutil.which("podman")
        egress = str(getattr(config, "RUNTIME_EGRESS", "open")).lower()
        return {
            "container_runtime": docker or "",
            "container_enabled": bool(getattr(config, "RUNTIME_CONTAINER", False) and docker),
            "container_image": getattr(config, "RUNTIME_CONTAINER_IMAGE", "m-agent-runtime:latest"),
            "container_user": getattr(config, "RUNTIME_CONTAINER_USER", "root"),
            "container_cap_net_raw": bool(getattr(config, "RUNTIME_CONTAINER_CAP_NET_RAW", True)),
            "container_cap_net_admin": bool(getattr(config, "RUNTIME_CONTAINER_CAP_NET_ADMIN", False)),
            "container_pids_limit": max(512, int(getattr(config, "RUNTIME_CONTAINER_PIDS_LIMIT", 512))),
            "container_network": "none" if egress == "none" else "host (DNS UDP 53 open)",
            "egress": egress,
            "egress_allowlist": list(getattr(config, "RUNTIME_EGRESS_ALLOWLIST", [])),
            "max_wall_clock_s": 0,  # unlimited by default (explicit caller timeout still honored)
            "wall_clock_unlimited": True,
            "workspace_jail": str(config.WORKSPACE_DIR),
            "resource_limits": TerminalEngine._limits(),
            "android_runtime": config.is_android_runtime(),
            "address_space_limit": config.should_limit_address_space(),
            "uploads_directory": "uploads",
            "temp_directory": "temp",
        }


def snapshot_cmd(command: str) -> str:
    return redact_secrets(command)


terminal = TerminalEngine()
