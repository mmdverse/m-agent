"""Safe self-restart: the only way a repair of m-agent's own source can take effect.

Editing a file does not change a running Python process, so a backend repair ends with a
**gated restart**:

    smoke (import + targeted tests)  ──► green ──► write resume marker ──► detached restart
                                     └─► red   ──► no restart, caller rolls back

Nothing here kills the current process directly: `scripts/restart.sh` is spawned in its
own session so it survives the shutdown it causes, and every marker is consumed at boot
so an interrupted task is resumed instead of staying dead.

Every step is gated by env for tests (`M_AGENT_SELF_RESTART=0` = dry run that records
what *would* happen without touching the process).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterable

from app.nextgen import store

logger = logging.getLogger("magent.nextgen.selfrestart")


def _cap(text: str, limit: int) -> str:
    return str(text or "")[:limit]

SMOKE_TIMEOUT = int(os.getenv("M_AGENT_SMOKE_TIMEOUT", "180"))
BUILD_TIMEOUT = int(os.getenv("M_AGENT_BUILD_TIMEOUT", "900"))
FRONTEND_MARKERS = ("frontend/src/", "frontend/index.html", "frontend/tailwind.config",
                    "frontend/vite.config", "frontend/package.json")


def enabled() -> bool:
    return os.getenv("M_AGENT_SELF_RESTART", "1") not in ("0", "false", "False", "off")


def touches_frontend(paths: Iterable[str]) -> bool:
    return any(any(str(p).replace("\\", "/").startswith(m) for m in FRONTEND_MARKERS)
               or "/frontend/" in str(p).replace("\\", "/") and "/node_modules/" not in str(p)
               for p in (paths or []))


# --------------------------------------------------------------------- smoke
def smoke(root: str | Path | None = None, tests: Iterable[str] | None = None) -> dict[str, Any]:
    """Import the app and (optionally) run specific tests in a throwaway process."""
    from app.core import config
    backend = Path(root or config.ROOT) / "backend"
    python = sys.executable
    t0 = time.perf_counter()
    steps: list[dict[str, Any]] = []
    checks = [([python, "-c", "import app.api.app; print('import-ok')"], backend, "import")]
    for target in (tests or []):
        checks.append(([python, "-m", "pytest", str(target), "-q", "--no-header", "-x"],
                       Path(root or config.ROOT), "pytest"))
    ok = True
    for cmd, cwd, label in checks:
        try:
            proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                                  timeout=SMOKE_TIMEOUT)
            step_ok = proc.returncode == 0
            out = ((proc.stdout or "") + (proc.stderr or ""))[-1200:]
        except subprocess.TimeoutExpired:
            step_ok, out = False, f"{label} timed out after {SMOKE_TIMEOUT}s"
        except Exception as e:
            step_ok, out = False, f"{type(e).__name__}: {e}"
        steps.append({"check": label, "ok": step_ok, "output": out})
        ok = ok and step_ok
        if not step_ok:
            break
    return {"ok": ok, "checks": steps,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 1)}


def backend_files(paths: Iterable[str]) -> list[str]:
    """Changed files that live in the backend package (they need a reload to apply)."""
    out = []
    for p in paths or []:
        s = str(p).replace("\\", "/")
        if s.endswith(".py") and (s.startswith("backend/") or "/backend/" in s):
            out.append(s)
    return out


# ------------------------------------------------------------------ frontend
def rebuild_frontend(root: str | Path | None = None) -> dict[str, Any]:
    """Rebuild the SPA so a repaired component is actually served."""
    from app.core import config
    root = Path(root or config.ROOT)
    fe = root / "frontend"
    if not (fe / "package.json").exists():
        return {"ok": False, "skipped": "no frontend/package.json"}
    npm = shutil.which("npm")
    if not npm:
        return {"ok": False, "skipped": "npm not installed"}
    t0 = time.perf_counter()
    try:
        proc = subprocess.run([npm, "run", "build"], cwd=str(fe), capture_output=True,
                              text=True, timeout=BUILD_TIMEOUT)
        return {"ok": proc.returncode == 0, "exit_code": proc.returncode,
                "output": ((proc.stdout or "") + (proc.stderr or ""))[-1500:],
                "duration_ms": round((time.perf_counter() - t0) * 1000, 1)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"build timed out after {BUILD_TIMEOUT}s",
                "duration_ms": round((time.perf_counter() - t0) * 1000, 1)}


# ------------------------------------------------------------------- markers
def request_restart(db_path: str, *, repair_id: str, run_id: str = "",
                    conversation_id: str = "", paths: Iterable[str] | None = None,
                    resume: bool = True, reason: str = "") -> dict[str, Any]:
    """Record the intent, then (only if allowed) spawn the detached restart."""
    store.init(db_path)
    con = store.connect(db_path)
    try:
        con.execute(
            "UPDATE repair_jobs SET state=?, resume_requested=?, restart_requested=?,"
            " restart_paths=?, reason=?, updated_at=? WHERE repair_id=?",
            ("restart_pending", 1 if resume else 0, 1, store.dumps(list(paths or [])),
             reason[:500], store.now(), repair_id))
    finally:
        con.close()
    files = backend_files(paths or [])
    result: dict[str, Any] = {"recorded": True, "backend_files": files,
                              "resume_requested": bool(resume), "spawned": False}
    if not files and not touches_frontend(paths or []):
        result["note"] = "no backend source changed; nothing to reload"
        return result
    if not enabled():
        result["note"] = "dry run (M_AGENT_SELF_RESTART=0); restart not spawned"
        return result
    from app.core import config as _config
    root = Path(_config.ROOT)

    # Path A — this process is already supervised: ask the supervisor to replace the
    # child. The supervisor owns the restart, so nothing is left to a human.
    if supervised():
        asked = ask_supervisor_restart(reason)
        result.update(asked)
        if asked.get("accepted"):
            return result

    # Path B — unsupervised: a process cannot resurrect itself, so hand the job to a
    # supervisor we start right here, which takes over this instance (`--takeover`).
    managed, why = _is_managed_process(root)
    result["managed_process"] = managed
    if not managed:
        result["note"] = (f"this instance was started outside m-agent's supervisor ({why}); "
                          "the fix applies on the next start and the turn stays resumable")
        return result
    try:
        cmd = [sys.executable, "-m", "app.supervise", "--takeover",
               "--port", str(int(os.getenv("M_AGENT_PORT", "8765") or 8765))]
        workdir = str(root / "backend") if (root / "backend").is_dir() else str(root)
        subprocess.Popen(cmd, cwd=workdir, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL,
                         env={**os.environ, "PYTHONPATH": workdir})
        result["spawned"] = True
        result["supervisor"] = " ".join(cmd)
        result["note"] = "started a supervisor in takeover mode; it will reload the fixed source"
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
    return result


def supervised() -> bool:
    """True when this process was started by `python -m app.supervise`."""
    return os.getenv("M_AGENT_SUPERVISED", "") in ("1", "true", "True")


def control_endpoint() -> str:
    """Where the supervisor listens for restart requests."""
    port = os.getenv("M_AGENT_CONTROL_PORT", "").strip()
    if not port:
        try:
            from app.core import config as _config
            port = (Path(_config.ROOT) / "data" / "control.port").read_text().strip()
        except Exception:
            port = ""
    if not port.isdigit():
        return ""
    return f"http://127.0.0.1:{port}"


def ask_supervisor_restart(reason: str = "") -> dict[str, Any]:
    """POST /restart to the supervisor's control channel. Never raises."""
    endpoint = control_endpoint()
    if not endpoint:
        return {"accepted": False, "note": "no supervisor control channel found"}
    try:
        import httpx
        r = httpx.post(f"{endpoint}/restart", json={"reason": reason[:300]}, timeout=10)
        return {"accepted": r.status_code in (200, 202), "control": endpoint,
                "response": _cap(r.text, 200)}
    except Exception as e:
        return {"accepted": False, "control": endpoint,
                "note": f"{type(e).__name__}: {e}"}


