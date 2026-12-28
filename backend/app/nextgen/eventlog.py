"""Append-only event log — the source of truth for everything a conversation contains.

Why: the audit (F1/C1) showed the prompt window *was* the only record, so dropping
turns to fit a model destroyed information permanently. Here nothing is ever
deleted or rewritten; context assembly merely selects a view of these events.

Guarantees
  * monotonic `seq` per conversation (allocated inside an IMMEDIATE transaction)
  * one event per source message (`source_message_id` unique) -> idempotent migration
  * every write is additive; existing rows are never updated (except payload merge
    for tool results, which is an append-only "completion" of the same event)
"""
from __future__ import annotations

import json
from typing import Any, Iterable

from app.nextgen import store

EVENT_TYPES = (
    "user_message", "assistant_message", "tool_call", "tool_result", "task_state",
    "plan_revision", "error", "recovery", "memory_update", "artifact_created",
    "summary_update", "policy_decision",
)


class EventLog:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        store.init(self.db_path)

    # ---------------------------------------------------------------- write
    def _con(self):
        return store.connect(self.db_path)

    def append(self, *, conversation_id: str, event_type: str, run_id: str = "",
               role: str = "", content: str = "", payload: Any = None,
               metadata: Any = None, source_message_id: str = "",
               created_at: str = "", dedupe: bool = False) -> dict[str, Any]:
        """Append one event. `dedupe` makes the call idempotent per source_message_id."""
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event_type: {event_type}")
        cid = str(conversation_id or "")
        con = self._con()
        try:
            con.execute("BEGIN IMMEDIATE")
            if dedupe and source_message_id:
                row = con.execute("SELECT * FROM events WHERE source_message_id=?",
                                  (source_message_id,)).fetchone()
                if row:
                    con.execute("COMMIT")
                    return dict(row)
            seq = con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE conversation_id=?",
                              (cid,)).fetchone()[0]
            eid = store.new_id("ev-")
            ts = created_at or store.now()
            con.execute(
                "INSERT INTO events(event_id, conversation_id, run_id, seq, event_type, role,"
                " content, payload, metadata, source_message_id, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (eid, cid, str(run_id or ""), int(seq), event_type, role or "",
                 content or "", store.dumps(payload) if payload is not None else "",
                 store.dumps(metadata) if metadata is not None else "",
                 source_message_id or "", ts),
            )
            con.execute("COMMIT")
            return {"event_id": eid, "conversation_id": cid, "run_id": run_id, "seq": int(seq),
                    "event_type": event_type, "role": role, "content": content,
                    "payload": payload, "metadata": metadata, "created_at": ts}
        except Exception:
            try:
                con.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            con.close()

    def message(self, *, conversation_id: str, role: str, content: str, run_id: str = "",
                message_id: str = "", created_at: str = "", tool_calls: Any = None,
                metadata: Any = None) -> dict[str, Any]:
        et = "user_message" if role == "user" else (
            "assistant_message" if role == "assistant" else "tool_result")
        payload = {"tool_calls": tool_calls} if tool_calls else None
        return self.append(conversation_id=conversation_id, event_type=et, run_id=run_id,
                           role=role, content=content or "", payload=payload,
                           metadata=metadata, source_message_id=message_id or "",
                           created_at=created_at, dedupe=bool(message_id))

    def tool_call(self, *, conversation_id: str, run_id: str, tool: str, args: Any,
                  call_id: str = "") -> dict[str, Any]:
        return self.append(conversation_id=conversation_id, event_type="tool_call", run_id=run_id,
                           role="assistant", content="", payload={"tool": tool, "args": args,
                                                                   "call_id": call_id})

    def tool_result(self, *, conversation_id: str, run_id: str, tool: str, status: str,
                    output: str = "", call_id: str = "", meta: Any = None,
                    artifact_id: str = "") -> dict[str, Any]:
        return self.append(conversation_id=conversation_id, event_type="tool_result", run_id=run_id,
                           role="tool", content=(output or "")[:20000],
                           payload={"tool": tool, "status": status, "call_id": call_id,
                                    "artifact_id": artifact_id}, metadata=meta)

    def task_state(self, *, conversation_id: str, run_id: str, state: str, detail: Any = None) -> dict[str, Any]:
        return self.append(conversation_id=conversation_id, event_type="task_state", run_id=run_id,
                           role="system", content=state, payload=detail)

    def plan_revision(self, *, conversation_id: str, run_id: str, revision: int,
                      reason: str, diff: Any = None) -> dict[str, Any]:
        return self.append(conversation_id=conversation_id, event_type="plan_revision",
                           run_id=run_id, role="system", content=f"revision {revision}: {reason}",
                           payload=diff)

    def error(self, *, conversation_id: str, run_id: str, message: str, detail: Any = None) -> dict[str, Any]:
        return self.append(conversation_id=conversation_id, event_type="error", run_id=run_id,
                           role="system", content=str(message)[:2000], payload=detail)

    # ---------------------------------------------------------------- read
    def head_seq(self, conversation_id: str) -> int:
        con = self._con()
        try:
            row = con.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE conversation_id=?",
                              (str(conversation_id),)).fetchone()
            return int(row[0] or 0)
        finally:
            con.close()

    def count(self, conversation_id: str | None = None) -> int:
        con = self._con()
        try:
            if conversation_id is None:
                return int(con.execute("SELECT COUNT(*) FROM events").fetchone()[0])
            return int(con.execute("SELECT COUNT(*) FROM events WHERE conversation_id=?",
                                   (str(conversation_id),)).fetchone()[0])
        finally:
            con.close()

    def stats(self) -> dict[str, Any]:
        con = self._con()
        try:
            total = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            convs = con.execute("SELECT COUNT(DISTINCT conversation_id) FROM events").fetchone()[0]
            by_type = {r[0]: r[1] for r in con.execute(
                "SELECT event_type, COUNT(*) FROM events GROUP BY event_type ORDER BY 2 DESC")}
        finally:
            con.close()
        return {"events": int(total), "conversations": int(convs), "by_type": by_type}

    def tail(self, conversation_id: str, limit: int = 20) -> list[dict[str, Any]]:
        con = self._con()
        try:
            rows = con.execute(
                "SELECT * FROM events WHERE conversation_id=? ORDER BY seq DESC LIMIT ?",
                (str(conversation_id), int(limit))).fetchall()
        finally:
            con.close()
        return list(reversed([self._row(r) for r in rows]))

    def range(self, conversation_id: str, *, start_seq: int = 0, end_seq: int | None = None,
              limit: int = 500) -> list[dict[str, Any]]:
        q = "SELECT * FROM events WHERE conversation_id=? AND seq>=?"
        args: list[Any] = [str(conversation_id), int(start_seq)]
        if end_seq is not None:
            q += " AND seq<=?"
            args.append(int(end_seq))
        q += " ORDER BY seq ASC LIMIT ?"
        args.append(int(limit))
        con = self._con()
        try:
            rows = con.execute(q, args).fetchall()
        finally:
            con.close()
        return [self._row(r) for r in rows]

    def get(self, event_id: str) -> dict[str, Any] | None:
        con = self._con()
        try:
            row = con.execute("SELECT * FROM events WHERE event_id=?", (str(event_id),)).fetchone()
        finally:
            con.close()
        return self._row(row) if row else None

    def find(self, conversation_id: str, needle: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """Exact-substring search over the log (used by tools/agents for recall)."""
        con = self._con()
        try:
            rows = con.execute(
                "SELECT * FROM events WHERE conversation_id=? AND content LIKE ?"
                " ORDER BY seq DESC LIMIT ?",
                (str(conversation_id), f"%{needle}%", int(limit))).fetchall()
        finally:
            con.close()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(r) -> dict[str, Any]:
        d = dict(r)
        d["payload"] = store.loads(d.get("payload"), {})
        d["metadata"] = store.loads(d.get("metadata"), {})
        return d

    # ---------------------------------------------------------------- migration
    def migrate_messages(self, messages: Iterable[dict[str, Any]]) -> dict[str, Any]:
        """Copy legacy messages into the log. Idempotent, order-preserving, lossless.

        `messages` items: {id, conversation_id, role, content, run_id, created_at}
        Each source message becomes exactly one event; a unique index on
        `source_message_id` makes a re-run a no-op.
        """
        inserted = skipped = 0
        by_conv: dict[str, list[dict[str, Any]]] = {}
        for m in messages:
            by_conv.setdefault(str(m.get("conversation_id") or ""), []).append(m)
        for cid, items in by_conv.items():
            items.sort(key=lambda m: (str(m.get("created_at") or ""), str(m.get("id") or "")))
            con = self._con()
            try:
                existing = {r[0] for r in con.execute(
                    "SELECT source_message_id FROM events WHERE conversation_id=? AND source_message_id<>''",
                    (cid,))}
                seq = con.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE conversation_id=?",
                                  (cid,)).fetchone()[0]
            finally:
                con.close()
            for m in items:
                mid = str(m.get("id") or "")
                if mid and mid in existing:
                    skipped += 1
                    continue
                seq += 1
                self.append(conversation_id=cid,
                            event_type="user_message" if m.get("role") == "user" else
                                       ("assistant_message" if m.get("role") == "assistant" else "tool_result"),
                            role=str(m.get("role") or ""), content=str(m.get("content") or ""),
                            run_id=str(m.get("run_id") or ""), source_message_id=mid,
                            created_at=str(m.get("created_at") or ""), dedupe=False)
                inserted += 1
        return {"inserted": inserted, "skipped": skipped}

    def verify_parity(self, messages: Iterable[dict[str, Any]]) -> dict[str, Any]:
        """Prove migration lost nothing: every source message must exist as an event."""
        total = 0
        missing: list[str] = []
        content_mismatch = 0
        for m in messages:
            total += 1
            mid = str(m.get("id") or "")
            con = self._con()
            try:
                row = con.execute("SELECT content FROM events WHERE source_message_id=?",
                                  (mid,)).fetchone() if mid else None
            finally:
                con.close()
            if row is None:
                missing.append(mid)
            elif str(row[0] or "") != str(m.get("content") or ""):
                content_mismatch += 1
        return {"source_messages": total, "missing": len(missing), "content_mismatch": content_mismatch,
                "missing_ids": missing[:10], "ok": not missing and content_mismatch == 0}


_logs: dict[str, EventLog] = {}


def get_log(db_path: str) -> EventLog:
    key = str(db_path)
    if key not in _logs:
        _logs[key] = EventLog(key)
    return _logs[key]
