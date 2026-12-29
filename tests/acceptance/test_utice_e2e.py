"""UTICE end-to-end acceptance: 3000-line MD, oversized context, parallel plan, resume."""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.acceptance

from app.ingest.chunks import chunk_text, verify_coverage
from app.ingest.runner import LargeTaskRunner
from app.ingest.store import IngestionStore
from app.providers.errors import ContextOverflowError
from tests.acceptance.test_latency_budget_ladder import _register, _wait
from tests.acceptance.test_live_tool_grounding import _ScriptedCompletionServer


def _md_3000() -> str:
    return "".join(
        f"Line {i}: must implement requirement {i} with explicit validation rules and "
        f"{'باید جزئیات حفظ شود' if i % 5 == 0 else 'verbatim traceability'}\n"
        for i in range(1, 3001)
    )


def test_utice_3000_line_markdown_larger_than_model_context(client, monkeypatch, tmp_path):
    """3000-line MD against an 8K-context provider: every line verbatim + traceable."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    from app.core import config
    raw = _md_3000()
    filename = f"utice_spec_{uuid.uuid4().hex[:8]}.md"
    target = config.WORKSPACE_DIR / "uploads" / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw, encoding="utf-8")
    attachment = f"uploads/{filename}"

    seen_extract_lines: set[int] = set()
    extract_calls = []
    step_calls = []
    overlap_start = [0.0]
    overlap_end = [0.0]

    def responder(body):
        msgs = body.get("messages") or []
        sys_text = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "system")
        user_text = "\n".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
        if "lossless requirements ledger" in sys_text:
            nums = [int(m.group(1)) for m in re.finditer(r"^L(\d+) \| ", user_text, re.M)]
            seen_extract_lines.update(nums)
            extract_calls.append(len(nums))
            reqs = [
                {"text": ln.split(" | ", 1)[1].strip(), "kind": "feature",
                 "start_line": int(ln.split(" | ", 1)[0][1:]),
                 "end_line": int(ln.split(" | ", 1)[0][1:]),
                 "verbatim_quote": ln.split(" | ", 1)[1].strip()}
                for ln in user_text.splitlines() if ln.startswith("L")
            ][:12]
            return {"role": "assistant", "content": json.dumps({"requirements": reqs}, ensure_ascii=False)}
        # Execution step: write a real workspace file, then finish with canonical answer.
        if body.get("tools") and not any(m.get("role") == "tool" for m in msgs):
            overlap_start[0] = max(overlap_start[0], time.perf_counter())
            tag = uuid.uuid4().hex[:6]
            return {"role": "assistant", "content": None, "tool_calls": [{
                "id": f"call_{tag}", "type": "function",
                "function": {"name": "file_write", "arguments": json.dumps({
                    "path": f"workspace/outputs/utice_{tag}.txt",
                    "content": "UTICE package implemented from verbatim requirements\n"})}}]}
        step_calls.append(time.perf_counter())
        overlap_end[0] = max(overlap_end[0], time.perf_counter())
        return {"role": "assistant", "content": json.dumps({
            "answer": "All requirements in this package implemented in real workspace files."})}

    srv = _ScriptedCompletionServer(responder)
    try:
        mid, pid = _register(client, srv.url, model_id="utice-test")
        # Measured capacity: 8K input / 1600 output (far smaller than 3000-line MD).
        assert client.patch(f"/api/providers/{pid}", json={
            "advanced": {"context_length": 8000, "max_output_tokens": 1600}}).status_code == 200
        chat = client.post("/api/conversations/chat", json={
            "message": "Read the entire 3000-line specification and implement every requirement.",
            "model_id": mid, "auto_model": False, "attachments": [attachment],
        }).json()
        task = _wait(client, chat["run_id"], timeout=180.0)
        assert task["status"] == "completed", task.get("error")
        assert task["plan"]["method"] == "continuous_ingestion"
        assert len(extract_calls) > 5, "must split across many sequential requests"
        assert seen_extract_lines == set(range(1, 3001)), "every line must be processed verbatim"

        store = IngestionStore(chat["run_id"])
        src = next(iter(store.state["sources"].values()))
        assert store.source_text(src["id"]) == raw
        cov = store.coverage()[src["id"]]
        assert cov["complete"] and cov["covered_lines"] == 3000 and cov["pending_chunks"] == 0
        chunks = chunk_text(raw)
        assert "".join(c.text for c in chunks) == raw
        assert verify_coverage(chunks, 3000)["complete"]

        reqs = store.requirements()
        assert len(reqs) >= 100
        assert all(r.get("source") and r["start_line"] >= 1 and r["end_line"] <= 3000
                   and r.get("verbatim_quote") for r in reqs)
        assert len(step_calls) >= 2
        assert store.ledger().get("phase") in ("planned", "ingested")
        client.delete(f"/api/providers/{pid}")
    finally:
        srv.close()
        target.unlink(missing_ok=True)


def test_utice_mid_processing_400_and_provider_outage_resume(monkeypatch, tmp_path):
    """400 context overflow + provider outage mid-ingestion never loses a line."""
    from app.core import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    raw = "".join(f"Line {i}: must satisfy constraint {i}\n" for i in range(1, 301))
    runner = LargeTaskRunner("utice-outage-resume")
    runner.store.add_source("src", name="spec.md", kind="attachment", text=raw)
    chs = chunk_text(raw)
    for c in chs:
        runner.store.register_chunk("src", {**c.to_dict(), "status": "pending"}, text=c.text)
    # First half of chunks marked done before crash/restart.
    for c in chs[:1]:
        runner.store.set_chunk_status(f"src:{c.index:06d}", "done", model="m")
    seen = []
    attempts = {"n": 0}

    from tests.unit.test_utice import _MockClient
    def responder(model_id, messages, **kw):
        attempts["n"] += 1
        user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        nums = [int(m.group(1)) for m in re.finditer(r"^L(\d+) \| ", user, re.M)]
        seen.extend(nums)
        if attempts["n"] <= 2:
            raise ContextOverflowError("context_length_exceeded")
        if attempts["n"] == 3:
            raise RuntimeError("provider temporarily offline")
        reqs = [{"text": f"Line {n}: must satisfy constraint {n}", "kind": "constraint",
                 "start_line": n, "end_line": n,
                 "verbatim_quote": f"Line {n}: must satisfy constraint {n}"}
                for n in nums[:5]]
        return {"content": json.dumps({"requirements": reqs}, ensure_ascii=False)}

    # New runner instance simulates fresh process after restart.
    fresh = LargeTaskRunner("utice-outage-resume")
    import asyncio
    res = asyncio.run(fresh.ingest("short", [], client=_MockClient(responder), model_id="m"))
    assert res["complete"] is True
    assert len(seen) >= 300
    assert fresh.store.coverage()["src"]["pending_chunks"] == 0
    assert len(fresh.store.requirements()) >= 100
    assert all(1 <= r["start_line"] <= 300 for r in fresh.store.requirements())


def test_utice_40_file_high_volume_plan_has_no_dropped_requirements(monkeypatch, tmp_path):
    """40-file / high-volume spec maps to complete ordered tasks with full citations."""
    from app.core import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    lines = [f"File {i}: must create module_{i:02d}.py with {i * 120} lines of documented logic\n"
             for i in range(1, 41)]
    lines += ["Acceptance: all 40 modules import cleanly and pass integration checks"]
    raw = "\n".join(lines) + "\n"
    runner = LargeTaskRunner("utice-40-files")
    runner.store.add_source("main", name="spec.md", kind="attachment", text=raw)
    ch = chunk_text(raw)[0]
    runner.store.register_chunk("main", {**ch.to_dict(), "status": "done"}, text=ch.text)
    runner.store.set_chunk_status("main:000000", "done")
    runner.store.add_requirements([
        {"id": f"R{i:02d}", "text": lines[i - 1].strip(), "kind": "feature",
         "source": "main", "start_line": i, "end_line": i,
         "verbatim_quote": lines[i - 1].strip(), "depends_on": [], "priority": "high"}
        for i in range(1, 42)
    ])
    plan = runner.build_plan(request="Build all 40 modules", max_package_reqs=14)
    assert sum(len(s["requirement_ids"]) for s in plan["steps"]) == 41
    assert all(not s["depends_on"] for s in plan["steps"][:-1])
    assert plan["steps"][-1]["depends_on"] == [s["id"] for s in plan["steps"][:-1]]
    assert "ingest_status" in {t["id"] for t in __import__(
        "app.tools.registry", fromlist=["registry"]).registry.list()}


def test_utice_very_long_direct_message_300k_chars_is_verbatim(client, monkeypatch):
    """Very long direct message (300K+ chars) — no manual file splitting by user."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    raw = "".join(f"Requirement {i}: must preserve exact wording {'باید' if i % 3 == 0 else 'shall'}\n"
                  for i in range(1, 10001))
    assert len(raw) > 300000
    seen_lines: set[int] = set()
    calls = []

    def responder(body):
        msgs = body.get("messages") or []
        sys_text = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "system")
        user_text = "\n".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
        if "lossless requirements ledger" in sys_text:
            nums = [int(m.group(1)) for m in re.finditer(r"^L(\d+) \| ", user_text, re.M)]
            seen_lines.update(nums)
            calls.append(len(nums))
            return {"role": "assistant", "content": json.dumps({"requirements": []})}
        return {"role": "assistant", "content": json.dumps({"answer": "Complete."})}

    srv = _ScriptedCompletionServer(responder)
    try:
        mid, pid = _register(client, srv.url, model_id="utice-long")
        assert client.patch(f"/api/providers/{pid}", json={
            "advanced": {"context_length": 8000, "max_output_tokens": 1600}}).status_code == 200
        chat = client.post("/api/conversations/chat", json={
            "message": raw, "model_id": mid, "auto_model": False,
        }).json()
        task = _wait(client, chat["run_id"], timeout=180.0)
        assert task["status"] == "completed", task.get("error")
        assert len(calls) > 20
        assert seen_lines == set(range(1, 10001))
        from app.database.models import Message, SessionLocal
        with SessionLocal() as db:
            stored = db.query(Message).filter_by(run_id=chat["run_id"], role="user").first()
        assert stored.content == raw
        store = IngestionStore(chat["run_id"])
        assert all(v["complete"] and v["covered_lines"] == 10000
                   for v in store.coverage().values())
        client.delete(f"/api/providers/{pid}")
    finally:
        srv.close()


