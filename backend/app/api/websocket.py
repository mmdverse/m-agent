from __future__ import annotations
import asyncio, json
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.core.events import events

router = APIRouter()


@router.websocket("/ws/events")
async def ws_events(ws: WebSocket, run_id: str | None = None, token: str | None = None):
    # Same rule as REST: loopback is trusted (frozen frontend), everything else needs a token.
    try:
        from app.nextgen.security import check_request
        host = ws.client.host if ws.client else ""
        ok, why = check_request(client_host=host,
                                headers={"authorization": f"Bearer {token}"} if token else {},
                                path="/ws/events")
    except Exception:
        ok, why = True, "auth module unavailable"
    if not ok:
        await ws.close(code=4401)
        return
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

