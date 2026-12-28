#!/usr/bin/env python3
"""Measured benchmarks for hot paths (no estimates). Run on the target device.

    .venv/bin/python backend/scripts/bench_nextgen.py [--messages 2000]
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
TMP = Path(tempfile.mkdtemp(prefix="ng-bench-"))
os.environ["M_AGENT_DATA_DIR"] = str(TMP / "data")
os.environ["M_AGENT_WORKSPACE_DIR"] = str(TMP / "ws")
os.environ["M_AGENT_SKILLS_DIR"] = str(TMP / "skills")

from app.ingest.budget import compact_history, estimate_tokens  # noqa: E402
from app.nextgen import memory, store  # noqa: E402
from app.nextgen.context import ContextEngine  # noqa: E402
from app.nextgen.eventlog import EventLog  # noqa: E402


def timeit(fn, repeat=3):
    lat = []
    out = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        out = fn()
        lat.append((time.perf_counter() - t0) * 1000)
    return {"median_ms": round(statistics.median(lat), 2), "runs": [round(x, 2) for x in lat]}, out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--messages", type=int, default=2000)
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    db = str(TMP / "bench.sqlite")
    store.init(db)
    log = EventLog(db)
    conv = "bench"
    bodies = ["متن نمونه پیام " * 12 + "data " * 12 for _ in range(8)]

    t0 = time.perf_counter()
    for i in range(a.messages):
        log.message(conversation_id=conv, role="user" if i % 2 == 0 else "assistant",
                    content=f"turn {i} " + bodies[i % len(bodies)], run_id="r")
    append_ms = round((time.perf_counter() - t0) * 1000, 1)

    history = [{"role": "user" if i % 2 == 0 else "assistant",
                "content": f"turn {i} " + bodies[i % len(bodies)]} for i in range(a.messages)]
    legacy, kept = timeit(lambda: compact_history(history, 6500, keep_last=16), repeat=1)
    old_tokens = estimate_tokens("\n".join(m["content"] for m in kept))

    eng = ContextEngine(db)
    engine, built = timeit(lambda: eng.build(conversation_id=conv, request="وضعیت پروژه چیست؟",
                                             system_text="system " * 200, input_tokens=8192,
                                             output_tokens=1024, max_context=8192), repeat=5)

    mem = memory.MemoryEngine(db)
    for i in range(450):
        mem.add(kind="project_knowledge", content=f"fact {i} module{i} sqlite", scope="project",
                project_id="p", importance=0.5)
    mret, hits = timeit(lambda: mem.retrieve("module 300 sqlite", project_id="p", limit=6), repeat=5)

    tools_all = 0
    try:
        from app.runtime.tool_selection import _schema_tokens
        from app.tools.registry import registry
        rows = registry.list()
        tools_all = sum(_schema_tokens(registry.get(r["id"])) for r in rows)
        selected = __import__("app.runtime.tool_selection", fromlist=["select_tool_ids"]).select_tool_ids(
            ["*"], "یک فایل پایتون بساز و تست کن", compiled={"artifact_type": "code"})
        sel_tokens = sum(_schema_tokens(registry.get(t)) for t in selected if registry.get(t))
    except Exception:
        selected, sel_tokens, rows = [], 0, []

    report = {
        "messages": a.messages,
        "event_log_append_ms_total": append_ms,
        "event_log_append_ms_per_event": round(append_ms / max(1, a.messages), 3),
        "legacy_compact_history_ms": legacy["median_ms"],
        "legacy_tokens_after_compaction": old_tokens,
        "legacy_messages_kept": len(kept),
        "context_engine_ms": engine["median_ms"],
        "context_engine_tokens": built["trace"]["total_tokens"],
        "context_engine_budget": built["trace"]["budget"]["budget"],
        "context_engine_blocks": len(built["trace"]["blocks"]),
        "memory_retrieve_ms": mret["median_ms"],
        "memory_corpus": mem.stats()["total"],
        "tool_schemas_all_tokens": tools_all,
        "tool_schemas_selected_tokens": sel_tokens,
        "tools_selected": len(selected),
        "tools_total": len(rows),
    }
    print(json.dumps(report, indent=1, ensure_ascii=False))
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
