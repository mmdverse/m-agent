"""Android-conscious resource monitoring, log rotation, cache cleanup, health checks."""
from __future__ import annotations
import os, shutil, time
from datetime import datetime, timezone
from pathlib import Path
from app.core.psutil_compat import get_psutil
psutil = get_psutil()
from app.core import config
from app.database.models import ExecutionLog, SessionLocal, Task, utcnow

STARTED_AT = time.time()


class ResourceMonitor:
    @staticmethod
    def resources() -> dict:
        vm = psutil.virtual_memory()
        disk = shutil.disk_usage(config.ROOT)
        with SessionLocal() as db:
            active = db.query(Task).filter(Task.status.in_(["queued", "planning", "running"])).count()
        return {
            "ram_total_mb": round(vm.total / (1024 * 1024), 1),
            "ram_used_mb": round(vm.used / (1024 * 1024), 1),
            "ram_available_mb": round(vm.available / (1024 * 1024), 1),
            "ram_percent": vm.percent,
            "cpu_percent": psutil.cpu_percent(interval=0.1),
            "cpu_count": psutil.cpu_count() or 1,
            "disk_total_gb": round(disk.total / (1024 ** 3), 2),
            "disk_free_gb": round(disk.free / (1024 ** 3), 2),
            "active_processes": len(psutil.Process().children(recursive=True)),
            "active_tasks": active,
            "max_concurrency": config.MAX_CONCURRENCY,
            "cache_mb": round(ResourceMonitor._dir_size(config.CACHE_DIR) / (1024 * 1024), 2),
            "logs_mb": round(ResourceMonitor._dir_size(config.LOG_DIR) / (1024 * 1024), 2),
            "db_mb": round(ResourceMonitor._db_size() / (1024 * 1024), 2),
            "uptime_seconds": round(time.time() - STARTED_AT, 1),
            "platform": __import__("platform").platform(),
            "python": __import__("sys").version.split()[0],
        }

    @staticmethod
    def _dir_size(path: Path) -> int:
        if not path.exists():
            return 0
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())

    @staticmethod
    def _db_size() -> int:
        return config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0

    @staticmethod
    def disk_usage() -> dict:
        dirs = {name: round(ResourceMonitor._dir_size(getattr(config, attr)) / (1024 * 1024), 2)
                for name, attr in [("workspace", "WORKSPACE_DIR"), ("data", "DATA_DIR"),
                                   ("skills", "SKILLS_DIR"), ("cache", "CACHE_DIR"),
                                   ("logs", "LOG_DIR"), ("database", "DB_DIR")]}
        return {"directories_mb": dirs, "database_mb": round(ResourceMonitor._db_size() / (1024 * 1024), 2)}

    @staticmethod
    def recent_logs(limit: int = 50, component: str | None = None, level: str | None = None) -> list[dict]:
        with SessionLocal() as db:
            q = db.query(ExecutionLog)
            if component:
                q = q.filter(ExecutionLog.component == component)
            if level:
                q = q.filter(ExecutionLog.level == level.upper())
            rows = q.order_by(ExecutionLog.id.desc()).limit(min(500, max(1, limit))).all()
        return [{"id": r.id, "level": r.level, "component": r.component, "run_id": r.run_id,
                 "message": r.message, "data": r.data or {}, "created_at": r.created_at}
                for r in reversed(rows)]

    @staticmethod
    def health() -> dict:
        from app.providers.manager import list_providers
        from app.agent.registry import registry as agent_registry
        from app.tools.registry import registry as tool_registry
        from app.browser.adapter import browser
        from app.search.engine import search
        from app.mcp.client import mcp
        from app.skills.manager import skills
        with SessionLocal() as db:
            db.execute(__import__("sqlalchemy").text("SELECT 1"))
            healthy_models = db.query(__import__("app.database.models", fromlist=["ModelConfig"]).ModelConfig).filter_by(status="healthy", enabled=True).count()
        provs = list_providers(SessionLocal())
        return {
            "status": "ok",
            "time": datetime.now(timezone.utc).isoformat(),
            "database": "ok",
            "providers": len(provs),
            "enabled_models": sum(len([m for m in p["models"] if m["enabled"]]) for p in provs),
            "healthy_models": healthy_models,
            "agents": len(agent_registry.list()),
            "provider_limits": __import__("app.providers.limits", fromlist=["status"]).status(),
            "swallowed_errors": __import__("app.monitoring.swallowed", fromlist=["status"]).status(),
            "tools": len(tool_registry.list()),
            "mcp_servers": len(mcp.list()),
            "skills": len([s for s in skills.list() if s["enabled"]]),
            "search_backends": search.backends,
            "browser": browser.capabilities(),
            "resources": ResourceMonitor.resources(),
        }

    @staticmethod
    def rotate_logs(max_entries: int = 5000) -> int:
        with SessionLocal() as db:
            count = db.query(ExecutionLog).count()
            if count <= max_entries:
                return 0
            cutoff = db.query(ExecutionLog.id).order_by(ExecutionLog.id.desc()).offset(max_entries).first()
            if cutoff:
                n = db.query(ExecutionLog).filter(ExecutionLog.id <= cutoff[0]).delete(synchronize_session=False)
                db.commit()
                return n
        return 0

    @staticmethod
    def cleanup_cache(max_age_hours: int = 24) -> int:
        cutoff = time.time() - max_age_hours * 3600
        removed = 0
        for p in config.CACHE_DIR.rglob("*"):
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                removed += 1
        return removed


monitor = ResourceMonitor()
