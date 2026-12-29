"""Turn segments: ordering, in-place completion, replay determinism, digest, safety."""
from __future__ import annotations

import threading

import pytest


@pytest.fixture()
def seg(db, monkeypatch):
    monkeypatch.setenv("M_AGENT_SEGMENTS", "1")
    from app.nextgen import segments
    return segments


def test_sequence_and_kinds_are_ordered(seg, db):
    a = seg.append(run_id="run-1", conversation_id="c1", kind="plan", title="2 steps", db_path=db)
    b = seg.append(run_id="run-1", conversation_id="c1", kind="think", title="look first", db_path=db)
    c = seg.append(run_id="run-1", conversation_id="c1", kind="tool_call", tool="file_list",
                   status="running", title="file_list: .", db_path=db)
    seg.update(c["segment_id"], status="ok", duration_ms=12.0, body="a.txt", db_path=db)
    d = seg.append(run_id="run-1", conversation_id="c1", kind="answer", title="done", db_path=db)
    rows = seg.list_segments("run-1", db_path=db)
    assert [r["seq"] for r in rows] == [1, 2, 3, 4]
    assert [r["kind"] for r in rows] == ["plan", "think", "tool_call", "answer"]
    assert a["segment_id"] != b["segment_id"] != c["segment_id"]
    # the tool_call segment is completed in place, never duplicated
    tool_rows = [r for r in rows if r["kind"] == "tool_call"]
    assert len(tool_rows) == 1
    assert tool_rows[0]["status"] == "ok" and tool_rows[0]["duration_ms"] == 12.0
    assert tool_rows[0]["body"] == "a.txt"
    assert d["seq"] == 4


def test_runs_are_isolated_and_replay_is_deterministic(seg, db):
    seg.append(run_id="run-a", conversation_id="c1", kind="think", title="a1", db_path=db)
    seg.append(run_id="run-b", conversation_id="c1", kind="think", title="b1", db_path=db)
    seg.append(run_id="run-a", conversation_id="c1", kind="answer", title="a2", db_path=db)
    a1 = seg.list_segments("run-a", db_path=db)
    assert [r["title"] for r in a1] == ["a1", "a2"]
    assert [r["seq"] for r in a1] == [1, 2]
    assert [r["title"] for r in seg.list_segments("run-b", db_path=db)] == ["b1"]

    # replay == live: two reads of the same run are byte-identical
    snap1 = [(r["segment_id"], r["seq"], r["kind"], r["status"], r["title"]) for r in a1]
    snap2 = [(r["segment_id"], r["seq"], r["kind"], r["status"], r["title"])
             for r in seg.list_segments("run-a", db_path=db)]
    assert snap1 == snap2
    # conversation view groups both runs, oldest first
    conv = seg.by_conversation("c1", db_path=db)
    assert [r["run_id"] for r in conv] == ["run-a", "run-b", "run-a"]


def test_digest_is_compact_and_carries_no_bodies(seg, db):
    seg.append(run_id="run-d", conversation_id="c1", kind="tool_call", tool="terminal",
               status="error", title="terminal: rm -rf /", body="x" * 900, db_path=db)
    digest = seg.digest("run-d", db_path=db)
    assert digest and set(digest[0]) == {"seq", "kind", "status", "title", "tool", "duration_ms"}
    assert "body" not in digest[0]
    assert len(str(digest)) < 300


def test_failures_and_recovery_are_preserved(seg, db):
    seg.append(run_id="run-f", conversation_id="c1", kind="tool_call", tool="terminal",
               status="error", title="terminal: pytest", body="2 failed", db_path=db)
    seg.append(run_id="run-f", conversation_id="c1", kind="recovery", status="error",
               title="test_failure: run tests", body="→ repair step", db_path=db)
    rows = seg.list_segments("run-f", db_path=db)
    assert [r["kind"] for r in rows] == ["tool_call", "recovery"]
    assert all(r["status"] == "error" for r in rows)
    assert "2 failed" in rows[0]["body"] and "repair" in rows[1]["body"]


def test_unknown_kinds_fall_back_and_empty_run_is_rejected(seg, db):
    assert seg.append(run_id="", kind="think", title="x", db_path=db) is None
    row = seg.append(run_id="run-k", kind="nonsense", status="weird", title="  spaced   title  ",
                     db_path=db)
    assert row["kind"] == "note" and row["status"] == "info"
    assert row["title"] == "spaced title"


def test_disabled_switch_writes_nothing(seg, db, monkeypatch):
    monkeypatch.setenv("M_AGENT_SEGMENTS", "0")
    assert seg.append(run_id="run-off", kind="think", title="x", db_path=db) is None
    assert seg.list_segments("run-off", db_path=db) == []


def test_concurrent_appends_keep_a_dense_sequence(seg, db):
    errors: list[Exception] = []

    def worker(n: int):
        try:
            for _ in range(10):
                seg.append(run_id="run-p", conversation_id="c1", kind="think",
                           title=f"w{n}", db_path=db)
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    rows = seg.list_segments("run-p", db_path=db)
    assert len(rows) == 40
    assert [r["seq"] for r in rows] == list(range(1, 41))


def test_think_from_model_never_invents_text(seg, db):
    assert seg.think_from_model(run_id="run-t", text="", db_path=db) is None
    assert seg.think_from_model(run_id="run-t", text="  ok  ", db_path=db) is None
    row = seg.think_from_model(run_id="run-t", conversation_id="c1", db_path=db,
                               text="I should list the workspace first.\nThen answer.")
    assert row["kind"] == "think"
    assert row["title"] == "I should list the workspace first."
    assert "Then answer." in row["body"]


def test_summarize_args_prefers_the_informative_field(seg):
    assert seg.summarize_args("terminal", {"command": "pytest -q", "cwd": "/w"}) == "terminal: pytest -q"
    assert seg.summarize_args("file_read", {"path": "/w/a.txt"}) == "file_read: /w/a.txt"
    assert seg.summarize_args("noargs", {}) == "noargs"
    assert seg.summarize_args("many", {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5}) == "many(a, b, c, d)"


def test_stats_reports_counts_by_kind(seg, db):
    seg.append(run_id="run-s", conversation_id="c1", kind="think", title="1", db_path=db)
    seg.append(run_id="run-s", conversation_id="c1", kind="tool_call", title="2", db_path=db)
    st = seg.stats(db_path=db)
    assert st["segments"] == 2 and st["runs"] == 1
    assert st["by_kind"] == {"think": 1, "tool_call": 1}
    assert st["enabled"] is True


def test_secrets_are_redacted_before_storage(seg, db):
    row = seg.append(run_id="run-sec", conversation_id="c1", kind="tool_call", tool="terminal",
                     title="terminal: curl -H 'Authorization: Bearer sk-abcdef1234567890abcdefghij'",
                     body="env: OPENAI_API_KEY=sk-abcdef1234567890abcdefghij", db_path=db)
    stored = seg.list_segments("run-sec", db_path=db)[0]
    assert "sk-abcdef1234567890abcdefghij" not in row["title"] + row["body"]
    assert "sk-abcdef1234567890abcdefghij" not in stored["title"] + stored["body"]
