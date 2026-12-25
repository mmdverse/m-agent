"""Real MCP client (Python MCP SDK): STDIO + Streamable HTTP, dynamic tool discovery."""
from __future__ import annotations
import asyncio, json, os, shutil, uuid
from contextlib import AsyncExitStack
from datetime import timedelta
from typing import Any
from app.core import config
from app.core.events import events
from app.core.security import validate_base_url, check_permission, redact_secrets
from app.database.models import MCPServer, MCPTool, ToolExecution, SessionLocal, utcnow
from app.schemas import MCPServerCreate


def _serialize_tool_result(res) -> dict:
    parts = []
    for c in (getattr(res, "content", None) or []):
        t = getattr(c, "type", "text")
        parts.append({"type": t, "text": getattr(c, "text", "") or ""} if t == "text"
                     else {"type": t, "data": getattr(c, "data", ""), "mimeType": getattr(c, "mimeType", "")})
    return {"content": parts, "isError": bool(getattr(res, "isError", False)),
            "structuredContent": getattr(res, "structuredContent", None)}


class _MCPActor:
    """Owns the MCP session in one asyncio task so anyio cancel scopes stay valid."""

    def __init__(self, server_id: str, cfg: dict):
        self.server_id = server_id
        self.cfg = cfg
        self.queue: asyncio.Queue = asyncio.Queue()
        self.ready = asyncio.Event()
        self.tools: list[dict] = []
        self.error = ""
        self.task = asyncio.create_task(self._run())

    async def request(self, op: str, args: dict | None = None, timeout: float = 30) -> Any:
        fut = asyncio.get_running_loop().create_future()
        await self.queue.put((op, args or {}, fut))
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            raise TimeoutError(f"MCP {op} timed out")

    async def close(self) -> None:
        try:
            await self.request("close", timeout=5)
        except Exception:
            self.task.cancel()
        try:
            await asyncio.wait_for(self.task, timeout=5)
        except Exception:
            pass

    async def _run(self) -> None:
        stack = AsyncExitStack()
        try:
            from mcp import ClientSession
            from mcp.client.stdio import stdio_client, StdioServerParameters
            from mcp.client.streamable_http import streamablehttp_client

            async with stack:
                transport = self.cfg["transport"]
                if transport == "stdio":
                    cmd = self.cfg["command"]
                    if not cmd:
                        raise ValueError("STDIO command is empty")
                    if not (os.path.isabs(cmd) and config.WORKSPACE_DIR.resolve() in __import__("pathlib").Path(cmd).resolve().parents):
                        if shutil.which(cmd) is None:
                            raise ValueError(f"Executable '{cmd}' not found on PATH")
                    env = {k: v for k, v in (os.environ | (self.cfg.get("env") or {})).items()
                           if not any(s in k.upper() for s in config.SECRET_ENV_KEYS)}
                    params = StdioServerParameters(command=cmd, args=list(self.cfg.get("args") or []), env=env)
                    read, write = await stack.enter_async_context(stdio_client(params))
                elif transport == "streamable_http":
                    url = validate_base_url(self.cfg["url"])
                    read, write, _ = await stack.enter_async_context(
                        streamablehttp_client(url, headers=self.cfg.get("headers") or {}, timeout=timedelta(seconds=20)))
                else:
                    raise ValueError(f"Unsupported MCP transport: {transport}")
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                listing = await session.list_tools()
                self.tools = [{"name": t.name, "description": t.description or "",
                               "inputSchema": t.inputSchema or {"type": "object", "properties": {}}}
                              for t in listing.tools]
                self.ready.set()
                while True:
                    op, args, fut = await self.queue.get()
                    try:
                        if op == "list":
                            listing = await session.list_tools()
                            self.tools = [{"name": t.name, "description": t.description or "",
                                           "inputSchema": t.inputSchema or {"type": "object", "properties": {}}}
                                          for t in listing.tools]
                            fut.set_result(self.tools)
                        elif op == "call":
                            res = await session.call_tool(args["name"], args.get("arguments") or {})
                            fut.set_result(_serialize_tool_result(res))
                        elif op == "close":
                            fut.set_result(True)
                            break
                        else:
                            raise ValueError(f"Unknown MCP op {op}")
                    except Exception as e:
                        fut.set_exception(e)
        except Exception as e:
            self.error = redact_secrets(str(e))
            self.ready.set()
            # Fail queued requests
            while not self.queue.empty():
                try:
                    _, _, fut = self.queue.get_nowait()
                    if not fut.done():
                        fut.set_exception(e)
                except asyncio.QueueEmpty:
                    break
        finally:
            self.ready.set()


