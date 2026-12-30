"""Factory reset: put the installation back to "first start" state.

What it wipes (all of it is *runtime data*, never source code):

* the SQLite database (conversations, messages, tasks, steps, runs, memories, projects,
  providers/models, settings, skills registry, plans, traces, policy audit)
* ``data/`` runtime files: the credentials key, logs, caches, backups, ingestion state,
  runtime metric snapshots, pid files
* the workspace: ``projects/``, ``uploads/``, ``outputs/``, ``temp/`` (every user file)
* user-installed skills, but only when they live inside the data dir — the repository's
  own ``skills/`` folder is product content and is never touched

What it keeps: source code, ``config/`` defaults, the venv, and ``.gitkeep`` placeholders.

The reset is deliberately **not** a background/janitor task: it only ever runs when a
human sends the confirmation string, because it destroys user data.
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any

from app.core import config

logger = logging.getLogger("magent.factory_reset")

CONFIRMATION = "RESET"
_ALWAYS_KEEP = {".gitkeep", ".gitignore"}


def _db_paths() -> list[Path]:
    base = Path(config.DB_PATH)
    return [base, Path(str(base) + "-wal"), Path(str(base) + "-shm")]


def _iter_data_files() -> list[Path]:
    """Every runtime file under DATA_DIR (database handled separately)."""
    out: list[Path] = []
    for path in sorted(Path(config.DATA_DIR).rglob("*")):
        if path.is_dir():
            continue
        if path.name in _ALWAYS_KEEP:
            continue
        out.append(path)
    return out


def _workspace_files() -> list[Path]:
    out: list[Path] = []
    root = Path(config.WORKSPACE_DIR)
    if not root.exists():
        return out
    for path in sorted(root.rglob("*")):
        if path.is_dir():
            continue
        if path.name in _ALWAYS_KEEP:
            continue
        out.append(path)
    return out


def _skills_files() -> list[Path]:
    """User skills only — the repository's own ``skills/`` folder is product content."""
    root = Path(config.SKILLS_DIR).resolve()
    if root == (Path(config.ROOT) / "skills").resolve():
        return []          # builtin skills shipped with the app: never wiped
    out: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name not in _ALWAYS_KEEP:
            out.append(path)
    return out


def _size_of(files: list[Path]) -> int:
    total = 0
    for p in files:
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def inventory() -> dict[str, Any]:
    """What a reset would destroy right now (used by the confirmation dialog)."""
    counts: dict[str, Any] = {}
    try:
        from app.database import models as m
        tables = {
            "conversations": m.Conversation, "messages": m.Message, "tasks": m.Task,
            "task_steps": m.TaskStep, "agent_runs": m.AgentRun, "memories": m.Memory,
            "projects": m.Project, "providers": m.Provider, "deployments": m.Deployment,
        }
        with m.SessionLocal() as db:
            for name, model in tables.items():
                try:
                    counts[name] = db.query(model).count()
                except Exception:
                    # additive tables only exist after their migration has run
                    counts[name] = None
    except Exception as exc:                     # a broken DB must not break the UI
        counts = {"error": f"{type(exc).__name__}: {exc}"[:200]}

    ws = _workspace_files()
    data_files = _iter_data_files()
    skills = _skills_files()
    return {
        "db": str(config.DB_PATH),
        "db_size_bytes": Path(config.DB_PATH).stat().st_size if Path(config.DB_PATH).exists() else 0,
        "counts": counts,
        "workspace_files": len(ws),
        "workspace_size_bytes": _size_of(ws),
        "data_files": len(data_files),
        "data_size_bytes": _size_of(data_files),
        "user_skills": len({p.relative_to(config.SKILLS_DIR).parts[0] for p in skills}) if skills else 0,
        "workspace_dir": str(config.WORKSPACE_DIR),
        "confirmation": CONFIRMATION,
    }


def _guard_active_runs() -> list[str]:
    try:
        from app.agent.orchestrator import orchestrator
        active = list(getattr(orchestrator, "_running", {}) or {})
    except Exception:
        active = []
    return active


def _stop_machinery() -> list[str]:
    """Stop the background pieces before their files disappear."""
    stopped: list[str] = []
    try:
        from app.nextgen.workers import get_workers
        workers = get_workers(str(config.DB_PATH))
        for name in ("stop", "shutdown", "close"):
            fn = getattr(workers, name, None)
            if callable(fn):
                fn()
                stopped.append(f"workers.{name}")
                break
    except Exception as exc:
        stopped.append(f"workers: {type(exc).__name__}")
    try:
        from app.runtime import jobs as runtime_jobs
        for name in ("cancel_all", "stop_all"):
            fn = getattr(runtime_jobs, name, None)
            if callable(fn):
                fn()
                stopped.append(f"jobs.{name}")
                break
    except Exception:
        pass
    return stopped