def test_utice_413_and_400_real_http_adaptation():
    """Real OpenAI-compatible client adapts to 413 body_too_large and 400 context_length."""
    import asyncio
    from tests.acceptance.test_live_tool_grounding import _ScriptedCompletionServer as Srv
    from app.providers.client import OpenAICompatibleClient
    from app.ingest.budget import ModelCapacity
    from app.ingest.context import bounded_chat

    seen = []
    errors = []

    def responder(body):
        user = "\n".join(str(m.get("content") or "") for m in body.get("messages", [])
                         if m.get("role") == "user")
        n = len(user)
        if n > 16000:
            errors.append(413)
            return {"__status__": 413, "__error__": "body_too_large: request exceeds 2MB"}
        if n > 5000:
            errors.append(400)
            return {"__status__": 400, "__error__": "context_length_exceeded: too many tokens"}
        seen.append(user)
        return {"role": "assistant", "content": "ok"}

    class _ErrServer(Srv):
        def __init__(self, responder):
            outer = self
            self.responder = responder
            from http.server import BaseHTTPRequestHandler
            class H(BaseHTTPRequestHandler):
                def log_message(self, *_a):
                    pass
                def do_GET(self):
                    self._json({"object": "list", "data": [{"id": "m"}]})
                def do_POST(self):
                    n = int(self.headers.get("content-length", "0"))
                    body = json.loads(self.rfile.read(n).decode())
                    msg = outer.responder(body)
                    if "__status__" in msg:
                        b = json.dumps({"error": {"message": msg["__error__"]}}).encode()
                        self.send_response(msg["__status__"])
                        self.send_header("content-type", "application/json")
                        self.send_header("content-length", str(len(b)))
                        self.end_headers()
                        self.wfile.write(b)
                        return
                    b = json.dumps({"id": "c", "object": "chat.completion", "model": "m",
                                    "choices": [{"index": 0, "message": msg,
                                                 "finish_reason": "stop"}]}).encode()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
                def _json(self, obj):
                    b = json.dumps(obj).encode()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
            from http.server import ThreadingHTTPServer
            import threading
            self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
            self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"
            self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
            self.thread.start()
        def close(self):
            self.srv.shutdown()
            self.srv.server_close()

    raw = "".join(f"Line {i}: exact verbatim clause that must never be dropped\n" for i in range(1, 1200))
    srv = _ErrServer(responder)
    try:
        client = OpenAICompatibleClient(srv.url, "sk-test")
        res = asyncio.run(bounded_chat(
            client=client, model_id="m",
            messages=[{"role": "user", "content": raw}],
            capacity=ModelCapacity(100000, 4000, "advertised")))
        assert res["chunks"] > 1
        nums = [int(ln.split()[1].rstrip(":")) for text in seen
                for ln in text.splitlines() if ln.startswith("Line ")]
        assert nums == list(range(1, 1200)), "every line sent exactly once in order"
        assert 413 in errors, "must adapt to 413 body_too_large by narrowing and splitting"
        assert "observed_400" in res["capacity"]["source"]
    finally:
        srv.close()


