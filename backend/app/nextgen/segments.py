"""Turn segments — the progressive, replayable trace of one assistant turn.

One turn is still **one assistant message** in history (that keeps context, memory
and summarisation clean). Inside it, a turn is a sequence of segments:

    think -> plan -> tool_call -> tool_result -> recovery -> verify -> answer

Segments are persisted here, streamed to the UI as `segment` frames, and embedded as
a compact digest in the assistant message metadata so a page reload can rebuild the
timeline without re-running anything.

Design rules:
  * compact by default: a think line is the model's own pre-tool sentence, trimmed;
  * never invent reasoning: if a provider returns no text before a tool call, the
    segment says what tool runs, not what the model "thought";
  * best-effort: a failed segment write must never break a run;
  * message bodies stay clean — segments are a side channel, not prompt content.
"""
from __future__ import annotations

import os
from typing import Any

from app.nextgen import store

KINDS = ("think", "plan", "tool_call", "tool_result", "recovery", "verify",
         "artifact", "answer", "note", "repair")
STATUSES = ("running", "ok", "error", "skipped", "info")
MAX_TITLE = 200
MAX_BODY = 4000
DIGEST_LIMIT = 60


def enabled() -> bool:
    return os.getenv("M_AGENT_SEGMENTS", "1") not in ("0", "false", "False", "off")


def _con(db_path: str):
    return store.connect(db_path)


def _db_path() -> str:
    from app.core import config
    return str(config.DB_PATH)


def _redact(text: str) -> str:
    """Segments are a second logging path; secrets must be redacted before storage."""
    try:
        from app.core.credentials import credentials
        return credentials.redact(text)
    except Exception:
        return text


def _clean(text: Any, limit: int) -> str:
    return _redact(" ".join(str(text or "").split()))[:limit]


def _frame(seg: dict[str, Any]) -> None:
    """Best-effort live frame; a dead socket must never affect the run."""
    if not enabled():
        return
    try:
        from app.core.events import events
        events.publish_sync("segment", seg.get("title", ""), run_id=seg.get("run_id") or None,
                            tool=seg.get("tool") or None, status=seg.get("status", "info"),
                            data=seg)
    except Exception:
        pass


def append(*, run_id: str, kind: str, conversation_id: str = "", step_id: str = "",
           title: str = "", body: str = "", status: str = "ok", tool: str = "",
           duration_ms: float = 0.0, tokens: int = 0, payload: Any = None,
           db_path: str | None = None, broadcast: bool = True) -> dict[str, Any] | None:
    """Append one segment. Returns the stored row (or None when disabled)."""
    if not enabled() or not str(run_id or "").strip():
        return None
    kind = kind if kind in KINDS else "note"
    status = status if status in STATUSES else "info"
    db = db_path or _db_path()
    try:
        store.init(db)
        seg_id = store.new_id("seg-")
        ts = store.now()
        con = _con(db)
        try:
            con.execute("BEGIN IMMEDIATE")
            seq = int(con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM turn_segments"
                                  " WHERE run_id=?", (str(run_id),)).fetchone()[0])
            con.execute(
                "INSERT INTO turn_segments(segment_id, conversation_id, run_id, step_id, seq,"
                " kind, status, title, body, tool, duration_ms, tokens, payload, created_at,"
                " updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (seg_id, str(conversation_id or ""), str(run_id), str(step_id or ""), seq,
                 kind, status, _clean(title, MAX_TITLE), _redact(str(body or ""))[:MAX_BODY],
                 str(tool or ""), float(duration_ms or 0.0), int(tokens or 0),
                 store.dumps(payload) if payload is not None else "", ts, ts))
            con.execute("COMMIT")
        finally:
            con.close()
        seg = {"segment_id": seg_id, "conversation_id": str(conversation_id or ""),
               "run_id": str(run_id), "step_id": str(step_id or ""), "seq": seq, "kind": kind,
               "status": status, "title": _clean(title, MAX_TITLE),
               "body": _redact(str(body or ""))[:MAX_BODY], "tool": str(tool or ""),
               "duration_ms": round(float(duration_ms or 0.0), 1), "tokens": int(tokens or 0),
               "payload": payload or {}, "created_at": ts, "updated_at": ts}
        if broadcast:
            _frame(seg)
        return seg
    except Exception:
        import logging
        logging.getLogger("magent.nextgen.segments").exception(
            "segment_append_failed run_id=%s kind=%s", run_id, kind)
        return None


