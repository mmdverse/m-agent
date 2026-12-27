"""Persistent ingestion + execution state (survives errors, model switches, restarts)."""
from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

from app.core import config

ROOT = config.DATA_DIR / "ingestion"


def _atomic_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, path)


def _atomic_read(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class IngestionStore:
    """One directory per task: sources, verbatim chunks, requirements, execution ledger."""

    def __init__(self, task_id: str):
        self.task_id = str(task_id or "default")
        self.dir = ROOT / self.task_id
        self.chunks_dir = self.dir / "chunks"
        self.sources_dir = self.dir / "sources"
        self.state_path = self.dir / "state.json"
        self.requirements_path = self.dir / "requirements.json"
        self.ledger_path = self.dir / "ledger.json"
        self._lock = threading.RLock()
        self.chunks_dir.mkdir(parents=True, exist_ok=True)
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self.state = _atomic_read(self.state_path, {
            "task_id": self.task_id, "sources": {}, "chunks": {}, "status": "created",
        })

    def save_state(self) -> None:
        with self._lock:
            _atomic_write(self.state_path, self.state)

    def add_source(self, source_id: str, *, name: str, kind: str,
                   text: str | None = None, path: str | None = None,
                   total_lines: int = 0, total_chars: int = 0,
                   sha256: str = "") -> dict:
        """Persist the exact original source text (full fidelity, re-readable forever)."""
        with self._lock:
            sid = str(source_id)
            if text is not None:
                src_file = self.sources_dir / (sid + ".txt")
                src_file.write_text(text, encoding="utf-8")
                total_chars = len(text)
                total_lines = len(text.splitlines())
            rec = {
                "id": sid, "name": name, "kind": kind, "path": path or "",
                "source_file": str(self.sources_dir / (sid + ".txt")) if text is not None else "",
                "total_lines": total_lines, "total_chars": total_chars, "sha256": sha256,
                "chunk_ids": [],
            }
            self.state["sources"][sid] = rec
            self.save_state()
            return rec

    def source_text(self, source_id: str) -> str:
        rec = self.state["sources"].get(source_id) or {}
        f = rec.get("source_file")
        if f and Path(f).is_file():
            return Path(f).read_text(encoding="utf-8")
        p = rec.get("path")
        if p and Path(p).is_file():
            return Path(p).read_text(encoding="utf-8", errors="replace")
        return ""

    def source_lines(self, source_id: str, start_line: int, end_line: int | None = None) -> str:
        from app.ingest.chunks import line_range
        return line_range(self.source_text(source_id), start_line, end_line)

    def register_chunk(self, source_id: str, chunk: dict, *, text: str) -> dict:
        """Store chunk verbatim; idempotent by sha256 so restart never duplicates."""
        with self._lock:
            cid = f"{source_id}:{chunk['index']:06d}"
            existing = self.state["chunks"].get(cid)
            if existing and existing.get("sha256") == chunk["sha256"] and existing.get("status") == "done":
                return existing
            cfile = self.chunks_dir / (cid.replace(":", "_") + ".txt")
            cfile.write_text(text, encoding="utf-8")
            rec = {**chunk, "id": cid, "source_id": source_id,
                   "chunk_file": str(cfile), "status": chunk.get("status", "pending"),
                   "error": "", "attempts": 0, "model": "", "requirements": 0}
            self.state["chunks"][cid] = rec
            src = self.state["sources"].get(source_id)
            if src and cid not in src["chunk_ids"]:
                src["chunk_ids"].append(cid)
            self.save_state()
            return rec

    def set_chunk_status(self, chunk_id: str, status: str, *, error: str = "",
                         model: str = "", requirements: int | None = None) -> dict | None:
        with self._lock:
            rec = self.state["chunks"].get(chunk_id)
            if not rec:
                return None
            rec["status"] = status
            rec["error"] = str(error)[:1000]
            if model:
                rec["model"] = model
            if requirements is not None:
                rec["requirements"] = requirements
            rec["attempts"] = int(rec.get("attempts") or 0) + (1 if status in ("processing", "failed") else 0)
            self.save_state()
            return dict(rec)

    def chunk_text(self, chunk_id: str) -> str:
        rec = self.state["chunks"].get(chunk_id) or {}
        f = rec.get("chunk_file")
        return Path(f).read_text(encoding="utf-8") if f and Path(f).is_file() else ""

    def pending_chunks(self, source_id: str | None = None) -> list[dict]:
        return [c for c in self.state["chunks"].values()
                if c.get("status") in ("pending", "failed", "processing")
                and (source_id is None or c.get("source_id") == source_id)]

    def coverage(self, source_id: str | None = None) -> dict:
        from app.ingest.chunks import verify_coverage
        out: dict[str, Any] = {}
        for sid, src in self.state["sources"].items():
            if source_id and sid != source_id:
                continue
            cs = [c for c in self.state["chunks"].values() if c.get("source_id") == sid]
            out[sid] = {
                **verify_coverage(cs, int(src.get("total_lines") or 0)),
                "processed_chunks": sum(1 for c in cs if c.get("status") == "done"),
                "failed_chunks": sum(1 for c in cs if c.get("status") == "failed"),
                "pending_chunks": sum(1 for c in cs if c.get("status") != "done"),
            }
        return out

    def add_requirements(self, items: list[dict]) -> int:
        with self._lock:
            reqs = _atomic_read(self.requirements_path, [])
            known = {r.get("id") for r in reqs}
            sigs = {(r.get("source"), r.get("start_line"), r.get("end_line"),
                     str(r.get("text") or "").strip()) for r in reqs}
            added = 0
            for it in items or []:
                rid = str(it.get("id") or uuid.uuid4().hex[:12])
                sig = (it.get("source"), it.get("start_line"), it.get("end_line"),
                       str(it.get("text") or "").strip())
                if rid in known or sig in sigs:
                    continue
                reqs.append({"id": rid, **it})
                known.add(rid)
                sigs.add(sig)
                added += 1
            _atomic_write(self.requirements_path, reqs)
            return added

    def requirements(self) -> list[dict]:
        return _atomic_read(self.requirements_path, [])

    def save_ledger(self, ledger: dict) -> None:
        with self._lock:
            cur = _atomic_read(self.ledger_path, {})
            cur.update(ledger)
            cur["task_id"] = self.task_id
            _atomic_write(self.ledger_path, cur)

    def ledger(self) -> dict:
        return _atomic_read(self.ledger_path, {"task_id": self.task_id})
