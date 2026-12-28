"""PHASE 5/6 — artifact store with slices, background workers, resumability."""
from __future__ import annotations

import json


def test_artifact_put_and_slice_read(arts):
    body = "\n".join(f"line {i}" for i in range(1, 101))
    rec = arts.put(content=body, name="log.txt", tool="terminal_execute", run_id="r1",
                   conversation_id="c1", source_step="s1")
    assert rec["artifact_id"].startswith("art-")
    assert rec["size"] == len(body.encode())
    assert len(rec["sha256"]) == 64
    got = arts.read(rec["artifact_id"], start_line=10, end_line=12)
    assert "line 10" in got["content"] and "line 12" in got["content"]
    assert "line 13" not in got["content"]
    assert got["total_lines"] >= 100


def test_artifact_index_file_and_list(arts, tmp_path):
    f = tmp_path / "report.md"
    f.write_text("# Report\n" + "body " * 200)
    rec = arts.index_file(path=str(f), run_id="r1", conversation_id="c1", source_step="s2")
    assert rec["path"].endswith("report.md")
    listed = arts.list(conversation_id="c1")
    assert any(a["artifact_id"] == rec["artifact_id"] for a in listed)


def test_big_output_becomes_artifact(db, arts):
    text = "x" * 50000
    rec = arts.put_if_big(content=text, name="huge.txt", run_id="r1")
    assert rec is not None and rec["artifact_id"].startswith("art-")
    assert arts.read(rec["artifact_id"])["content"].startswith("x")
    # small payloads stay inline
    assert arts.put_if_big(content="tiny", name="t.txt") is None


def test_stats(arts):
    arts.put(content="a", name="a.txt", conversation_id="c1")
    st = arts.stats()
    assert st["artifacts"] >= 1 and st["bytes"] >= 1


# ------------------------------------------------------------------ workers
def _stub_caller(payload: dict):
    """Same contract as the real provider helper: {ok, text, model}."""
    def call(*, messages, max_tokens=700, **kw):
        return {"ok": True, "text": json.dumps(payload, ensure_ascii=False), "model": "stub"}
    return call


def test_summarize_extract_one_call(db, log, mem):
    from app.nextgen.workers import WorkerManager
    for i in range(20):
        log.message(conversation_id="c1", role="user" if i % 2 == 0 else "assistant",
                    content=f"پیام {i}", run_id="r1")
    w = WorkerManager(db)
    w.model_caller = _stub_caller({
        "summary": "کاربر درباره پروژه صحبت کرد",
        "memories": [{"kind": "user_fact", "content": "کاربر روی پروژه m-agent کار می‌کند",
                      "importance": 0.9},
                     {"kind": "technical_decision", "content": "SQLite برای ذخیره‌سازی انتخاب شد"}]})
    w.maybe_schedule_summary("c1", force=True)
    done = w.run_once()
    assert done and done[0]["status"] == "done"
    res = done[0]["result"]
    assert res["summary_version"] == 1
    assert res["upto_seq"] >= 20
    assert len(res["memories"]) >= 1
    # memories exist without any memory tool being called by the model
    hits = mem.retrieve("پروژه", limit=5)
    assert hits
    st = w.status()
    assert st["queue"]["by_status"].get("done", 0) >= 1


def test_worker_jobs_are_idempotent(db, log):
    from app.nextgen.workers import WorkerManager
    log.message(conversation_id="c1", role="user", content="سلام")
    w = WorkerManager(db)
    w.model_caller = _stub_caller({"summary": "s"})
    a = w.maybe_schedule_summary("c1", force=True)
    b = w.maybe_schedule_summary("c1", force=True)
    assert a["job_id"] == b["job_id"], "the same window must not be summarised twice"


def test_failed_job_is_retried_not_lost(db, log):
    from app.nextgen.workers import WorkerManager
    for i in range(8):
        log.message(conversation_id="c1", role="user" if i % 2 == 0 else "assistant", content=f"x{i}")
    calls = {"n": 0}

    def boom(*, messages, max_tokens=700, **kw):
        calls["n"] += 1
        raise RuntimeError("provider down")

    w = WorkerManager(db)
    w.model_caller = boom
    w.maybe_schedule_summary("c1", force=True)
    first = w.run_once()
    assert first[0]["status"] == "retry", "a failed job must be retried, not dropped"
    assert w.status()["queue"]["by_status"].get("queued", 0) >= 1
    again = w.run_once()
    assert again and again[0]["attempts"] == 2, "the retry must keep counting attempts"


def test_summary_advances_window(db, log):
    from app.nextgen.workers import WorkerManager
    for i in range(30):
        log.message(conversation_id="c1", role="user", content=f"m{i}")
    w = WorkerManager(db)
    w.model_caller = _stub_caller({"summary": "خلاصه"})
    w.maybe_schedule_summary("c1", force=True)
    w.run_once()
    for i in range(30, 45):
        log.message(conversation_id="c1", role="user", content=f"m{i}")
    w.maybe_schedule_summary("c1", force=True)
    w.run_once()
    from app.nextgen import store
    con = store.connect(db)
    try:
        rows = con.execute("SELECT version, upto_seq FROM summaries WHERE conversation_id='c1'"
                           " ORDER BY version").fetchall()
    finally:
        con.close()
    assert len(rows) >= 2 and rows[-1]["version"] > rows[0]["version"]
    assert rows[-1]["upto_seq"] >= rows[0]["upto_seq"]
