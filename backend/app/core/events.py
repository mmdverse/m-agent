"""Structured, traceable event bus backed by execution_logs and WebSocket fans."""
from __future__ import annotations
import asyncio, json, logging, uuid
from datetime import datetime, timezone
from typing import Any
from collections import defaultdict
from app.core.config import redact_secrets
from app.core.redaction import redacted_event_data
from app.database.models import SessionLocal, ExecutionLog

logger = logging.getLogger("magent.events")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish_sync(self, event_type: str, message: str = "", *, run_id: str | None = None,
                     agent: str | None = None, tool: str | None = None, status: str = "info",
                     data: dict | None = None) -> dict:
        """Fan out a frame without touching the DB or needing a running loop.

        Safe from worker threads and tool handlers; used for high-frequency UI
        frames (turn segments) that are already persisted in their own table.
        """
        try:
            redact = __import__("app.core.credentials", fromlist=["credentials"]).credentials.redact
            event = {
                "id": uuid.uuid4().hex[:12], "type": event_type, "timestamp": now(),
                "run_id": run_id, "agent": agent, "tool": tool, "status": status,
                "message": redact(message or ""),
                "data": redacted_event_data(data),
            }
        except Exception:
            # The fallback must not emit raw values: that path leaked secrets to the UI
            # whenever serialisation failed (audit 2026-12-29).
            logger.exception("emit_threadsafe_failed type=%s run_id=%s", event_type, run_id)
            event = {"id": uuid.uuid4().hex[:12], "type": event_type, "timestamp": now(),
                     "run_id": run_id, "agent": agent, "tool": tool, "status": status,
                     "message": redacted_event_data({"message": message or ""}).get("message", ""),
                     "data": redacted_event_data({"unavailable": str(data)[:200]})}
        targets = set(self._subs.get("global", set()))
        if run_id:
            targets |= self._subs.get(run_id, set())
        for q in targets:
            try:
                q.put_nowait(event)
            except Exception as e:
                from app.monitoring.swallowed import note as _note
                _note("events.subscriber_queue", e)
                pass
        return event

    def subscribe(self, channel: str = "global") -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subs[channel].add(q)
        self._subs["global"].add(q) if channel != "global" else None
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        for subs in self._subs.values():
            subs.discard(q)

    async def emit(self, event_type: str, message: str = "", *, run_id: str | None = None,
                   agent: str | None = None, tool: str | None = None, status: str = "info",
                   level: str = "INFO", component: str = "runtime", data: dict | None = None,
                   persist: bool = True) -> dict:
        event = {
            "id": uuid.uuid4().hex[:12],
            "type": event_type,
            "timestamp": now(),
            "run_id": run_id,
            "agent": agent,
            "tool": tool,
            "status": status,
            "message": __import__("app.core.credentials", fromlist=["credentials"]).credentials.redact(message or ""),
            "data": redacted_event_data(data),
        }
        # Persist real events off the event loop (best-effort; never break execution due to logging)
        if persist:
          try:
              await asyncio.to_thread(_persist_event, level, component, run_id, event["message"], event["data"])
          except Exception as e:
              from app.monitoring.swallowed import note as _note
              _note("events.persist", e)
        targets = set(self._subs.get("global", set()))
        if run_id:
            targets |= self._subs.get(run_id, set())
        for q in targets:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull as e:
                from app.monitoring.swallowed import note as _note
                _note("events.queue_full", e)
        return event

    def emit_threadsafe(self, *args, **kwargs) -> None:
        """Emit from a non-async thread."""
        loop = self._loop
        if loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(self.emit(*args, **kwargs), loop)
        else:
            # No running loop: persist log only
            try:
                with SessionLocal() as db:
                    db.add(ExecutionLog(level=kwargs.get("level", "INFO"),
                                        component=kwargs.get("component", "runtime"),
                                        run_id=kwargs.get("run_id"),
                                        message=__import__("app.core.credentials", fromlist=["credentials"]).credentials.redact(args[1] if len(args) > 1 else args[0] if args else ""),
                                        data=kwargs.get("data") or {}))
                    db.commit()
            except Exception as e:
                from app.monitoring.swallowed import note as _note
                _note("events.thread_persist", e)


def _persist_event(level: str, component: str, run_id: str | None, message: str, data: dict) -> None:
    with SessionLocal() as db:
        db.add(ExecutionLog(level=level, component=component, run_id=run_id,
                            message=message, data=data))
        db.commit()


events = EventBus()
