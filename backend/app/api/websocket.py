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


# Same-origin bridge to the 100% local magent-voice service (127.0.0.1:8766).
# Lets the browser reach the voice engine from any host/port or HTTPS preview
# without exposing port 8766 outside localhost.
@router.websocket("/ws/voice-events")
async def ws_voice_events(ws: WebSocket):
    import os
    import websockets
    port = int(os.environ.get("M_AGENT_VOICE_WS_PORT", "8766"))
    await ws.accept()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/voice-events") as upstream:
            async def to_upstream():
                try:
                    while True:
                        await upstream.send(await ws.receive_text())
                except (WebSocketDisconnect, RuntimeError):
                    pass
                except websockets.exceptions.ConnectionClosed:
                    pass

            async def to_browser():
                try:
                    async for msg in upstream:
                        await ws.send_text(msg.decode("utf-8", "replace") if isinstance(msg, bytes) else msg)
                except (WebSocketDisconnect, websockets.exceptions.ConnectionClosed):
                    pass

            tasks = [asyncio.create_task(to_upstream()), asyncio.create_task(to_browser())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
    except Exception:
        pass
    finally:
        try:
            await ws.close()
        except Exception:
            pass