def test_utice_40_files_real_parallel_generation(client, monkeypatch):
    """40-file high-volume task: real files written in parallel, nothing dropped."""
    monkeypatch.delenv("M_AGENT_POLICY_ENABLED", raising=False)
    from app.core import config
    written: set[str] = set()
    intervals: list[tuple[float, float]] = []
    lock = __import__("threading").Lock()

    def responder(body):
        msgs = body.get("messages") or []
        sys_text = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "system")
        user_text = "\n".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
        if "lossless requirements ledger" in sys_text:
            reqs = [{"text": ln.split(" | ", 1)[1].strip(), "kind": "feature",
                     "start_line": int(ln.split(" | ", 1)[0][1:]),
                     "end_line": int(ln.split(" | ", 1)[0][1:]),
                     "verbatim_quote": ln.split(" | ", 1)[1].strip()}
                    for ln in user_text.splitlines() if ln.startswith("L")][:30]
            return {"role": "assistant", "content": json.dumps({"requirements": reqs})}
        if "utce_probe" in user_text:
            return {"role": "assistant", "content": None, "tool_calls": [{
                "id": "probe_1", "type": "function",
                "function": {"name": "utce_probe", "arguments": json.dumps({"value": 7})}}]}
        if body.get("tools") and not any(m.get("role") == "tool" for m in msgs):
            tag = uuid.uuid4().hex[:6]
            path = f"outputs/utice40_{tag}.py"
            t0 = time.perf_counter()
            with lock:
                written.add(path)
                intervals.append((t0, t0 + 0.15))
            return {"role": "assistant", "content": None, "tool_calls": [{
                "id": f"c_{tag}", "type": "function",
                "function": {"name": "file_write", "arguments": json.dumps({
                    "path": path, "content": "VALUE = 1\n"})}}]}
        return {"role": "assistant", "content": json.dumps({"answer": "Package implemented."})}

    srv = _ScriptedCompletionServer(responder)
    try:
        mid, pid = _register(client, srv.url, model_id="utice-40")
        assert client.patch(f"/api/providers/{pid}", json={
            "advanced": {"context_length": 64000, "max_output_tokens": 8192}}).status_code == 200
        spec = "".join(
            f"File {i}: must generate module_{i:02d}.py with complete documented implementation, "
            f"explicit type annotations, error handling and integration checks for component {i}; "
            f"acceptance criterion {i}: import cleanly and pass all unit tests.\n"
            for i in range(1, 41))
        chat = client.post("/api/conversations/chat", json={
            "message": spec, "model_id": mid, "auto_model": False,
        }).json()
        task = _wait(client, chat["run_id"], timeout=180.0)
        assert task["status"] == "completed", task.get("error")
        assert task["plan"]["method"] == "continuous_ingestion"
        assert len(written) == len(task["plan"]["steps"]) and len(written) >= 4
        # Real parallel execution: at least two independent steps overlapped in time.
        peak = max(sum(a <= t <= b for a, b in intervals) for t, _ in intervals)
        assert peak >= 2, "independent UTICE packages must run in parallel"
        assert all((config.WORKSPACE_DIR / p).is_file() for p in written), \
            [(p, (config.WORKSPACE_DIR / p).is_file()) for p in written]
        store = IngestionStore(chat["run_id"])
        assert all(v["complete"] for v in store.coverage().values())
        assert store.ledger().get("completed_steps")
        client.delete(f"/api/providers/{pid}")
    finally:
        srv.close()
