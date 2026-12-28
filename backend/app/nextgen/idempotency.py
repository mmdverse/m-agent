"""Idempotency keys for side-effecting tools (PHASE 6).

A retried step must not run `apt-get install`, `git push` or a deploy twice. The key
is derived from (run, tool, canonical args); the first successful result is stored
and replayed to any later call with the same key, with `replayed=True` so the model
knows nothing new happened.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from app.nextgen import store

# Tools whose repetition is harmful (installs, remote writes, deployments, uploads).
IDEMPOTENT_TOOLS = frozenset({
    "install_local_dependency", "project_install_dependencies", "git_clone", "git_commit",
    "git_push", "git_protect_sensitive", "deploy_start", "deploy_rollback", "ssh_upload",
    "ssh_service", "ssh_nginx", "project_build", "update_apply", "mcp_install",
})
MAX_RESULT_CHARS = 20000


def _db():
    from app.core import config
    return str(config.DB_PATH)


def key_for(*, tool: str, args: dict[str, Any], run_id: str = "", scope: str = "") -> str:
    canonical = json.dumps(args or {}, sort_keys=True, ensure_ascii=False, default=str)
    raw = f"{run_id}|{scope}|{tool}|{canonical}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def begin(*, tool: str, args: dict[str, Any], run_id: str = "", step_id: str = "",
          scope: str = "") -> tuple[str, dict[str, Any] | None]:
    """Return (key, cached_result). cached_result is not None when already completed."""
    if tool not in IDEMPOTENT_TOOLS:
        return "", None
    key = key_for(tool=tool, args=args, run_id=run_id, scope=scope)
    db = _db()
    store.init(db)
    con = store.connect(db)
    try:
        row = con.execute("SELECT status, result FROM side_effects WHERE idem_key=?", (key,)).fetchone()
        if row and row["status"] == "completed" and row["result"]:
            cached = store.loads(row["result"], None)
            if isinstance(cached, dict):
                cached = {**cached, "replayed": True,
                          "note": "replayed cached result: this side effect already ran in this run"}
                return key, cached
        if not row:
            con.execute(
                "INSERT INTO side_effects(idem_key, step_id, run_id, tool, args_hash, status, created_at)"
                " VALUES(?,?,?,?,?, 'running', ?)",
                (key, step_id, run_id, tool,
                 hashlib.sha256(json.dumps(args or {}, sort_keys=True, default=str).encode()).hexdigest()[:32],
                 store.now()))
    finally:
        con.close()
    return key, None


def finish(key: str, result: Any) -> None:
    if not key or not isinstance(result, dict):
        return
    status = str(result.get("status") or "")
    db = _db()
    con = store.connect(db)
    try:
        if status in ("completed", "starting", "running"):
            payload = json.dumps(result, ensure_ascii=False, default=str)[:MAX_RESULT_CHARS]
            con.execute("UPDATE side_effects SET status='completed', result=?, completed_at=?"
                        " WHERE idem_key=?", (payload, store.now(), key))
        else:
            con.execute("UPDATE side_effects SET status='failed', completed_at=? WHERE idem_key=?",
                        (store.now(), key))
    finally:
        con.close()


def stats(limit: int = 50) -> dict[str, Any]:
    db = _db()
    store.init(db)
    con = store.connect(db)
    try:
        by = {r[0]: r[1] for r in con.execute(
            "SELECT status, COUNT(*) FROM side_effects GROUP BY status")}
        rows = con.execute("SELECT * FROM side_effects ORDER BY created_at DESC LIMIT ?",
                           (int(limit),)).fetchall()
    finally:
        con.close()
    return {"by_status": by, "recent": [{k: r[k] for k in ("idem_key", "tool", "status", "created_at")}
                                        for r in rows]}
