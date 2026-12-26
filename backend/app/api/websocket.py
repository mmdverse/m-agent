from __future__ import annotations
import asyncio, json
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.core.events import events

router = APIRouter()


@router.websocket("/ws/events")
async def ws_events(ws: WebSocket, run_id: str | None = None):
    await ws.accept()
    q = events.subscribe(run_id or "global")
    events.bind_loop(asyncio.get_running_loop())
    try:
        await ws.send_text(json.dumps({"type": "connected", "run_id": run_id, "status": "connected"}))
        while True:
            event = await q.get()
            if run_id and event.get("run_id") and event["run_id"] != run_id:
                continue
            await ws.send_text(json.dumps(event, ensure_ascii=False, default=str))
    except WebSocketDisconnect:
        pass
    finally:
        events.unsubscribe(q)

