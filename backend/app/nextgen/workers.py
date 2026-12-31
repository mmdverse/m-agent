"""Background intelligence workers (PHASE 5).

Runs *outside* the response path, on one thread, one job at a time (Termux/ARM:
one CPU, limited RAM). Jobs live in SQLite so a restart resumes instead of losing
work, and every job is deduplicated by a key so a re-run cannot double-write.

Workers:
  summarize_extract : one model call per window that produces BOTH the rolling
                      summary AND the durable memories (token-efficient, as the
                      mission requires) — this is what makes memory independent of
                      the model choosing to call `memory_add`.
  merge_memory      : local (no model) dedupe/conflict pass.
  recover_tasks     : mark steps left `running` by a dead process as interrupted.
  probe_capacity    : record known-good input sizes learned from real calls.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from typing import Any

from app.nextgen import store
from app.nextgen.artifacts import ArtifactStore
from app.nextgen.context import estimate_tokens
from app.nextgen.eventlog import EventLog
from app.nextgen.memory import MemoryEngine
from app.nextgen.planner import Planner

MIN_EVENTS_FOR_SUMMARY = int(os.environ.get("M_AGENT_WORKER_MIN_EVENTS", "6") or 6)
MAX_EVENTS_PER_JOB = int(os.environ.get("M_AGENT_WORKER_MAX_EVENTS", "40") or 40)
SUMMARY_INPUT_TOKENS = int(os.environ.get("M_AGENT_WORKER_SUMMARY_TOKENS", "3000") or 3000)
WORKER_INTERVAL = float(os.environ.get("M_AGENT_WORKER_INTERVAL", "20") or 20)

SUMMARY_SYSTEM = (
    "You are the memory worker of a local agent runtime. You receive (a) the existing "
    "summary of an older part of a conversation and (b) new conversation events.\n"
    "Return ONLY one JSON object:\n"
    '{"summary":"<=220 words, dense, keeps decisions/constraints/ids/numbers, third person",'
    '"memories":[{"kind":"user_fact|user_preference|project_knowledge|technical_decision|'
    'important_event|solved_problem|active_goal|constraint|lesson_learned",'
    '"subject":"short stable key","content":"one self-contained sentence",'
    '"importance":0.0-1.0,"confidence":0.0-1.0}]}\n'
    "Rules: never invent. Skip small talk, transient states and secrets (keys, passwords, "
    "tokens). Prefer few high-value memories over many weak ones (0-5 per window). "
    "If nothing is durable, return an empty list. Keep Persian content in Persian."
)


class JobQueue:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        store.init(self.db_path)

    def enqueue(self, kind: str, *, dedupe_key: str = "", conversation_id: str = "",
                run_id: str = "", payload: dict | None = None) -> dict[str, Any]:
        con = store.connect(self.db_path)
        try:
            if dedupe_key:
                row = con.execute("SELECT * FROM worker_jobs WHERE dedupe_key=?", (dedupe_key,)).fetchone()
                if row:
                    return {**dict(row), "deduped": True}
            jid = store.new_id("job-")
            con.execute(
                "INSERT INTO worker_jobs(job_id, kind, dedupe_key, conversation_id, run_id, payload,"
                " status, created_at) VALUES(?,?,?,?,?,?,'queued',?)",
                (jid, kind, dedupe_key or None, conversation_id, run_id,
                 store.dumps(payload or {}), store.now()))
        finally:
            con.close()
        return {"job_id": jid, "kind": kind, "status": "queued", "deduped": False}

    def claim(self, exclude: set[str] | None = None) -> dict[str, Any] | None:
        con = store.connect(self.db_path)
        try:
            q = "SELECT * FROM worker_jobs WHERE status='queued'"
            args: list[Any] = []
            if exclude:
                q += " AND job_id NOT IN (%s)" % ",".join("?" * len(exclude))
                args.extend(sorted(exclude))
            row = con.execute(q + " ORDER BY created_at LIMIT 1", args).fetchone()
            if not row:
                return None
            cur = con.execute("UPDATE worker_jobs SET status='running', started_at=?, attempts=attempts+1"
                              " WHERE job_id=? AND status='queued'", (store.now(), row["job_id"]))
            if cur.rowcount != 1:
                return None
            return {**dict(row), "status": "running", "attempts": int(row["attempts"]) + 1}
        finally:
            con.close()

    def requeue(self, job_id: str, *, error: str = "") -> None:
        """Put a failed job back in the queue instead of losing it (resumable work)."""
        con = store.connect(self.db_path)
        try:
            con.execute("UPDATE worker_jobs SET status='queued', error=?, finished_at=NULL"
                        " WHERE job_id=?", (str(error)[:1000], job_id))
        finally:
            con.close()

    def finish(self, job_id: str, *, status: str, result: Any = None, error: str = "") -> None:
        con = store.connect(self.db_path)
        try:
            con.execute("UPDATE worker_jobs SET status=?, result=?, error=?, finished_at=?"
                        " WHERE job_id=?",
                        (status, store.dumps(result or {}), str(error)[:1000], store.now(), job_id))
        finally:
            con.close()

    def pending(self) -> int:
        con = store.connect(self.db_path)
        try:
            return int(con.execute("SELECT COUNT(*) FROM worker_jobs WHERE status='queued'").fetchone()[0])
        finally:
            con.close()

    def stats(self) -> dict[str, Any]:
        con = store.connect(self.db_path)
        try:
            by = {r[0]: r[1] for r in con.execute(
                "SELECT status, COUNT(*) FROM worker_jobs GROUP BY status")}
            last = con.execute("SELECT kind, status, finished_at, error FROM worker_jobs"
                               " ORDER BY created_at DESC LIMIT 5").fetchall()
        finally:
            con.close()
        return {"by_status": by, "recent": [dict(r) for r in last]}


def _model_call(db, *, messages: list[dict], max_tokens: int = 700) -> dict[str, Any]:
    """Run one provider call from a worker thread. Returns {ok, text, model, error}."""
    from app.router.model_router import select_model
    from app.providers.manager import get_client
    from app.providers.errors import ContextOverflowError, OutputCapError, RequestTooLargeError

    try:
        sel = select_model(db, task="summarize conversation", require_tools=False)
    except Exception as e:
        return {"ok": False, "error": f"select_model: {e}", "text": "", "model": ""}
    if not sel or not sel.model or not sel.provider:
        return {"ok": False, "error": "no enabled model configured", "text": "", "model": ""}
    client = get_client(db, sel.provider)

    async def _run() -> dict[str, Any]:
        try:
            resp = await client.chat(sel.model.model_id, messages, max_tokens=max_tokens,
                                     temperature=0.2)
            return {"ok": True, "text": str(resp.get("content") or ""),
                    "usage": resp.get("usage") or {}, "model": sel.model.model_id}
        except (ContextOverflowError, RequestTooLargeError, OutputCapError) as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "text": "",
                    "model": sel.model.model_id}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "text": "",
                    "model": sel.model.model_id}

    try:
        return asyncio.run(_run())
    except RuntimeError:  # already inside a loop (tests)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_run())
        finally:
            loop.close()


def _parse_json_object(text: str) -> dict[str, Any]:
    s = str(text or "").strip()
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        return {}
    raw = s[start:end + 1]
    for candidate in (raw, raw.replace("\n", " ")):
        try:
            obj = json.loads(candidate)
            return obj if isinstance(obj, dict) else {}
        except ValueError:
            continue
    return {}


class WorkerManager:
    """Owns the thread, the handlers and the bookkeeping."""

    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        self.queue = JobQueue(self.db_path)
        self.log = EventLog(self.db_path)
        self.memory = MemoryEngine(self.db_path)
        self.planner = Planner(self.db_path)
        self.artifacts = ArtifactStore(self.db_path)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_run: dict[str, Any] = {}
        self._last_retention: dict[str, Any] = {}
        # injectable for tests/eval harness; production uses the configured provider
        self.model_caller: Any = None

    # ------------------------------------------------------------------ handlers
    def _local_extractive_summary(self, conv: str, prev_summary: str, dialog: list,
                                  upto: int) -> str:
        """Emergency continuity summary with NO model: verbatim extraction.

        When every provider is dead, a provider switch must still hand the next
        provider (or the user) an accurate "state of the conversation". This
        invents NOTHING: it quotes the most recent user intents, the latest
        assistant state, and the newest tool evidence, most-recent-first.
        """
        parts: list[str] = ["CONTINUITY SUMMARY (extracted verbatim; no model available):"]
        if prev_summary:
            parts.append(f"Earlier: {prev_summary[:1200]}")
        umsgs = [e for e in dialog if e["event_type"] == "user_message"]
        amsgs = [e for e in dialog if e["event_type"] == "assistant_message"]
        for e in reversed(umsgs[-4:]):
            body = (e.get("content") or "").strip()[:400]
            if body:
                parts.append(f"[#{e['seq']} USER] {body}")
        for e in reversed(amsgs[-3:]):
            body = (e.get("content") or "").strip()[:500]
            if body:
                parts.append(f"[#{e['seq']} ASSISTANT] {body}")
        tools = [e for e in dialog if e["event_type"] not in ("user_message", "assistant_message")]
        for e in reversed(tools[-4:]):
            title = (e.get("content") or "").strip()[:160]
            if title:
                parts.append(f"[#{e['seq']} {e['event_type']}] {title}")
        parts.append(f"Continuity reaches event #{upto}.")
        return "\n\n".join(parts)[:4000]

    def handle_summarize_extract(self, job: dict[str, Any]) -> dict[str, Any]:
        conv = str(job.get("conversation_id") or "")
        payload = store.loads(job.get("payload"), {}) or {}
        project_id = payload.get("project_id")
        con = store.connect(self.db_path)
        try:
            last = con.execute("SELECT upto_seq, version, text FROM summaries WHERE conversation_id=?"
                               " ORDER BY version DESC LIMIT 1", (conv,)).fetchone()
        finally:
            con.close()
        last_seq = int(last["upto_seq"]) if last else 0
        prev_summary = str(last["text"]) if last else ""
        events = self.log.range(conv, start_seq=last_seq + 1, limit=MAX_EVENTS_PER_JOB)
        dialog = [e for e in events if e["event_type"] in ("user_message", "assistant_message")]
        if len(dialog) < MIN_EVENTS_FOR_SUMMARY:
            return {"skipped": True, "reason": f"only {len(dialog)} new messages (< {MIN_EVENTS_FOR_SUMMARY})"}

        lines: list[str] = []
        used = 0
        for e in reversed(dialog):
            role = "USER" if e["event_type"] == "user_message" else "ASSISTANT"
            body = (e.get("content") or "").strip()
            if not body:
                continue
            chunk = f"[#{e['seq']} {role}] {body[:1500]}"
            t = estimate_tokens(chunk)
            if used + t > SUMMARY_INPUT_TOKENS:
                break
            lines.append(chunk)
            used += t
        lines.reverse()
        upto = max(int(events[-1]["seq"]), last_seq) if events else last_seq
        messages = [
            {"role": "system", "content": SUMMARY_SYSTEM},
            {"role": "user", "content": (
                (f"EXISTING SUMMARY:\n{prev_summary[:2500]}\n\n" if prev_summary else "")
                + "NEW EVENTS:\n" + "\n".join(lines))},
        ]
        if self.model_caller is not None:
            res = self.model_caller(messages=messages, max_tokens=800)
        else:
            from app.database.models import SessionLocal
            with SessionLocal() as db:
                res = _model_call(db, messages=messages, max_tokens=800)
        if not res.get("ok"):
            # No live provider (or it errored): continuity MUST NOT die with it.
            # Store a verbatim extractive summary so a later provider switch (or the
            # context engine) still carries an accurate state of the conversation.
            fallback_summary = self._local_extractive_summary(conv, prev_summary, events, upto)
            now = store.now()
            con = store.connect(self.db_path)
            try:
                version = int(con.execute("SELECT COALESCE(MAX(version),0)+1 FROM summaries"
                                          " WHERE conversation_id=?", (conv,)).fetchone()[0])
                con.execute("INSERT INTO summaries(summary_id, conversation_id, upto_seq, version, text,"
                            " tokens, model, created_at) VALUES(?,?,?,?,?,?,?,?)",
                            (store.new_id("sum-"), conv, upto, version, fallback_summary,
                             estimate_tokens(fallback_summary), "local-extractive", now))
            finally:
                con.close()
            self.log.append(conversation_id=conv, event_type="summary_update", role="system",
                            content=f"summary v{version} (upto #{upto}, local extractive fallback)",
                            payload={"version": version, "upto_seq": upto, "fallback": True})
            return {"summary_version": version, "upto_seq": upto, "model": "local-extractive",
                    "fallback": True, "model_error": str(res.get("error") or "")[:200]}
        obj = _parse_json_object(res.get("text", ""))
        summary = str(obj.get("summary") or "").strip()
        if not summary:
            return {"error": "model returned no parseable summary", "raw": res.get("text", "")[:400]}
        now = store.now()
        con = store.connect(self.db_path)
        try:
            version = int(con.execute("SELECT COALESCE(MAX(version),0)+1 FROM summaries"
                                     " WHERE conversation_id=?", (conv,)).fetchone()[0])
            con.execute("INSERT INTO summaries(summary_id, conversation_id, upto_seq, version, text,"
                        " tokens, model, created_at) VALUES(?,?,?,?,?,?,?,?)",
                        (store.new_id("sum-"), conv, upto, version, summary,
                         estimate_tokens(summary), res.get("model", ""), now))
        finally:
            con.close()
        added = []
        for m in (obj.get("memories") or [])[:6]:
            try:
                kind = str(m.get("kind") or "project_knowledge")
                content = str(m.get("content") or "").strip()
                if len(content) < 8:
                    continue
                rec = self.memory.add(kind=kind, content=content,
                                      subject=str(m.get("subject") or ""),
                                      scope="project" if project_id else "global",
                                      project_id=project_id,
                                      importance=float(m.get("importance") or 0.6),
                                      confidence=float(m.get("confidence") or 0.6),
                                      source_kind="worker:summarize_extract",
                                      conversation_id=conv,
                                      source_event_id=f"upto#{upto}")
                added.append(rec["mem_id"])
            except Exception as e:
                added.append(f"error:{e}")
        self.log.append(conversation_id=conv, event_type="summary_update", role="system",
                        content=f"summary v{version} (upto #{upto}, {len(added)} memories)",
                        payload={"version": version, "upto_seq": upto, "memories": added})
        return {"summary_version": version, "upto_seq": upto, "memories": added,
                "model": res.get("model", ""), "events_in_window": len(dialog)}

    def handle_merge_memory(self, job: dict[str, Any]) -> dict[str, Any]:
        payload = store.loads(job.get("payload"), {}) or {}
        project_id = payload.get("project_id")
        items = self.memory.list(project_id=project_id, limit=500)
        seen: dict[str, str] = {}
        merged = 0
        for it in sorted(items, key=lambda x: (x.get("importance") or 0), reverse=True):
            key = "|".join([str(it.get("kind")), str(it.get("subject")), str(it.get("project_id"))])
            norm = " ".join(str(it.get("content") or "").lower().split())[:120]
            dedupe = f"{key}|{norm}"
            if dedupe in seen:
                self.memory.supersede(it["mem_id"], reason="duplicate of " + seen[dedupe])
                merged += 1
            else:
                seen[dedupe] = it["mem_id"]
        return {"merged": merged, "scanned": len(items)}

    def handle_recover_tasks(self, job: dict[str, Any]) -> dict[str, Any]:
        touched = self.planner.mark_stale_running()
        return {"interrupted_steps": len(touched), "steps": touched[:20]}

    def handle_index_artifact(self, job: dict[str, Any]) -> dict[str, Any]:
        payload = store.loads(job.get("payload"), {}) or {}
        path = payload.get("path")
        if not path:
            return {"error": "no path"}
        try:
            rec = self.artifacts.index_file(path=path, run_id=payload.get("run_id", ""),
                                           conversation_id=payload.get("conversation_id", ""))
            return {"artifact_id": rec["artifact_id"], "size": rec["size"]}
        except FileNotFoundError:
            return {"error": f"file not found: {path}"}

    HANDLERS = {
        "summarize_extract": handle_summarize_extract,
        "merge_memory": handle_merge_memory,
        "recover_tasks": handle_recover_tasks,
        "index_artifact": handle_index_artifact,
    }

    # ------------------------------------------------------------------ loop
    def run_once(self, limit: int = 10) -> list[dict[str, Any]]:
        done = []
        retried: set[str] = set()   # a job that just failed waits for the next tick
        for _ in range(max(1, limit)):
            job = self.queue.claim(exclude=retried)
            if not job:
                break
            handler = self.HANDLERS.get(job["kind"])
            if handler is None:
                self.queue.finish(job["job_id"], status="failed", error=f"unknown kind {job['kind']}")
                done.append({**job, "status": "failed", "error": "unknown kind"})
                continue
            try:
                result = handler(self, job)
                if result.get("error"):
                    failed = self._fail(job, str(result["error"]), result)
                    if failed["status"] == "retry":
                        retried.add(job["job_id"])
                    done.append(failed)
                else:
                    self.queue.finish(job["job_id"], status="done", result=result)
                    done.append({**job, "status": "done", "result": result})
            except Exception as e:
                failed = self._fail(job, f"{type(e).__name__}: {e}")
                if failed["status"] == "retry":
                    retried.add(job["job_id"])
                done.append(failed)
        self._last_run = {"at": store.now(), "jobs": len(done)}
        return done

    MAX_ATTEMPTS = int(os.environ.get("M_AGENT_WORKER_MAX_ATTEMPTS", "4") or 4)

    def _fail(self, job: dict[str, Any], error: str, result: Any = None) -> dict[str, Any]:
        """Retry with a bounded attempt count; never drop a job silently."""
        attempts = int(job.get("attempts") or 1)
        if attempts < self.MAX_ATTEMPTS:
            self.queue.requeue(job["job_id"], error=error)
            status = "retry"
        else:
            self.queue.finish(job["job_id"], status="failed", result=result, error=error)
            status = "failed"
        return {**job, "status": status, "error": error, "attempts": attempts}

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if self.queue.pending():
                    self.run_once(limit=3)
            except Exception as e:  # never kill the thread
                self._last_run = {"at": store.now(), "error": f"{type(e).__name__}: {e}"}
            try:
                self._maybe_run_retention()
            except Exception as e:  # never kill the thread
                self._last_retention = {"at": store.now(), "error": f"{type(e).__name__}: {e}"}
            self._stop.wait(WORKER_INTERVAL)

    def _maybe_run_retention(self) -> None:
        """The nightly sweeper: honours memory_retention_days; bounded pass, never
        a mass deletion, never kills anything in flight (summary/plan/memory kept)."""
        from app.nextgen import retention
        if not retention.due(self.db_path):
            return
        result = retention.run_once(self.db_path)
        self._last_retention = result
        try:
            import asyncio
            from app.core.events import events as _events
            if result.get("ran"):
                _events.emit_threadsafe(
                    "retention_done",
                    f"Nightly retention: pruned {result.get('events', 0)} events, "
                    f"{result.get('turn_traces', 0)} traces (older than {result.get('days')} days)",
                    component="retention", status="completed", data=result)
            else:
                _events.emit_threadsafe("retention_skipped", str(result.get("reason")),
                                        component="retention", status="info", data=result)
        except Exception:
            pass  # observability only — the sweep itself already completed

    def start(self) -> dict[str, Any]:
        if os.environ.get("M_AGENT_WORKERS", "1").strip().lower() in ("0", "false", "off"):
            return {"started": False, "reason": "disabled by M_AGENT_WORKERS"}
        if self._thread and self._thread.is_alive():
            return {"started": False, "reason": "already running"}
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="magent-workers", daemon=True)
        self._thread.start()
        return {"started": True, "interval": WORKER_INTERVAL}

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict[str, Any]:
        return {"running": bool(self._thread and self._thread.is_alive()),
                "queue": self.queue.stats(), "last_run": self._last_run,
                "last_retention": self._last_retention,
                "min_events": MIN_EVENTS_FOR_SUMMARY, "interval": WORKER_INTERVAL,
                "summary_input_tokens": SUMMARY_INPUT_TOKENS}

    # ------------------------------------------------------------------ triggers
    def maybe_schedule_summary(self, conversation_id: str, *, project_id: str | None = None,
                               force: bool = False) -> dict[str, Any]:
        """Called after a turn: enqueue only when enough new material accumulated."""
        con = store.connect(self.db_path)
        try:
            last = con.execute("SELECT upto_seq FROM summaries WHERE conversation_id=?"
                               " ORDER BY version DESC LIMIT 1", (conversation_id,)).fetchone()
            last_seq = int(last["upto_seq"]) if last else 0
            new_msgs = con.execute(
                "SELECT COUNT(*) FROM events WHERE conversation_id=? AND seq>?"
                " AND event_type IN ('user_message','assistant_message')",
                (conversation_id, last_seq)).fetchone()[0]
        finally:
            con.close()
        if not force and int(new_msgs) < MIN_EVENTS_FOR_SUMMARY:
            return {"scheduled": False, "new_messages": int(new_msgs)}
        key = f"summarize:{conversation_id}:{last_seq + int(new_msgs)}"
        return {"scheduled": True, **self.queue.enqueue("summarize_extract", dedupe_key=key,
                                                       conversation_id=conversation_id,
                                                       payload={"project_id": project_id})}


_managers: dict[str, WorkerManager] = {}


def get_workers(db_path: str) -> WorkerManager:
    if db_path not in _managers:
        _managers[db_path] = WorkerManager(db_path)
    return _managers[db_path]
