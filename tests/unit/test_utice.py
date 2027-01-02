"""Unlimited Task Ingestion & Continuous Execution — full coverage unit tests."""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import config
from app.ingest.budget import (
    ModelCapacity, budget_plan, compact_history, estimate_tokens,
    split_text_to_budget, trim_tools_to_budget,
)
from app.ingest.chunks import Chunk, chunk_text, line_range, sha256_text, split_to_lines, verify_coverage
from app.ingest.context import bounded_chat, complete_long_answer
from app.ingest.extract import EXTRACT_SYSTEM, deterministic_requirements, extract_chunk, numbered_chunk
from app.ingest.runner import LargeTaskRunner, is_large_task
from app.ingest.store import IngestionStore
from app.providers.errors import (
    ContextOverflowError, OutputCapError, RequestTooLargeError, classify_http_error,
)


def _run(coro):
    return asyncio.run(coro)


class _MockClient:
    """Deterministic provider stub; records EVERY verbatim prompt it receives."""

    def __init__(self, responder=None):
        self.calls = []
        self.responder = responder or self._default

    @staticmethod
    def _default(model_id, messages, **kw):
        user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        lines = [ln for ln in user.splitlines() if ln.startswith("L")]
        reqs = []
        for ln in lines[:10]:
            if "must" in ln or "باید" in ln or ln.startswith("L") and ln.strip().endswith("."):
                num = int(ln.split("|")[0].replace("L", "").strip())
                reqs.append({"text": ln.split("|", 1)[1].strip(), "kind": "feature",
                             "start_line": num, "end_line": num,
                             "verbatim_quote": ln.split("|", 1)[1].strip()})
        return {"content": json.dumps({"requirements": reqs}, ensure_ascii=False)}

    async def chat(self, model_id, messages, **kw):
        self.calls.append({"model": model_id, "messages": messages, "kw": kw})
        return self.responder(model_id, messages, **kw)


@pytest.fixture
def ingest_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    yield tmp_path


# ── Clause 1: complete verbatim ingestion ──────────────────────────────────────

def test_chunk_text_is_lossless_on_3000_line_markdown():
    raw = "".join(f"Line {i}: {'باید' if i % 7 == 0 else 'feature'} requirement text\n" for i in range(1, 3001))
    assert len(split_to_lines(raw)) == 3000
    chunks = chunk_text(raw)
    assert len(chunks) > 10
    assert "".join(c.text for c in chunks) == raw
    cov = verify_coverage(chunks, 3000)
    assert cov["complete"] and cov["contiguous"]
    assert cov["covered_lines"] == 3000
    assert not cov["missing_lines"] and not cov["duplicate_lines"]
    assert chunks[0].start_line == 1 and chunks[-1].end_line == 3000


def test_chunk_text_preserves_mixed_persian_english_and_huge_single_line():
    huge = "X" * 45000
    raw = "باید تضمین شود\n" + huge + "\nTrailing English line\n"
    chunks = chunk_text(raw, chunk_chars=10000)
    assert "".join(c.text for c in chunks) == raw
    assert verify_coverage(chunks, 3)["complete"]
    assert huge in "".join(c.text for c in chunks)
    assert line_range(raw, 2, 2).strip() == huge


def test_numbered_chunk_uses_absolute_line_numbers():
    c = chunk_text("first\nsecond\n", chunk_lines=1)[1]
    assert numbered_chunk(c.to_dict(), c.text) == "L2 | second\n"


# ── Clause 5: persistent state, resume, verbatim re-read ───────────────────────

def test_store_is_atomic_resumable_and_idempotent(ingest_dir):
    raw = "".join(f"Line {i}: must work\n" for i in range(1, 401))
    st = IngestionStore("task-resume")
    st.add_source("src", name="spec.md", kind="attachment", text=raw)
    chunks = chunk_text(raw)
    for c in chunks:
        st.register_chunk("src", {**c.to_dict(), "status": "pending"}, text=c.text)
    for c in chunks[:1]:
        st.set_chunk_status(f"src:{c.index:06d}", "done", model="m", requirements=1)
    assert len(st.pending_chunks()) == len(chunks) - 1
    assert st.source_text("src") == raw
    assert st.source_lines("src", 3, 5) == "Line 3: must work\nLine 4: must work\nLine 5: must work\n"
    # Re-registering is idempotent; no duplicate chunks.
    for c in chunks:
        st.register_chunk("src", {**c.to_dict(), "status": "pending"}, text=c.text)
    assert len(st.state["chunks"]) == len(chunks)
    assert st.coverage()["src"]["pending_chunks"] == len(chunks) - 1
    for c in chunks[1:]:
        st.set_chunk_status(f"src:{c.index:06d}", "done")
    assert st.coverage()["src"]["complete"] is True
    assert st.coverage()["src"]["covered_lines"] == 400
    # Fresh instance reads persisted state (restart simulation).
    st2 = IngestionStore("task-resume")
    assert len(st2.pending_chunks()) == 0
    assert st2.coverage()["src"]["complete"] is True


