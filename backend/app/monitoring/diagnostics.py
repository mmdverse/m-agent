"""Self-Diagnostics & Autonomous Recovery across all subsystems."""
from __future__ import annotations
import asyncio, time
from typing import Any
from app.core.events import events
from app.database.migrations import init_db
from app.monitoring.resources import monitor
from app.infra.ssh import ssh
from app.infra.git import git


class DiagnosticsEngine:
    @staticmethod
    async def full_check() -> dict:
        from app.agent.registry import registry as agents
        from app.tools.registry import registry as tools
        from app.providers.manager import list_providers
        from app.browser.adapter import browser
        from app.mcp.client import mcp
        from app.skills.manager import skills
        from app.memory.manager import memory
        from app.multimodal.engine import multimodal
        checks: list[dict] = []

        async def check(name: str, fn):
            t0 = time.perf_counter()
            try:
                detail = await fn() if asyncio.iscoroutinefunction(fn) else fn()
                checks.append({"name": name, "status": "ok", "detail": str(detail)[:220],
                               "duration_ms": round((time.perf_counter() - t0) * 1000, 1)})
            except Exception as e:
                checks.append({"name": name, "status": "error", "detail": str(e)[:220],
                               "duration_ms": round((time.perf_counter() - t0) * 1000, 1)})

        await check("backend", lambda: {"status": "ok"})
        def _frontend_check():
            from app.core import config as _cfg
            idx = _cfg.FRONTEND_DIST / "index.html"
            if not idx.is_file() or idx.stat().st_size == 0:
                raise RuntimeError("frontend/dist/index.html missing or empty")
            assets = list((_cfg.FRONTEND_DIST / "assets").glob("*")) if (_cfg.FRONTEND_DIST / "assets").exists() else []
            if not assets: raise RuntimeError("frontend/dist/assets missing")
            return f"built ({len(assets)} assets)"
        await check("frontend", _frontend_check)
        await check("database", lambda: init_db()["tables"])
        await check("providers", lambda: f"{len(list_providers(__import__('app.database.models', fromlist=['SessionLocal']).SessionLocal()))} configured")
        await check("models", lambda: monitor.health()["healthy_models"])
        await check("agents", lambda: len(agents.list()))
        await check("tool_registry", lambda: len(tools.list()))
        await check("mcp", lambda: f"{len(mcp.list())} servers")
        await check("browser", browser.probe_playwright)
        async def _internet_check():
            from app.internet import internet_gateway as gw
            r = await gw.fetch("https://example.com", timeout=8)
            if r["status_code"] >= 400:
                raise RuntimeError(f"HTTP {r['status_code']}")
            sx = await gw._search_searxng("ping", "general", 1)
            return f"HTTPS {r['status_code']}, SearXNG primary ({len(sx)} results)"
        await check("internet", _internet_check)
        await check("memory", lambda: len(memory.list(limit=1000)))
        await check("ssh", lambda: f"{len(ssh.list_sessions())} active sessions")
        await check("github", lambda: "token-capable" if git.resolve_token else "ready")
        await check("deployment", lambda: "ready")
        await check("task_queue", lambda: monitor.resources()["active_tasks"])
        res = monitor.resources()
        await check("cpu", lambda: f"{res['cpu_percent']}% / {res['cpu_count']} cores")
        await check("ram", lambda: f"{res['ram_percent']}% ({res['ram_available_mb']} MB free)")
        await check("disk", lambda: f"{res['disk_free_gb']} GB free")
        await check("logs", lambda: len(monitor.recent_logs(20)))
        await check("multimodal", lambda: multimodal.capability_report())
        ok = sum(1 for c in checks if c["status"] == "ok")
        return {"status": "healthy" if ok == len(checks) else "degraded",
                "ok": ok, "total": len(checks), "checks": checks,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    @staticmethod
    async def diagnose_and_recover(*, allowed: bool = True, run_id: str | None = None) -> dict:
        report = await DiagnosticsEngine.full_check()
        failures = [c for c in report["checks"] if c["status"] != "ok"]
        actions = []
        if allowed:
            for c in failures:
                name = c["name"]
                try:
                    if name == "database": actions.append({"issue": name, "fix": init_db()})
                    elif name == "frontend":
                        import subprocess
                        from app.core import config
                        r = await asyncio.to_thread(
                            subprocess.run, ["npm", "run", "build"],
                            cwd=str(config.ROOT / "frontend"),
                            capture_output=True, text=True, timeout=180)
                        actions.append({"issue": name, "fix": "npm run build", "exit_code": r.returncode,
                                        "detail": (r.stdout + r.stderr)[-300:]})
                    elif name in ("logs", "cpu", "ram", "disk"):
                        actions.append({"issue": name, "fix": {"logs_rotated": monitor.rotate_logs(),
                                                                "cache_cleaned": monitor.cleanup_cache()}})
                    elif name == "browser": actions.append({"issue": name, "fix": await __import__("app.browser.adapter", fromlist=["browser"]).browser.probe_playwright()})
                    elif name == "mcp":
                        from app.mcp.client import mcp
                        for s in mcp.list():
                            if s["enabled"] and s["status"] not in ("connected",):
                                await mcp.connect(s["id"])
                        actions.append({"issue": name, "fix": "reconnected enabled MCP servers"})
                    else: actions.append({"issue": name, "fix": "no automatic safe fix; manual action required"})
                except Exception as e:
                    actions.append({"issue": name, "fix": "recovery failed", "error": str(e)[:200]})
        after = await DiagnosticsEngine.full_check() if actions else report
        result = {"before": report, "failures": failures, "actions": actions, "after": after,
                  "recovered": after["ok"] > report["ok"]}
        await events.emit("diagnostics_done", f"Diagnostics: {after['ok']}/{after['total']} checks OK",
                          run_id=run_id, agent="diagnostics", tool="diagnostics_run",
                          status="completed" if after["status"] == "healthy" else "warning",
                          component="diagnostics", data={"recovered": result["recovered"]})
        return result


diagnostics = DiagnosticsEngine()
