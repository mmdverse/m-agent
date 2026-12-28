"""Artifact store — large tool output becomes a file + a retrievable reference.

Audit F4/T5: the orchestrator truncated every step result to 900 characters, so a
multi-step task could not carry its own work forward. Here a big result is
persisted once and referenced by id; the model can page through it on demand.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
from pathlib import Path
from typing import Any

from app.nextgen import store

INLINE_LIMIT = 2000          # chars kept verbatim in the conversation
PREVIEW_CHARS = 600


def _root() -> Path:
    from app.core import config
    root = Path(os.environ.get("M_AGENT_ARTIFACT_DIR") or (Path(config.DATA_DIR) / "artifacts"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _summary(text: str) -> str:
    first = ""
    for line in (text or "").splitlines():
        s = line.strip()
        if s:
            first = s
            break
    return (first[:200] or "binary artifact")


class ArtifactStore:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        store.init(self.db_path)

    # ------------------------------------------------------------------ write
    def put(self, *, content: str | bytes, name: str = "output.txt", tool: str = "",
            run_id: str = "", conversation_id: str = "", source_step: str = "",
            summary: str = "", mime: str = "") -> dict[str, Any]:
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        text = data.decode("utf-8", "replace") if isinstance(content, str) else ""
        aid = store.new_id("art-")
        safe = "".join(c for c in (name or "output.txt") if c.isalnum() or c in "._-")[:60] or "output.txt"
        folder = _root() / (conversation_id or "shared")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{aid}-{safe}"
        path.write_bytes(data)
        sha = hashlib.sha256(data).hexdigest()
        lines = text.count("\n") + 1 if text else 0
        rec = {
            "artifact_id": aid, "run_id": run_id, "conversation_id": conversation_id,
            "source_step": source_step, "tool": tool, "path": str(path),
            "mime": mime or (mimetypes.guess_type(safe)[0] or "text/plain"),
            "summary": (summary or _summary(text))[:300], "size": len(data), "sha256": sha,
            "lines": lines, "created_at": store.now(),
        }
        con = store.connect(self.db_path)
        try:
            con.execute(
                "INSERT INTO artifacts(artifact_id, run_id, conversation_id, source_step, tool, path,"
                " mime, summary, size, sha256, lines, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec["artifact_id"], run_id, conversation_id, source_step, tool, rec["path"],
                 rec["mime"], rec["summary"], rec["size"], sha, lines, rec["created_at"]))
        finally:
            con.close()
        return rec

    def put_if_big(self, *, content: str, name: str, tool: str = "", run_id: str = "",
                   conversation_id: str = "", source_step: str = "",
                   threshold: int = INLINE_LIMIT) -> dict[str, Any] | None:
        """Persist only when the payload is larger than what belongs inline."""
        if len(content or "") <= threshold:
            return None
        return self.put(content=content, name=name, tool=tool, run_id=run_id,
                        conversation_id=conversation_id, source_step=source_step)

    def index_file(self, *, path: str, run_id: str = "", conversation_id: str = "",
                   source_step: str = "", tool: str = "", summary: str = "") -> dict[str, Any]:
        """Register a file that already exists in the workspace (agent-produced)."""
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(str(path))
        raw = p.read_bytes()
        text = ""
        if len(raw) < 2_000_000:
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = ""
        rec = {
            "artifact_id": store.new_id("art-"), "run_id": run_id,
            "conversation_id": conversation_id, "source_step": source_step, "tool": tool,
            "path": str(p.resolve()), "mime": mimetypes.guess_type(p.name)[0] or "application/octet-stream",
            "summary": (summary or _summary(text) or p.name)[:300], "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "lines": (text.count("\n") + 1) if text else 0, "created_at": store.now(),
        }
        con = store.connect(self.db_path)
        try:
            con.execute(
                "INSERT INTO artifacts(artifact_id, run_id, conversation_id, source_step, tool, path,"
                " mime, summary, size, sha256, lines, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec["artifact_id"], run_id, conversation_id, source_step, tool, rec["path"],
                 rec["mime"], rec["summary"], rec["size"], rec["sha256"], rec["lines"],
                 rec["created_at"]))
        finally:
            con.close()
        return rec

    # ------------------------------------------------------------------ read
    def get(self, artifact_id: str) -> dict[str, Any] | None:
        con = store.connect(self.db_path)
        try:
            row = con.execute("SELECT * FROM artifacts WHERE artifact_id=?", (str(artifact_id),)).fetchone()
        finally:
            con.close()
        return dict(row) if row else None

    def read(self, artifact_id: str, *, start_line: int = 1, end_line: int | None = None,
             max_chars: int = 6000) -> dict[str, Any]:
        rec = self.get(artifact_id)
        if not rec:
            raise KeyError(f"artifact not found: {artifact_id}")
        p = Path(rec["path"])
        if not p.is_file():
            raise FileNotFoundError(rec["path"])
        raw = p.read_bytes()
        if rec["mime"] and not str(rec["mime"]).startswith("text") and rec["mime"] != "application/json":
            return {**rec, "binary": True, "content": "", "note": "binary artifact: open by path"}
        text = raw.decode("utf-8", "replace")
        lines = text.splitlines()
        start = max(1, int(start_line))
        end = int(end_line) if end_line else len(lines)
        chunk = "\n".join(lines[start - 1:end])
        truncated = len(chunk) > max_chars
        return {**rec, "binary": False, "start_line": start, "end_line": min(end, len(lines)),
                "total_lines": len(lines), "content": chunk[:max_chars], "truncated": truncated}

    def list(self, *, conversation_id: str | None = None, run_id: str | None = None,
             limit: int = 50) -> list[dict[str, Any]]:
        con = store.connect(self.db_path)
        try:
            rows = con.execute(
                "SELECT * FROM artifacts WHERE IFNULL(conversation_id,'')=? OR IFNULL(run_id,'')=?"
                " ORDER BY created_at DESC LIMIT ?",
                (str(conversation_id or ""), str(run_id or ""), int(limit))).fetchall()
        finally:
            con.close()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        con = store.connect(self.db_path)
        try:
            n = con.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
            total = con.execute("SELECT COALESCE(SUM(size),0) FROM artifacts").fetchone()[0]
        finally:
            con.close()
        return {"artifacts": int(n), "bytes": int(total)}


def inline_or_artifact(store_: ArtifactStore, *, content: str, name: str, **kw) -> tuple[str, dict | None]:
    """Return (text_for_prompt, artifact_record_or_None)."""
    rec = store_.put_if_big(content=content, name=name, **kw)
    if not rec:
        return content, None
    head = content[:PREVIEW_CHARS]
    pointer = (f"\n\n[full output saved as artifact {rec['artifact_id']} "
               f"({rec['size']} bytes, {rec['lines']} lines) — read with artifact_read("
               f"'{rec['artifact_id']}', start_line=1, end_line=200)]")
    return head + pointer, rec


def dumps(o: Any) -> str:
    return json.dumps(o, ensure_ascii=False, default=str)
