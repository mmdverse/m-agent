"""PHASE 3 — Context Engine 2.0: independent blocks, real budget, no silent loss."""
from __future__ import annotations

import random


def _seed(log, n: int, conversation_id: str = "c1"):
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        log.message(conversation_id=conversation_id, role=role,
                    content=f"پیام شماره {i}: " + "متن نمونه " * random.Random(i).randint(5, 40),
                    run_id="r1")


def test_blocks_and_budget(db, log):
    from app.nextgen.context import ContextEngine
    from app.ingest.budget import estimate_tokens
    _seed(log, 40)
    eng = ContextEngine(db)
    built = eng.build(conversation_id="c1", request="خلاصه کن", system_text="S" * 400,
                      input_tokens=8192, output_tokens=1024, tool_tokens=500, max_context=8192)
    trace = built["trace"]
    assert trace["total_tokens"] <= trace["budget"]["budget"]
    names = {b["block"] for b in trace["blocks"]}
    # 8 contextual blocks + the system prompt = the 9 independent parts
    assert {"pinned_facts", "summary", "memory", "historical_events", "artifact_index",
            "recent_turns", "task_state", "request"}.issubset(names)
    assert trace["system_tokens"] > 0 and trace["request_tokens"] > 0
    assert trace["total_tokens"] > 0
    msgs = built["messages"]
    assert msgs[0]["role"] == "system"
    assert "خلاصه کن" in msgs[-1]["content"]
    for b in trace["blocks"]:
        assert "tokens" in b and "limit" in b and "included" in b
    assert estimate_tokens(str(msgs[-1])) <= trace["budget"]["budget"]


def test_two_thousand_messages_stay_within_budget(db, log):
    """Definition of Done: a 2000-message conversation fits ~6.5k input tokens."""
    from app.nextgen.context import ContextEngine
    for i in range(2000):
        log.message(conversation_id="big", role="user" if i % 2 == 0 else "assistant",
                    content=f"turn {i} " + "داده " * 30)
    eng = ContextEngine(db)
    built = eng.build(conversation_id="big", request="آخرین وضعیت پروژه چیست؟",
                      system_text="system prompt " * 120, input_tokens=8192,
                      output_tokens=1024, max_context=8192)
    t = built["trace"]
    assert t["total_tokens"] <= t["budget"]["budget"]
    assert t["total_tokens"] <= 6500 + 1200, t["total_tokens"]
    # newest turns must survive compaction
    assert "turn 1999" in str(built["messages"])


def test_budget_scales_to_model_capacity(db, log):
    from app.nextgen.context import ContextEngine
    _seed(log, 20)
    eng = ContextEngine(db)
    small = eng.build(conversation_id="c1", request="x", system_text="s",
                      input_tokens=2048, output_tokens=512, max_context=4096)
    large = eng.build(conversation_id="c1", request="x", system_text="s",
                      input_tokens=200000, output_tokens=4096, max_context=200000)
    assert large["trace"]["budget"]["budget"] > small["trace"]["budget"]["budget"]
    assert large["trace"]["budget"]["budget"] <= 40000  # never blindly trust a huge advertised window


def test_trace_reports_drops_with_reasons(db, log):
    from app.nextgen.context import ContextEngine
    _seed(log, 60)
    eng = ContextEngine(db)
    built = eng.build(conversation_id="c1", request="x", system_text="s" * 200,
                      input_tokens=4096, output_tokens=1024, max_context=4096)
    tr = built["trace"]
    assert tr["dropped"], "a tight budget must report what was dropped"
    for item in tr["dropped"][:3]:
        assert item.get("reason") or tr["system_note"]


def test_memory_block_included_when_relevant(db, log):
    from app.nextgen.context import ContextEngine
    from app.nextgen.memory import MemoryEngine
    m = MemoryEngine(db)
    m.add(kind="technical_decision", content="دیتابیس پروژه SQLite با FTS5 انتخاب شد",
          scope="global", importance=0.9)
    _seed(log, 4)
    built = ContextEngine(db).build(conversation_id="c1", request="دیتابیس چی بود؟",
                                    system_text="s", input_tokens=8192, output_tokens=1024,
                                    max_context=8192)
    assert "SQLite" in built["text"]


def test_attachment_paths_render_into_recent_turns(db, log):
    # Follow-up resolution: the file attached two turns ago must be named in
    # the rendered recent-turns block, or the planner burns steps rediscovering it.
    from app.nextgen import store
    from app.nextgen.context import ContextEngine
    con = store.connect(db)
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY,"
            " conversation_id TEXT, role TEXT, content TEXT, run_id TEXT,"
            " metadata TEXT, created_at TEXT)")
        con.execute(
            "INSERT INTO messages (id, conversation_id, role, content, run_id,"
            " metadata, created_at) VALUES (?, 'c1', 'user', ?, 'r1', ?, ?)",
            ("m-att", "این اکسل و بررسی کن",
             '{"files": [{"path": "attachments/uuid-1/Invoice 124.xlsx"}]}',
             "2026-01-01T00:00:00Z"))
        con.commit()
    finally:
        con.close()
    log.message(conversation_id="c1", role="user", content="این اکسل و بررسی کن",
                run_id="r1", message_id="m-att")
    log.message(conversation_id="c1", role="assistant", content="فرم قیمت آسانسور است",
                run_id="r1")
    eng = ContextEngine(db)
    built = eng.build(conversation_id="c1", request="چندتا فرمول داره؟",
                      system_text="S", input_tokens=8192, output_tokens=1024,
                      tool_tokens=500, max_context=8192)
    joined = "\n".join(m.get("content", "") for m in built["messages"]
                        if isinstance(m.get("content"), str))
    assert "Invoice 124.xlsx" in joined
