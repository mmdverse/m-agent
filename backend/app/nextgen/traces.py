"""Per-turn observability (PHASE 11).

Every model call writes one trace row: what the context engine decided, how many
tokens each block cost, what got dropped, and how long each phase took. Without
this, "the agent got dumber" is undebuggable.
"""
from __future__ import annotations

from typing import Any

from app.nextgen import store


def record(*, conversation_id: str = "", run_id: str = "", step_id: str = "",
           model: str = "", provider: str = "", input_tokens: int = 0, output_tokens: int = 0,
           context_tokens: int = 0, tool_calls: int = 0, retries: int = 0,
           recovery_events: int = 0, build_ms: float = 0.0, model_ms: float = 0.0,
           total_ms: float = 0.0, blocks: Any = None, dropped: Any = None,
           notes: Any = None, db_path: str | None = None) -> dict[str, Any]:
    from app.core import config
    db = db_path or str(config.DB_PATH)
    tid = store.new_id("tr-")
    row = {
        "trace_id": tid, "conversation_id": conversation_id, "run_id": run_id, "step_id": step_id,
        "model": model, "provider": provider, "input_tokens": int(input_tokens),
        "output_tokens": int(output_tokens), "context_tokens": int(context_tokens),
        "tool_calls": int(tool_calls), "retries": int(retries),
        "recovery_events": int(recovery_events), "build_ms": float(build_ms),
        "model_ms": float(model_ms), "total_ms": float(total_ms),
        "blocks": store.dumps(blocks or []), "dropped": store.dumps(dropped or []),
        "notes": store.dumps(notes or {}), "created_at": store.now(),
    }
    try:
        con = store.connect(db)
        try:
            con.execute(
                "INSERT INTO turn_traces(trace_id, conversation_id, run_id, step_id, model, provider,"
                " input_tokens, output_tokens, context_tokens, tool_calls, retries, recovery_events,"
                " build_ms, model_ms, total_ms, blocks, dropped, notes, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (tid, conversation_id, run_id, step_id, model, provider, row["input_tokens"],
                 row["output_tokens"], row["context_tokens"], row["tool_calls"], row["retries"],
                 row["recovery_events"], row["build_ms"], row["model_ms"], row["total_ms"],
                 row["blocks"], row["dropped"], row["notes"], row["created_at"]))
        finally:
            con.close()
    except Exception:
        pass
    return row


def summary(db_path: str | None = None, limit: int = 200) -> dict[str, Any]:
    from app.core import config
    db = db_path or str(config.DB_PATH)
    con = store.connect(db)
    try:
        rows = con.execute("SELECT * FROM turn_traces ORDER BY created_at DESC LIMIT ?",
                           (int(limit),)).fetchall()
    finally:
        con.close()
    rows = [dict(r) for r in rows]
    if not rows:
        return {"turns": 0}
    def avg(k: str) -> float:
        vals = [float(r.get(k) or 0) for r in rows]
        return round(sum(vals) / len(vals), 2)
    return {"turns": len(rows), "avg_input_tokens": avg("input_tokens"),
            "avg_context_tokens": avg("context_tokens"), "avg_build_ms": avg("build_ms"),
            "avg_model_ms": avg("model_ms"), "avg_total_ms": avg("total_ms"),
            "avg_tool_calls": avg("tool_calls"), "retries": sum(int(r.get("retries") or 0) for r in rows)}
