from __future__ import annotations
import shutil, uuid
from fastapi import APIRouter, Body
from app.api.deps import api_error
from app.core import config
from app.database.migrations import backup_db, db_size_bytes, init_db
from app.monitoring.resources import monitor

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/health")
def health():
    return monitor.health()


@router.get("/resources")
def resources():
    return monitor.resources()


@router.get("/disk")
def disk():
    return monitor.disk_usage()


@router.get("/logs")
def logs(limit: int = 100, component: str | None = None, level: str | None = None):
    return {"logs": monitor.recent_logs(limit, component, level)}


@router.post("/maintenance")
def maintenance():
    return {"logs_rotated": monitor.rotate_logs(), "cache_cleaned": monitor.cleanup_cache()}


@router.get("/backup")
def backup():
    try:
        dest = config.DATA_DIR / "backups" / f"m-agent-{uuid.uuid4().hex[:10]}.db"
        path = backup_db(str(dest))
        return {"backup": path, "size_bytes": __import__("pathlib").Path(path).stat().st_size,
                "warning": "Backup contains API keys stored server-side; keep it private"}
    except Exception as e:
        raise api_error(e)


@router.post("/migrate")
def migrate():
    return init_db()


@router.get("/config")
def public_config():
    return {"host": config.HOST, "port": config.PORT, "version": "1.0.0",
            "platform": "Android / Termux compatible", "db_size_bytes": db_size_bytes(),
            "workspace_dir": str(config.WORKSPACE_DIR)}


@router.get("/runtime")
def runtime_capabilities():
    """Universal Execution Runtime: domains, real CLI availability, isolation, uploads."""
    from app.runtime.executor import runtime as uer
    from app.tools.registry import registry as tool_registry
    data = uer.capabilities(available_tools={t["id"] for t in tool_registry.list()})
    data["uploads"] = uer.uploaded_files()[:50]
    return data


@router.post("/runtime/install")
async def runtime_install(tool: str):
    """Install a missing CLI tool with the device's package manager (permission-checked)."""
    from app.runtime.executor import runtime as uer
    return await uer.install(tool)


# --------------------------------------------------------------------- factory reset
@router.get("/factory-reset")
def factory_reset_preview():
    """What a factory reset would destroy (counts + sizes, no side effects)."""
    from app.core import factory_reset
    try:
        return factory_reset.inventory()
    except Exception as e:
        raise api_error(e)


@router.post("/factory-reset")
async def factory_reset(confirm: str = Body("", embed=True), force: bool = Body(False, embed=True)):
    """Wipe every runtime trace: database, workspace, memories, provider keys, skills.

    Only runs when the literal confirmation string is sent — this is user data destruction.
    """
    from fastapi import HTTPException
    from app.core import factory_reset as reset_mod
    from app.core.events import events
    try:
        summary = reset_mod.reset(confirm, force=force)
    except PermissionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise api_error(e)
    try:
        await events.emit("system_reset", "Factory reset finished; reload the app",
                          status="info", component="system",
                          data={"removed": summary.get("removed"), "ok": summary.get("ok")})
    except Exception:
        pass
    return summary