def supervisor_state() -> dict[str, Any]:
    """Read `data/supervisor.json` (what the UI/API shows)."""
    try:
        from app.core import config as _config
        raw = (Path(_config.ROOT) / "data" / "supervisor.json").read_text()
        return {"this_process_supervised": supervised(), **json.loads(raw)}
    except Exception:
        return {"this_process_supervised": supervised(), "state": "unknown"}


def _is_managed_process(root: Path) -> tuple[bool, str]:
    pid_file = root / "data" / "magent.pid"
    if not pid_file.exists():
        return False, "no pid file"
    try:
        pid = int(pid_file.read_text().strip() or "0")
    except Exception:
        return False, "unreadable pid file"
    if pid <= 1:
        return False, "invalid pid"
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode(
            "utf-8", "replace")
    except Exception:
        return False, f"no /proc entry for pid {pid} (not running?)"
    if "app.api.app" not in cmdline and "m_agent" not in cmdline:
        return False, f"pid {pid} is not m-agent ({cmdline[:80]})"
    return True, "ok"


def pending_resumes(db_path: str, limit: int = 20) -> list[dict[str, Any]]:
    """Turns whose repair finished and that must be resumed after the restart."""
    store.init(db_path)
    con = store.connect(db_path)
    try:
        rows = con.execute(
            "SELECT * FROM repair_jobs WHERE resume_requested=1 AND state IN"
            " ('restart_pending','done') ORDER BY created_at LIMIT ?", (int(limit),)).fetchall()
    finally:
        con.close()
    return [{k: r[k] for k in r.keys()} for r in rows]


def consume(db_path: str, repair_id: str) -> None:
    con = store.connect(db_path)
    try:
        con.execute("UPDATE repair_jobs SET resume_requested=0, state='done', updated_at=?"
                    " WHERE repair_id=?", (store.now(), repair_id))
    finally:
        con.close()


def consume_on_boot(db_path: str) -> dict[str, Any]:
    """Called from the boot sequence: hand every pending turn back to the orchestrator."""
    out: dict[str, Any] = {"resumed": [], "failed": []}
    try:
        rows = pending_resumes(db_path)
    except Exception as e:
        return {"resumed": [], "failed": [], "error": f"{type(e).__name__}: {e}"}
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # Resuming needs the orchestrator's event loop; leave the markers for a
        # later boot or an explicit POST /api/tasks/{id}/resume instead of losing them.
        return {"resumed": [], "failed": [], "deferred": [r["repair_id"] for r in rows]}
    for row in rows:
        rid, run_id = row["repair_id"], row.get("run_id") or ""
        try:
            if not run_id:
                consume(db_path, rid)
                continue
            from app.agent.orchestrator import orchestrator
            if orchestrator.resume(run_id):
                out["resumed"].append(run_id)
                consume(db_path, rid)
            else:
                out["failed"].append({"run_id": run_id, "reason": "not resumable"})
                consume(db_path, rid)
        except Exception as e:
            out["failed"].append({"run_id": run_id, "reason": f"{type(e).__name__}: {e}"})
    if out["resumed"] or out["failed"]:
        logger.info("selfrestart_boot_resume %s", out)
    return out
