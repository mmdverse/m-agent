"""Autonomous Large Task orchestration: ingest -> ledger -> parallel plan -> continuous run."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from typing import Any

from app.core import config
from app.ingest.budget import ModelCapacity, estimate_tokens
from app.ingest.chunks import chunk_text, sha256_text
from app.ingest.extract import extract_chunk
from app.ingest.store import IngestionStore

logger = logging.getLogger("magent.ingest.runner")

LARGE_MESSAGE_CHARS = 6000
LARGE_MESSAGE_LINES = 150
LARGE_ATTACHMENT_BYTES = 1_000_000

# UTICE ingests verbatim TEXT only (mirrors files.manager.TEXT_EXT minus .svg).
# Images/audio/video/archives/binaries are exempt: they have native multimodal
# paths, and slicing raw bytes into "chunks" for requirement extraction only
# wastes a blocking pass before the real turn (a 405 KB screenshot used to
# become ~56 fake-text chunks and ~56 sequential LLM calls).
_INGEST_TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".rst", ".json", ".jsonl", ".ndjson", ".xml",
    ".html", ".htm", ".css", ".scss", ".less", ".js", ".jsx", ".ts", ".tsx",
    ".mjs", ".cjs", ".py", ".sh", ".bash", ".zsh", ".csv", ".tsv", ".yaml",
    ".yml", ".toml", ".ini", ".conf", ".sql", ".log", ".tex", ".java", ".c",
    ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".kt",
    ".r", ".vue", ".svelte", ".graphql", ".proto", ".tf", ".nix", ".ipynb",
}
LARGE_ATTACHMENT_LINES = 150


def is_large_task(message: str, attachments: list[str] | None = None,
                  *, force: bool = False) -> bool:
    if force:
        return True
    msg = str(message or "")
    if len(msg) >= LARGE_MESSAGE_CHARS or len(msg.splitlines()) >= LARGE_MESSAGE_LINES:
        return True
    for p in attachments or []:
        try:
            from app.files.manager import files
            resolved = files.resolve(p, must_exist=True)
            if not resolved.is_file():
                continue
            if resolved.suffix.lower() not in _INGEST_TEXT_SUFFIXES:
                continue  # binary/media attachment: native tools handle it
            if resolved.stat().st_size >= LARGE_ATTACHMENT_BYTES:
                return True
            txt = resolved.read_text(encoding="utf-8", errors="replace")
            if len(txt.splitlines()) >= LARGE_ATTACHMENT_LINES:
                return True
        except Exception:
            continue
    return False


class LargeTaskRunner:
    """Owns lossless ingestion + persistent execution state for one large run."""

    def __init__(self, task_id: str, *, client: Any = None, model_id: str = "",
                 capacity: ModelCapacity | None = None):
        self.task_id = str(task_id)
        self.store = IngestionStore(self.task_id)
        self.client = client
        self.model_id = model_id
        self.capacity = capacity or ModelCapacity(input_tokens=32000, output_tokens=4096,
                                                  source="fallback")

    async def ingest(
        self,
        message: str,
        attachments: list[str] | None = None,
        *,
        client: Any = None,
        model_id: str = "",
        capacity: ModelCapacity | None = None,
        on_progress: Any = None,
    ) -> dict:
        """Register every source verbatim, chunk losslessly, process ALL chunks.

        Resumable: chunks already done (verified by sha256) are skipped on restart.
        """
        client = client or self.client
        model_id = model_id or self.model_id
        capacity = capacity or self.capacity
        if client is None and model_id:
            from app.providers.manager import get_client
            from app.database.models import ModelConfig, Provider, SessionLocal
            with SessionLocal() as db:
                m = db.get(ModelConfig, model_id)
                p = db.get(Provider, m.provider_id) if m else None
                client = get_client(db, p) if p else None
        self.client = client
        self.model_id = model_id
        self.capacity = capacity

        # 1. Direct message source (even if huge — no silent cut).
        msg = str(message or "")
        if len(msg) >= 800 or len(msg.splitlines()) >= 20:
            self._register_source("message", msg, name="user_message", kind="message")
        # 2. Attachments: read FULL original file from workspace (no 200K cap).
        for p in attachments or []:
            try:
                from app.files.manager import files
                resolved = files.resolve(p, must_exist=True)
                if not resolved.is_file():
                    continue
                if resolved.suffix.lower() not in _INGEST_TEXT_SUFFIXES:
                    continue  # binary/media: never chunk raw bytes as text
                text = resolved.read_text(encoding="utf-8", errors="replace")
                sid = "att-" + sha256_text(str(p))[:12]
                self._register_source(sid, text, name=resolved.name, kind="attachment",
                                      path=files.rel(resolved))
            except Exception as exc:
                logger.exception("ingest_attachment_failed path=%s", p)
                self.store.save_ledger({"attachment_errors": [
                    {"path": str(p), "error": str(exc)[:400]}]})

        # 3. Process EVERY pending chunk verbatim; retry transient failures
        # until all chunks are done (continuous execution, resume after restart).
        from app.providers.errors import ContextOverflowError, RequestTooLargeError
        for round_no in range(8):
            pending = self.store.pending_chunks()
            if not pending:
                break
            for i, chunk in enumerate(pending, 1):
                body = self.store.chunk_text(chunk["id"])
                try:
                    reqs = await extract_chunk(
                        client=self.client, model_id=self.model_id,
                        chunk=chunk, text=body, store=self.store, capacity=self.capacity,
                    )
                except (ContextOverflowError, RequestTooLargeError) as exc:
                    self.capacity = self.capacity.narrow(0.6, type(exc).__name__)
                    self.store.set_chunk_status(chunk["id"], "failed", error=str(exc))
                    continue
                self.store.add_requirements(reqs)
                if on_progress:
                    await on_progress({"chunk": chunk["id"], "index": i,
                                       "total": len(pending), "round": round_no,
                                       "requirements": len(reqs)})
            if not self.store.pending_chunks():
                break
            await asyncio.sleep(0.05)
        cov = self.store.coverage()
        complete = bool(cov) and all(v["complete"] and v["pending_chunks"] == 0
                                     for v in cov.values())
        self.store.save_ledger({
            "phase": "ingested",
            "coverage": cov,
            "coverage_complete": complete,
            "requirements_total": len(self.store.requirements()),
            "model": self.model_id,
            "capacity": self.capacity.report(),
        })
        if not complete:
            logger.warning("ingest_coverage_incomplete task=%s coverage=%s", self.task_id, cov)
        return {"coverage": cov, "complete": complete,
                "requirements": len(self.store.requirements())}

    def _register_source(self, sid: str, text: str, *, name: str, kind: str, path: str = "") -> None:
        if sid in self.store.state["sources"]:
            return
        self.store.add_source(sid, name=name, kind=kind, text=text, path=path)
        for chunk in chunk_text(text):
            self.store.register_chunk(sid, {**chunk.to_dict(), "status": "pending"}, text=chunk.text)

    def build_plan(self, *, request: str, compiled: dict | None = None,
                   agent_ids: set[str] | None = None, max_package_reqs: int = 14) -> dict:
        """Build a complete executable plan from the FULL requirements ledger.

        Independent packages get no dependencies (executed in parallel by the
        orchestrator's asyncio.gather); dependent ones preserve order. Every step
        carries exact source+line citations and re-read instructions so the
        original text can be consulted at any stage.
        """
        reqs = self.store.requirements()
        agent_ids = agent_ids or {"main", "coding", "file", "terminal", "research", "verifier"}
        if not reqs:
            return {"task_type": "general", "method": "continuous_ingestion",
                    "steps": [], "requirements": [], "coverage": self.store.coverage()}
        # Keep step count bounded even for thousands of requirements; the full
        # ledger remains persisted verbatim and every step cites exact lines.
        import math
        max_packages = 12
        if len(reqs) > max_package_reqs * max_packages:
            max_package_reqs = math.ceil(len(reqs) / max_packages)
        # Group by source + proximity of line numbers, preserving ledger order.
        packages: list[list[dict]] = []
        cur: list[dict] = []
        cur_source = None
        for r in reqs:
            if len(cur) >= max_package_reqs or (cur_source is not None and r.get("source") != cur_source):
                packages.append(cur)
                cur = []
            cur.append(r)
            cur_source = r.get("source")
        if cur:
            packages.append(cur)

        steps: list[dict] = []
        for idx, pkg in enumerate(packages):
            ids = [r["id"] for r in pkg]
            cites = [f"{r.get('source','message')}:{r['start_line']}-{r['end_line']}" for r in pkg]
            preview = pkg[:20]
            lines = "\n".join(f"- [{r['id']}] ({r['kind']}, {r.get('source')}:{r['start_line']}-{r['end_line']}) "
                              f"{r['text'][:300]}" for r in preview)
            if len(pkg) > len(preview):
                lines += (f"\n… and {len(pkg) - len(preview)} more requirements in this package "
                          f"(IDs {pkg[len(preview)]['id']}..{pkg[-1]['id']}); page through ALL of them "
                          f"with ingest_requirements(task_id='{self.task_id}', start=..., limit=100) "
                          f"and read exact original lines with ingest_source_lines. "
                          f"Never drop any requirement.")
            agent = "coding" if any(k in ("feature", "architecture", "dependency") for k in
                                    (r.get("kind") for r in pkg)) else "file"
            title = f"Implement requirements package {idx + 1}/{len(packages)} ({len(pkg)} items)"
            desc = (
                f"Implement ALL of the following extracted requirements completely, "
                f"without dropping any item.\n{lines}\n\n"
                f"Source line range: {min(r['start_line'] for r in pkg)}-{max(r['end_line'] for r in pkg)} "
                f"({len(pkg)} requirements across {len(set(r.get('source') for r in pkg))} verbatim sources).\n"
                f"Use ingest_source_lines(task_id='{self.task_id}', source_id=..., start_line=..., "
                f"end_line=...) to read the exact original text for any requirement before coding. "
                f"Use file_write (or terminal_execute) to create real files in the workspace; "
                f"do not summarize or skip requirements."
            )
            steps.append({
                "id": "utice-pkg-" + uuid.uuid4().hex[:10],
                "order_index": idx, "title": title, "description": desc,
                "agent_id": agent if agent in agent_ids else "main",
                "tool_name": None, "args": {},
                "depends_on": [], "parallel_group": None,
                "requirement_ids": ids, "sources": list(dict.fromkeys(cites))[:50],
            })
        steps.append({
            "id": "utice-verify-" + uuid.uuid4().hex[:10],
            "order_index": len(steps),
            "title": "Verify full requirement coverage and project integrity",
            "description": (
                f"Verify that ALL {len(reqs)} extracted requirements for task {self.task_id} "
                f"are implemented in real workspace files and pass available tests. "
                f"Use ingest_status(task_id='{self.task_id}') and ingest_requirements("
                f"task_id='{self.task_id}') for the full ledger; report any uncovered IDs."
            ),
            "agent_id": "verifier" if "verifier" in agent_ids else "main",
            "tool_name": None, "args": {},
            "depends_on": [s["id"] for s in steps],
            "parallel_group": None,
            "requirement_ids": [],
        })
        plan = {
            "task_type": (compiled or {}).get("artifact_type") or "code",
            "method": "continuous_ingestion",
            "steps": steps,
            "requirements": reqs,
            "coverage": self.store.coverage(),
            "ingestion": {"task_id": self.task_id, "requirement_count": len(reqs)},
        }
        self.store.save_ledger({"phase": "planned", "plan_steps": len(steps),
                                "requirements_total": len(reqs), "packages": len(packages)})
        return plan

    def record_step(self, step: dict, outcome: dict) -> None:
        ledger = self.store.ledger()
        steps = ledger.setdefault("completed_steps", [])
        if step["id"] not in steps:
            steps.append(step["id"])
        files = ledger.setdefault("files_created", [])
        for f in outcome.get("artifacts") or []:
            if f not in files:
                files.append(f)
        ledger["current_step"] = step["id"]
        ledger["status"] = outcome.get("status", "")
        ledger["test_results"] = ledger.get("test_results", [])
        self.store.save_ledger(ledger)

    def final_report(self, *, request: str, step_results: list[dict] | None = None) -> str:
        cov = self.store.coverage()
        reqs = self.store.requirements()
        ledger = self.store.ledger()
        total_lines = sum(v.get("total_lines", 0) for v in cov.values())
        covered_lines = sum(v.get("covered_lines", 0) for v in cov.values())
        files = ledger.get("files_created") or []
        fa = any(ord(ch) > 0x600 for ch in (request or ""))
        head = ("پردازش کامل ورودی و اجرای تسک" if fa else "Complete ingestion and execution")
        lines = [
            f"{head}: {covered_lines}/{total_lines} خط پردازش شد، "
            f"{len(reqs)} الزام ثبت شد، {len(files)} فایل ایجاد شد."
            if fa else
            f"{head}: {covered_lines}/{total_lines} lines processed, "
            f"{len(reqs)} requirements tracked, {len(files)} files created.",
            f"ingestion_task_id: {self.task_id}",
        ]
        if reqs:
            lines.append("requirement_ids: " + ", ".join(str(r["id"]) for r in reqs[:40])
                         + (" …" if len(reqs) > 40 else ""))
        return "\n".join(lines)