def update(segment_id: str, *, status: str | None = None, title: str | None = None,
           body: str | None = None, duration_ms: float | None = None, tokens: int | None = None,
           payload: Any = None, db_path: str | None = None,
           broadcast: bool = True) -> dict[str, Any] | None:
    if not enabled() or not segment_id:
        return None
    db = db_path or _db_path()
    sets: list[str] = []
    args: list[Any] = []
    if status is not None:
        sets.append("status=?")
        args.append(status if status in STATUSES else "info")
    if title is not None:
        sets.append("title=?")
        args.append(_clean(title, MAX_TITLE))
    if body is not None:
        sets.append("body=?")
        args.append(_redact(str(body))[:MAX_BODY])
    if duration_ms is not None:
        sets.append("duration_ms=?")
        args.append(float(duration_ms))
    if tokens is not None:
        sets.append("tokens=?")
        args.append(int(tokens))
    if payload is not None:
        sets.append("payload=?")
        args.append(store.dumps(payload))
    sets.append("updated_at=?")
    args.append(store.now())
    try:
        con = _con(db)
        try:
            con.execute(f"UPDATE turn_segments SET {', '.join(sets)} WHERE segment_id=?",
                        (*args, segment_id))
        finally:
            con.close()
        seg = get(segment_id, db_path=db)
        if seg and broadcast:
            _frame(seg)
        return seg
    except Exception:
        import logging
        logging.getLogger("magent.nextgen.segments").exception(
            "segment_update_failed segment_id=%s", segment_id)
        return None


def get(segment_id: str, *, db_path: str | None = None) -> dict[str, Any] | None:
    db = db_path or _db_path()
    try:
        con = _con(db)
        try:
            row = con.execute("SELECT * FROM turn_segments WHERE segment_id=?",
                              (str(segment_id),)).fetchone()
        finally:
            con.close()
    except Exception:
        return None
    return _row(row) if row else None


def _row(row) -> dict[str, Any]:
    seg = {k: row[k] for k in row.keys()}
    seg["payload"] = store.loads(seg.get("payload"), {}) or {}
    return seg


def list_segments(run_id: str, *, limit: int = 500, db_path: str | None = None) -> list[dict[str, Any]]:
    db = db_path or _db_path()
    try:
        con = _con(db)
        try:
            rows = con.execute("SELECT * FROM turn_segments WHERE run_id=? ORDER BY seq ASC"
                               " LIMIT ?", (str(run_id), int(limit))).fetchall()
        finally:
            con.close()
    except Exception:
        return []
    return [_row(r) for r in rows]


def by_conversation(conversation_id: str, *, limit: int = 200,
                    db_path: str | None = None) -> list[dict[str, Any]]:
    db = db_path or _db_path()
    try:
        con = _con(db)
        try:
            rows = con.execute("SELECT * FROM turn_segments WHERE conversation_id=?"
                               " ORDER BY created_at DESC LIMIT ?",
                               (str(conversation_id), int(limit))).fetchall()
        finally:
            con.close()
    except Exception:
        return []
    return [_row(r) for r in reversed(rows)]


def digest(run_id: str, *, limit: int = DIGEST_LIMIT,
           db_path: str | None = None) -> list[dict[str, Any]]:
    """Compact list for `messages.metadata_json` — title/status only, no bodies."""
    out: list[dict[str, Any]] = []
    for seg in list_segments(run_id, limit=limit, db_path=db_path):
        out.append({"seq": seg["seq"], "kind": seg["kind"], "status": seg["status"],
                    "title": seg["title"], "tool": seg["tool"],
                    "duration_ms": seg["duration_ms"]})
    return out


def clear(run_id: str, *, db_path: str | None = None) -> int:
    db = db_path or _db_path()
    con = _con(db)
    try:
        cur = con.execute("DELETE FROM turn_segments WHERE run_id=?", (str(run_id),))
        return int(cur.rowcount or 0)
    finally:
        con.close()


def stats(db_path: str | None = None) -> dict[str, Any]:
    db = db_path or _db_path()
    try:
        store.init(db)
        con = _con(db)
        try:
            total = int(con.execute("SELECT COUNT(*) FROM turn_segments").fetchone()[0])
            runs = int(con.execute("SELECT COUNT(DISTINCT run_id) FROM turn_segments").fetchone()[0])
            by_kind = {r[0]: r[1] for r in con.execute(
                "SELECT kind, COUNT(*) FROM turn_segments GROUP BY kind")}
        finally:
            con.close()
        return {"segments": total, "runs": runs, "by_kind": by_kind, "enabled": enabled()}
    except Exception as e:
        return {"segments": 0, "runs": 0, "by_kind": {}, "error": str(e), "enabled": enabled()}


# --------------------------------------------------------------------- helpers
def think_from_model(*, run_id: str, conversation_id: str = "", step_id: str = "",
                     text: str = "", db_path: str | None = None) -> dict[str, Any] | None:
    """A think segment from the model's own words before a tool call (no invention)."""
    body = str(text or "").strip()
    if len(body) < 4:
        return None
    first = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
    return append(run_id=run_id, conversation_id=conversation_id, step_id=step_id,
                  kind="think", status="info", title=first, body=body[:1200],
                  db_path=db_path)


def summarize_args(tool: str, args: dict[str, Any] | None) -> str:
    """Short, redaction-safe description of a tool invocation."""
    a = args or {}
    for key in ("command", "path", "query", "url", "artifact_id", "task_id", "package"):
        v = a.get(key)
        if isinstance(v, str) and v.strip():
            text = " ".join(v.split())
            return f"{tool}: {text[:110]}"
    keys = ", ".join(list(a)[:4])
    return f"{tool}({keys})" if keys else tool