# ── Clause 3: dynamic capacity & budget ────────────────────────────────────────

def test_capacity_discovery_from_provider_and_model():
    c1 = ModelCapacity.discover(
        provider=SimpleNamespace(advanced={"context_length": 198000, "max_output_tokens": 64000}),
        model=SimpleNamespace(capabilities={}),
    )
    assert c1.input_tokens == 198000 and c1.output_tokens == 64000
    assert c1.source == "provider_settings"
    c2 = ModelCapacity.discover(
        provider=SimpleNamespace(advanced={}),
        model=SimpleNamespace(capabilities={"max_input_tokens": 922000, "max_output_tokens": 128000}),
    )
    assert c2.input_tokens == 922000 and c2.output_tokens == 128000
    assert c2.source == "model_capabilities"
    c3 = c2.narrow(0.5, "ContextOverflowError")
    assert c3.input_tokens == 461000 and "observed_400" in c3.source
    assert ModelCapacity.discover(observed_input=32000, observed_output=4096).source == "observed_400"


def test_budget_plan_and_splitting_are_lossless():
    cap = ModelCapacity(input_tokens=2000, output_tokens=512, source="test")
    long_text = "".join(f"Line {i}: must satisfy requirement {i}\n" for i in range(1, 400))
    plan = budget_plan(cap, system_text="sys", history=[{"role": "user", "content": long_text}],
                       tool_schemas=[{"name": "file_read"}], user_text="do it")
    assert plan["input_token_budget"] > 0 and plan["output_token_budget"] > 0
    assert plan["needs_compaction"] is True
    parts = split_text_to_budget(long_text, 200)
    assert len(parts) > 5 and "".join(parts) == long_text
    assert compact_history([{"role": "user", "content": f"turn {i} " + "x" * 50} for i in range(20)],
                           100) != []
    tools = [{"function": {"name": f"tool_{i}"}} for i in range(20)] + [{"function": {"name": "file_write"}}]
    trimmed = trim_tools_to_budget(tools, 50)
    assert any(t["function"]["name"] == "file_write" for t in trimmed)
    assert len(trimmed) < len(tools)


def test_http_error_classification():
    assert classify_http_error(400, "context_length_exceeded: too many tokens") is ContextOverflowError
    assert classify_http_error(400, "invalid_max_tokens: max_tokens too large") is OutputCapError
    assert classify_http_error(413, "body_too_large") is RequestTooLargeError
    assert classify_http_error(500, "internal") is None


# ── Clause 2 & 7: full-fidelity extraction + overflow/outage recovery ───────────

def test_extract_chunk_captures_every_chunk_with_exact_citations(ingest_dir):
    raw = "".join(f"Line {i}: must satisfy requirement {i}\n" for i in range(1, 601))
    st = IngestionStore("extract-ok")
    st.add_source("src", name="spec.md", kind="attachment", text=raw)
    chs = chunk_text(raw)
    for ch in chs:
        st.register_chunk("src", {**ch.to_dict(), "status": "pending"}, text=ch.text)
    client = _MockClient()
    reqs = []
    for ch in chs:
        reqs.extend(_run(extract_chunk(client=client, model_id="m", chunk=ch.to_dict(),
                                       text=ch.text, store=st,
                                       capacity=ModelCapacity(32000, 4096, "test"))))
    assert len(client.calls) >= len(chs)
    assert len(reqs) == 10 * len(chs)
    assert all(r["source"] == "src" and 1 <= r["start_line"] <= 600 for r in reqs)
    assert sorted(r["start_line"] for r in reqs)[:5] == [1, 2, 3, 4, 5]
    assert st.coverage()["src"]["complete"] is True


