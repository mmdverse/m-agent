"""m-agent FastAPI application — localhost-only, single-port API + built frontend."""
from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.core import config
from app.core.events import events
from app.database.migrations import init_db
from app.brain import api as brain_api
from app.api import internet as internet_api
from app.api import (agents, browser, conversations, expansion, files, mcp, memory, projects,
                     providers, search, settings, skills, system, tasks, terminal, tools, websocket, logs as logs_api)
from app.api import runtime as runtime_api


@asynccontextmanager
async def lifespan(app: FastAPI):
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
    await events.emit("system_ready", "m-agent backend initialized", status="completed", component="system")
    yield
    from app.internet.searxng import searxng
    searxng.stop()
    from app.mcp.client import mcp
    for sid in list(mcp._actors.keys()):
        await mcp.disconnect(sid)
    await events.emit("system_shutdown", "m-agent shutting down gracefully", status="info", component="system")


app = FastAPI(title="m-agent", version="1.0.0", lifespan=lifespan,
              description="Personal Autonomous AI Workspace — localhost only")

# Strictly local browser origins only
app.add_middleware(CORSMiddleware,
                   allow_origins=[f"http://{config.HOST}:{config.PORT}",
                                  f"http://127.0.0.1:{config.PORT}",
                                  f"http://localhost:{config.PORT}"],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

for mod in (conversations, providers, agents, tasks, tools, browser, search,
            terminal, mcp, skills, memory, files, projects, settings, system, websocket, expansion, brain_api, internet_api, runtime_api, logs_api):
    app.include_router(mod.router)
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
