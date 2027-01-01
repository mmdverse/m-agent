"""m-agent FastAPI application — localhost-only, single-port API + built frontend."""
from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from app.core import config
from app.core.events import events
from app.database.migrations import init_db
from app.brain import api as brain_api
from app.api import internet as internet_api
from app.api import (agents, browser, conversations, expansion, files, mcp, memory, projects,
                     providers, search, settings, skills, system, tasks, terminal, tools, websocket, logs as logs_api)
from app.api import runtime as runtime_api
from app.api import nextgen as nextgen_api
from app.multimodal import dictate as dictate_api


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Application loggers are useless without a root handler: under uvicorn every
    # INFO/ERROR from app.* was dropped, including the NextGen boot record.
    import logging as _logging
    if not _logging.getLogger().handlers:
        _logging.basicConfig(level=_logging.INFO,
                             format="%(levelname)s %(name)s: %(message)s")
    init_db()
    # Warm prompt layers and tool schemas at boot so a slow cold start never
    # consumes the 5s per-turn decision budget on the first user message.
    try:
        from app.brain.prompts import compile_system_prompt
        from app.tools.registry import registry as _reg
        _reg.openai_schemas()
        compile_system_prompt()
    except Exception:
        import logging
        logging.getLogger("magent.api").exception("startup_warmup_failed")
    from app.browser.adapter import browser as browser_adapter
    await browser_adapter.probe_playwright()
    events.bind_loop(asyncio.get_running_loop())
    # ---- NextGen boot: storage, event-log migration, crash recovery, workers ----
    try:
        from app.nextgen.boot import boot as nextgen_boot, replay_legacy_messages
        _ng = nextgen_boot()
        await events.emit("nextgen_ready", "nextgen core initialized", status="completed",
                          component="nextgen", persist=False)
        if _ng.get("migrate"):
            asyncio.get_running_loop().run_in_executor(None, replay_legacy_messages)
    except Exception:
        import logging
        logging.getLogger("magent.api").exception("nextgen_boot_failed")
    await events.emit("system_ready", "m-agent backend initialized", status="completed", component="system")
    yield
    try:
        from app.nextgen.workers import get_workers
        get_workers(str(config.DB_PATH)).stop()
    except Exception as e:
        from app.monitoring.swallowed import note as _note
        _note("lifespan.workers_stop", e)
    from app.internet.searxng import searxng
    searxng.stop()
    from app.mcp.client import mcp
    for sid in list(mcp._actors.keys()):
        await mcp.disconnect(sid)
    try:
        from app.providers.client import close_pools
        await close_pools()
    except Exception as e:
        from app.monitoring.swallowed import note as _note
        _note("lifespan.close_pools", e)
    await events.emit("system_shutdown", "m-agent shutting down gracefully", status="info", component="system")


app = FastAPI(title="m-agent", version="1.0.0", lifespan=lifespan,
              description="Personal Autonomous AI Workspace — localhost only")

# Strictly local browser origins only
app.add_middleware(CORSMiddleware,
                   allow_origins=[f"http://{config.HOST}:{config.PORT}",
                                  f"http://127.0.0.1:{config.PORT}",
                                  f"http://localhost:{config.PORT}"],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.middleware("http")
async def _auth_and_limits(request: Request, call_next):
    """Token auth for non-loopback callers + request size guard.

    Loopback stays token-free so the frozen frontend (same origin on
    127.0.0.1) needs no change; anything reachable from the network must present
    `Authorization: Bearer <token>` (data/.api_token) — see /api/nextgen/security.
    """
    path = request.url.path
    if path.startswith("/api") or path.startswith("/ws"):
        try:
            from app.nextgen.security import check_request
            ok, why = check_request(
                client_host=(request.client.host if request.client else ""),
                headers=dict(request.headers), query=dict(request.query_params), path=path)
        except Exception:
            ok, why = True, "auth module unavailable"
        if not ok:
            return JSONResponse({"detail": "unauthorized", "reason": why}, status_code=401)
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > config.MAX_REQUEST_BYTES:
            return JSONResponse({"detail": "request body too large",
                                 "limit": config.MAX_REQUEST_BYTES}, status_code=413)
    return await call_next(request)


for mod in (conversations, providers, agents, tasks, tools, browser, search,
            terminal, mcp, skills, memory, files, projects, settings, system, websocket, expansion, brain_api, internet_api, runtime_api, logs_api, nextgen_api):
    app.include_router(mod.router)
app.include_router(dictate_api.router)
app.include_router(runtime_api.jobs_router)


@app.get("/api/health")
def simple_health():
    return {"status": "ok", "service": "m-agent", "version": "1.0.0"}


# Serve built React frontend on the same local port (avoids multi-port/CORS complexity on Termux)
if config.FRONTEND_DIST.exists():
    if (config.FRONTEND_DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(config.FRONTEND_DIST / "assets")), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        target = config.FRONTEND_DIST / full_path
        if full_path and target.is_file() and config.FRONTEND_DIST.resolve() in target.resolve().parents:
            return FileResponse(str(target))
        return FileResponse(str(config.FRONTEND_DIST / "index.html"))
else:
    @app.get("/")
    def root():
        return {"service": "m-agent", "status": "backend running",
                "note": "Frontend not built yet; run scripts/setup.sh or npm run build in frontend/"}