def test_extract_chunk_recovers_from_400_413_without_losing_text(ingest_dir):
    raw = "".join(f"Line {i}: must satisfy requirement {i}\n" for i in range(1, 241))
    st = IngestionStore("extract-overflow")
    st.add_source("src", name="spec.md", kind="attachment", text=raw)
    ch = chunk_text(raw, chunk_chars=100000, chunk_lines=1000)[0]
    st.register_chunk("src", {**ch.to_dict(), "status": "pending"}, text=ch.text)
    calls = []
    def responder(model_id, messages, **kw):
        user = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
        calls.append(user)
        if len(user) > 2500:
            raise ContextOverflowError("context_length_exceeded")
        return {"content": json.dumps({"requirements": []})}
    reqs = _run(extract_chunk(client=_MockClient(responder), model_id="m",
                              chunk=ch.to_dict(), text=ch.text, store=st,
                              capacity=ModelCapacity(32000, 4096, "test")))
    assert len(calls) > 1, "must split on 400 instead of dropping content"
    assert all("L" in c for c in calls)
    assert st.coverage()["src"]["complete"] is True
    # Every line that matched a detector appears in deterministic fallback ledger.
    assert len(reqs) >= 200


def test_extract_chunk_survives_provider_outage_with_deterministic_ledger(ingest_dir):
    raw = "باید فایلها ساخته شود\nمحدودیت: بدون حذف جزئیات\n"
    st = IngestionStore("extract-outage")
    st.add_source("src", name="spec.md", kind="attachment", text=raw)
    ch = chunk_text(raw)[0]
    st.register_chunk("src", {**ch.to_dict(), "status": "pending"}, text=ch.text)
    def outage(model_id, messages, **kw):
        raise RuntimeError("provider offline")
    reqs = _run(extract_chunk(client=_MockClient(outage), model_id="m",
                              chunk=ch.to_dict(), text=ch.text, store=st))
    assert len(reqs) == 2
    assert reqs[0]["start_line"] == 1 and reqs[0]["verbatim_quote"] == "باید فایلها ساخته شود"
    assert st.coverage()["src"]["complete"] is True


def test_bounded_chat_splits_oversized_payload_and_recovers_413():
    cap = ModelCapacity(4000, 512, "test")
    raw = "".join(f"Line {i}: verbatim content that must survive\n" for i in range(1, 600))
    seen = []
    def responder(model_id, messages, **kw):
        text = str(messages[-1].get("content") or "")
        seen.append(text)
        if len(text) > 6000:
            raise RequestTooLargeError("body_too_large")
        return {"content": "ok"}
    res = _run(bounded_chat(client=_MockClient(responder), model_id="m",
                            messages=[{"role": "system", "content": "sys"},
                                      {"role": "user", "content": raw}],
                            capacity=cap))
    assert res["chunks"] > 1
    assert "".join("Line" for _ in seen)
    # Lossless: every line number appeared exactly once across all chunk prompts.
    numbers = [int(line.split()[1].rstrip(":")) for text in seen for line in text.splitlines()
               if line.startswith("Line ")]
    assert numbers == list(range(1, 600))


def test_complete_long_answer_never_truncates():
    cap = ModelCapacity(8000, 100, "test")
    step = {"n": 0}
    def responder(model_id, messages, **kw):
        step["n"] += 1
        if step["n"] > 3:
            return {"content": "<DONE>"}
        return {"content": f"Part{step['n']} " + "a" * 20}
    out = _run(complete_long_answer(client=_MockClient(responder), model_id="m",
                                    prompt="Write long answer", capacity=cap))
    assert out.startswith("Part1") and "Part2" in out and "Part3" in out


# ── Clause 4 & 6: autonomous parallel plan + large task orchestration ───────────

def test_large_task_detection_and_plan_parallelism(ingest_dir):
    md = "".join(f"Line {i}: must implement feature {i}\n" for i in range(1, 500))
    assert is_large_task(md) is True
    assert is_large_task("سلام") is False
    runner = LargeTaskRunner("plan-parallel")
    runner.store.add_source("src", name="spec.md", kind="attachment", text=md)
    for c in chunk_text(md):
        runner.store.register_chunk("src", {**c.to_dict(), "status": "done"}, text=c.text)
        runner.store.set_chunk_status(f"src:{c.index:06d}", "done")
    runner.store.add_requirements([
        {"id": f"R{i}", "text": f"must implement feature {i}", "kind": "feature",
         "source": "src", "start_line": i, "end_line": i, "verbatim_quote": "",
         "depends_on": [], "priority": "high"}
        for i in range(1, 41)
    ])
    plan = runner.build_plan(request="Build all", max_package_reqs=10)
    assert len(plan["steps"]) >= 5
    assert any(s["depends_on"] for s in plan["steps"])  # final verification ordered last
    assert all("ingest_source_lines" in s["description"] for s in plan["steps"][:-1])
    assert sum(len(s["requirement_ids"]) for s in plan["steps"]) == 40
    report = runner.final_report(request="Build all")
    assert "40" in report and "plan-parallel" in report