class MCPManager:
    def __init__(self) -> None:
        self._actors: dict[str, _MCPActor] = {}

    def list(self) -> list[dict]:
        with SessionLocal() as db:
            return [self.serialize(s) for s in db.query(MCPServer).order_by(MCPServer.created_at).all()]

    @staticmethod
    def serialize(s: MCPServer) -> dict:
        return {"id": s.id, "name": s.name, "transport": s.transport,
                "command": s.command, "args": s.args or [], "url": s.url,
                "has_env": bool(s.env), "headers_count": len(s.headers or {}),
                "status": s.status, "last_error": s.last_error, "enabled": s.enabled,
                "created_at": s.created_at,
                "tools": [{"id": t.id, "name": t.name, "description": t.description,
                           "input_schema": t.input_schema, "enabled": t.enabled,
                           "permission": t.permission} for t in s.tools]}

    def add(self, data: MCPServerCreate) -> dict:
        if data.transport not in ("stdio", "streamable_http"):
            raise ValueError("Transport must be 'stdio' or 'streamable_http'")
        if data.transport == "stdio" and not data.command.strip():
            raise ValueError("STDIO server requires a command")
        if data.transport == "streamable_http":
            validate_base_url(data.url)
        with SessionLocal() as db:
            if db.query(MCPServer).filter_by(name=data.name.strip()).first():
                raise ValueError("MCP server name already exists")
            s = MCPServer(id=uuid.uuid4().hex[:16], name=data.name.strip(),
                          transport=data.transport, command=data.command.strip(),
                          args=data.args, url=data.url.strip(),
                          env={k: v for k, v in data.env.items() if not any(x in k.upper() for x in config.SECRET_ENV_KEYS)},
                          headers=data.headers)
            db.add(s)
            db.commit()
            db.refresh(s)
            return self.serialize(s)

    def update(self, server_id: str, *, enabled: bool | None = None, name: str | None = None,
               tool_enable: dict[str, bool] | None = None) -> dict:
        with SessionLocal() as db:
            s = db.get(MCPServer, server_id)
            if not s:
                raise KeyError("MCP server not found")
            if enabled is not None:
                s.enabled = enabled
            if name is not None:
                s.name = name.strip()
            if tool_enable:
                for tid, flag in tool_enable.items():
                    t = db.get(MCPTool, tid)
                    if t and t.server_id == server_id:
                        t.enabled = bool(flag)
            db.commit()
            db.refresh(s)
            return self.serialize(s)

    def delete(self, server_id: str) -> bool:
        asyncio.create_task(self.disconnect(server_id))
        with SessionLocal() as db:
            s = db.get(MCPServer, server_id)
            if not s:
                return False
            db.delete(s)
            db.commit()
            return True

    async def connect(self, server_id: str, *, run_id: str | None = None) -> dict:
        with SessionLocal() as db:
            s = db.get(MCPServer, server_id)
            if not s:
                raise KeyError("MCP server not found")
            cfg = {"transport": s.transport, "command": s.command, "args": s.args or [],
                   "url": s.url, "env": s.env or {}, "headers": s.headers or {}}
            name = s.name
        if server_id in self._actors:
            await self.disconnect(server_id)
        await events.emit("mcp_connecting", f"Connecting MCP server '{name}'",
                          run_id=run_id, tool="mcp_connect", status="running", component="mcp")
        actor = _MCPActor(server_id, cfg)
        await actor.ready.wait()
        self._actors[server_id] = actor
        with SessionLocal() as db:
            s = db.get(MCPServer, server_id)
            if not s:
                await actor.close()
                self._actors.pop(server_id, None)
                raise KeyError("MCP server removed during connection")
            if actor.error:
                s.status = "error"
                s.last_error = actor.error
                db.query(MCPTool).filter_by(server_id=server_id).delete()
            else:
                s.status = "connected"
                s.last_error = ""
                db.query(MCPTool).filter_by(server_id=server_id).delete()
                for t in actor.tools:
                    tid = f"mcp::{server_id}::{t['name']}"
                    perm = "destructive" if any(k in t["name"].lower() for k in ("delete", "remove", "exec", "shell", "write")) else "external_service"
                    db.add(MCPTool(id=tid, server_id=server_id, name=t["name"],
                                   description=t["description"], input_schema=t["inputSchema"],
                                   permission=perm))
            db.commit()
            db.refresh(s)
            out = self.serialize(s)
        await events.emit("mcp_done" if not actor.error else "mcp_error",
                          f"MCP '{name}': {len(actor.tools)} tools" if not actor.error else f"MCP '{name}' failed: {actor.error}",
                          run_id=run_id, tool="mcp_connect",
                          status="completed" if not actor.error else "failed", component="mcp",
                          data={"server_id": server_id, "tools": len(actor.tools)})
        return out

    async def disconnect(self, server_id: str) -> bool:
        actor = self._actors.pop(server_id, None)
        if actor:
            await actor.close()
        with SessionLocal() as db:
            s = db.get(MCPServer, server_id)
            if s:
                s.status = "disconnected"
                db.commit()
        return bool(actor)

    async def call_tool(self, server_id: str, tool_name: str, arguments: dict,
                        *, run_id: str | None = None, agent_id: str | None = None,
                        authorized_destructive: bool = False) -> dict:
        exec_id = uuid.uuid4().hex[:16]
        with SessionLocal() as db:
            srv = db.get(MCPServer, server_id)
            t = db.query(MCPTool).filter_by(server_id=server_id, name=tool_name).first()
            if not srv or not t or not t.enabled:
                raise ValueError(f"MCP tool '{tool_name}' not available/enabled")
            level = t.permission
        ok, reason = check_permission(level, authorized_destructive=authorized_destructive)
        if not ok:
            raise PermissionError(reason)
        actor = self._actors.get(server_id)
        if not actor or actor.error:
            conn = await self.connect(server_id, run_id=run_id)
            if conn["status"] != "connected":
                raise RuntimeError(conn.get("last_error") or "MCP connection failed")
            actor = self._actors[server_id]
        await events.emit("mcp_call", f"Calling MCP tool '{tool_name}'",
                          run_id=run_id, agent=agent_id, tool=f"mcp::{tool_name}",
                          status="running", component="mcp")
        started = __import__("time").perf_counter()
        try:
            res = await actor.request("call", {"name": tool_name, "arguments": arguments})
            status = "failed" if res.get("isError") else "completed"
            output = json.dumps(res, ensure_ascii=False)[:config.MAX_TOOL_OUTPUT]
            error = output if res.get("isError") else ""
        except Exception as e:
            status, output, error = "failed", "", redact_secrets(str(e))
            res = {"error": error}
        duration = round((__import__("time").perf_counter() - started) * 1000, 1)
        with SessionLocal() as db:
            db.add(ToolExecution(id=exec_id, task_id=run_id, tool_id=f"mcp::{tool_name}",
                                 agent_id=agent_id, arguments=arguments, output=output,
                                 status=status, error=error, duration_ms=duration,
                                 started_at=utcnow(), finished_at=utcnow()))
            db.commit()
        await events.emit("mcp_done", f"MCP tool '{tool_name}' {status}",
                          run_id=run_id, agent=agent_id, tool=f"mcp::{tool_name}",
                          status=status, component="mcp", data={"execution_id": exec_id, "duration_ms": duration})
        return {"execution_id": exec_id, "status": status, "result": res, "error": error}


mcp = MCPManager()