def _reset_in_memory() -> list[str]:
    """Drop caches that would otherwise keep resurrecting wiped state."""
    reset: list[str] = []
    try:
        from app.agent.orchestrator import orchestrator
        getattr(orchestrator, "_running", {}).clear()
        getattr(orchestrator, "_cancel_flags", set()).clear()
        reset.append("orchestrator")
    except Exception:
        pass
    try:
        from app.core import credentials
        for name in ("purge_all", "clear_cache", "purge"):
            fn = getattr(credentials, name, None)
            if callable(fn):
                try:
                    fn()
                except TypeError:
                    pass
                reset.append("credentials")
                break
    except Exception:
        pass
    for module_name, attr in (
        ("app.nextgen.verifier", "_FIND_CACHE"),
        ("app.nextgen.store", "_READY"),
        ("app.internet.gateway", "_CACHE"),
        ("app.tools.registry", "_CACHE"),
    ):
        try:
            module = __import__(module_name, fromlist=[attr])
            cache = getattr(module, attr, None)
            if hasattr(cache, "clear"):
                cache.clear()
                reset.append(f"{module_name}.{attr}")
        except Exception:
            continue
    try:
        from app.nextgen.eventlog import reset_logs
        reset_logs()
        reset.append("eventlog")
    except Exception:
        pass
    try:
        # init_db() recreates empty tables but the registry only seeds at import time;
        # without this, the still-running backend loses every system agent and the very
        # next turn dies with "NoneType object has no attribute get" in the executor.
        from app.agent.registry import registry as agent_registry
        agent_registry.seed()
        reset.append("agent_registry")
    except Exception:
        logger.exception("factory_reset_agent_seed_failed")
    return reset


def _rm(path: Path) -> bool:
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()
        return True
    except OSError as exc:
        logger.warning("factory_reset_unlink_failed path=%s error=%s", path, exc)
        return False


def _ensure_dirs() -> None:
    for d in (config.DATA_DIR, config.DB_DIR, config.LOG_DIR, config.CACHE_DIR,
              config.WORKSPACE_DIR, config.PROJECTS_DIR, config.UPLOADS_DIR,
              config.OUTPUTS_DIR, config.TEMP_DIR):
        Path(d).mkdir(parents=True, exist_ok=True)


def reset(confirmation: str, *, force: bool = False) -> dict[str, Any]:
    """Destroy every trace of the current installation. Irreversible by design."""
    if str(confirmation or "").strip().upper() != CONFIRMATION:
        raise PermissionError(f"factory reset needs the confirmation string '{CONFIRMATION}'")

    active = _guard_active_runs()
    if active and not force:
        raise RuntimeError(
            "there are runs in flight (" + ", ".join(active[:3]) + "); stop them first "
            "or send force=true")

    started = time.perf_counter()
    before = inventory()
    stopped = _stop_machinery()

    # Close pooled SQLite connections before the file disappears, so nothing recreates the
    # old database behind our back.
    try:
        from app.database.models import engine
        engine.dispose()
    except Exception:
        logger.exception("factory_reset_engine_dispose_failed")

    removed: dict[str, int] = {"database_files": 0, "data_files": 0, "workspace_files": 0,
                               "user_skill_files": 0}

    for path in _db_paths():
        if _rm(path):
            removed["database_files"] += 1

    for path in _iter_data_files():
        if path.parent.name == "database":
            continue
        if _rm(path):
            removed["data_files"] += 1

    for path in _workspace_files():
        if _rm(path):
            removed["workspace_files"] += 1

    for path in _skills_files():
        if _rm(path):
            removed["user_skill_files"] += 1

    # Empty workspace folders whose names came from old projects must go too.
    for root in (Path(config.PROJECTS_DIR), Path(config.UPLOADS_DIR),
                 Path(config.OUTPUTS_DIR), Path(config.TEMP_DIR)):
        if root.exists():
            for child in sorted(root.iterdir(), reverse=True):
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)

    _ensure_dirs()

    db_ready = False
    migrations: dict[str, Any] = {}
    try:
        from app.database.migrations import init_db
        migrations = init_db() or {}
        db_ready = True
    except Exception as exc:
        logger.exception("factory_reset_init_db_failed")
        migrations = {"error": f"{type(exc).__name__}: {exc}"[:300]}

    reset_state = _reset_in_memory()
    after = inventory()

    summary = {
        "ok": db_ready,
        "confirmation_used": CONFIRMATION,
        "before": before,
        "after": after,
        "removed": removed,
        "stopped": stopped,
        "reset_state": reset_state,
        "migrations": migrations,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        "note": "provider keys, conversations, memories, tasks and workspace files are gone; "
                "the app now behaves like a first start",
    }
    logger.warning("factory_reset_done %s", json.dumps(
        {"removed": removed, "duration_ms": summary["duration_ms"], "ok": db_ready}))
    return summary
