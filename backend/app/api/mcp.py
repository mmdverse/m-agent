from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.api.deps import api_error
from app.mcp.client import mcp
from app.schemas import MCPServerCreate

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


class ToolEnable(BaseModel):
    tools: dict[str, bool] = {}


class CallTool(BaseModel):
    tool_name: str
    arguments: dict = {}
    authorized_destructive: bool = False


@router.get("")
def list_servers():
    return {"servers": mcp.list()}


@router.post("")
def add_server(req: MCPServerCreate):
    try:
        return mcp.add(req)
    except Exception as e:
        raise api_error(e)


@router.patch("/{server_id}")
def update_server(server_id: str, enabled: bool | None = None, name: str | None = None,
                  body: ToolEnable | None = None):
    try:
        return mcp.update(server_id, enabled=enabled, name=name,
                          tool_enable=(body.tools if body else None))
    except Exception as e:
        raise api_error(e)


@router.delete("/{server_id}")
async def delete_server(server_id: str):
    await mcp.disconnect(server_id)
    return {"deleted": mcp.delete(server_id)}


@router.post("/{server_id}/connect")
async def connect(server_id: str):
    try:
        return await mcp.connect(server_id)
    except Exception as e:
        raise api_error(e)


@router.post("/{server_id}/disconnect")
async def disconnect(server_id: str):
    return {"disconnected": await mcp.disconnect(server_id)}


@router.post("/{server_id}/call")
async def call_tool(server_id: str, req: CallTool):
    try:
        return await mcp.call_tool(server_id, req.tool_name, req.arguments,
                                   authorized_destructive=req.authorized_destructive)
    except Exception as e:
        raise api_error(e)