def test_large_task_exempts_binary_attachments(ingest_dir, monkeypatch):
    """Regression: a 405 KB screenshot used to trigger UTICE (old 30 KB
    threshold) and burn ~56 sequential LLM calls chunking JPEG bytes as text.
    Binary/media attachments are exempt at any size; the text trigger is 1 MB."""
    from app.files.manager import files
    from app.ingest.runner import LARGE_ATTACHMENT_BYTES

    img = ingest_dir / "shot.jpg"
    img.write_bytes(b"\xff\xd8" + b"\x00" * (2 * 1024 * 1024))  # 2 MB "photo"
    monkeypatch.setattr(files, "resolve", lambda path, must_exist=False: img)
    assert is_large_task("سلام", ["shot.jpg"]) is False

    runner = LargeTaskRunner("binary-exempt")
    res = _run(runner.ingest("سلام", ["shot.jpg"], client=_MockClient(), model_id="m",
                             capacity=ModelCapacity(32000, 4096, "test")))
    assert runner.store.coverage() == {}          # nothing registered, zero chunks
    assert res["requirements"] == 0   # void of extraction calls on the image bytes

    big_txt = ingest_dir / "spec.txt"
    big_txt.write_text("x" * LARGE_ATTACHMENT_BYTES + "\n", encoding="utf-8")
    monkeypatch.setattr(files, "resolve", lambda path, must_exist=False: big_txt)
    assert is_large_task("سلام", ["spec.txt"]) is True   # >= 1 MB text triggers

    small_txt = ingest_dir / "note.txt"
    small_txt.write_text("short\n", encoding="utf-8")
    monkeypatch.setattr(files, "resolve", lambda path, must_exist=False: small_txt)
    assert is_large_task("سلام", ["note.txt"]) is False


def test_runner_ingest_resumes_after_mid_processing_error(ingest_dir):
    raw = "".join(f"Line {i}: must work\n" for i in range(1, 180))
    st = IngestionStore("runner-resume")
    st.add_source("src", name="spec.md", kind="attachment", text=raw)
    # Pre-mark first chunks done, simulate restart mid-run.
    chs = chunk_text(raw)
    for c in chs[:1]:
        st.register_chunk("src", {**c.to_dict(), "status": "done"}, text=c.text)
        st.set_chunk_status(f"src:{c.index:06d}", "done")
    runner = LargeTaskRunner("runner-resume")
    client = _MockClient()
    res = _run(runner.ingest("short", [], client=client, model_id="m",
                             capacity=ModelCapacity(32000, 4096, "test")))
    assert res["complete"] is True
    assert runner.store.coverage()["src"]["covered_lines"] == 179


# ── Clause 9: full line-coverage audit & untouched fixed caps ───────────────────

def test_no_unnecessary_fixed_caps_remain():
    assert config.MAX_TOOL_OUTPUT == 0
    assert config.limit_output("x" * 100000) == "x" * 100000
    from app.files.manager import files
    from app.multimodal import documents
    from app.memory.history import conversation_messages
    import inspect
    assert inspect.signature(files.read).parameters["max_chars"].default == 0
    assert inspect.signature(documents.DocumentEngine.read).parameters["max_chars"].default == 0
    assert inspect.signature(conversation_messages).parameters["max_chars"].default == 0


def test_unlimited_file_read_of_300k_chars(ingest_dir, monkeypatch):
    from app.files.manager import files
    big = "".join(f"Line {i}: must preserve verbatim content\n" for i in range(1, 10001))
    p = ingest_dir / "huge_spec.md"
    p.write_text(big, encoding="utf-8")
    monkeypatch.setattr(files, "resolve", lambda path, must_exist=False: p)
    monkeypatch.setattr(files, "rel", lambda path: "huge_spec.md")
    out = files.read("huge_spec.md")
    assert out["truncated"] is False
    assert out["content"] == big
