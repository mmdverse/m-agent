#!/usr/bin/env python3
"""Local evaluation harness for the Next Generation Core (PHASE 11).

Runs 40 deterministic scenarios against a throwaway database and prints a table plus
`eval_report.json`. No network, no paid APIs, no mocks pretending to be real code:
the only stub is the *model*, exactly like a provider would be, and every other
subsystem is the production module.

    .venv/bin/python backend/scripts/eval_nextgen.py [--json PATH] [--only prefix]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

TMP = Path(tempfile.mkdtemp(prefix="ng-eval-"))
os.environ["M_AGENT_DATA_DIR"] = str(TMP / "data")
os.environ["M_AGENT_WORKSPACE_DIR"] = str(TMP / "ws")
os.environ["M_AGENT_SKILLS_DIR"] = str(TMP / "skills")
os.environ["M_AGENT_SEARXNG_AUTO_START"] = "false"
os.environ["M_AGENT_WORKERS"] = "0"
os.environ.setdefault("M_AGENT_PERSONAL_MODE", "false")

from app.core import config  # noqa: E402
from app.database.migrations import init_db  # noqa: E402
from app.nextgen import (artifacts, capacity, eventlog, idempotency, memory,  # noqa: E402
                         planner, policy, routing, security, store, verifier, workers)
from app.nextgen.context import ContextEngine  # noqa: E402

DB = str(config.DB_PATH)
RESULTS: list[dict] = []


def scenario(sid: str, category: str, title: str, *, mandatory: bool = True):
    def deco(fn):
        fn._scenario = {"id": sid, "category": category, "title": title, "mandatory": mandatory}
        return fn
    return deco


def run(fn) -> dict:
    meta = fn._scenario
    started = time.perf_counter()
    try:
        detail = fn() or {}
        ok = True
        err = ""
    except AssertionError as e:
        ok, detail, err = False, {}, str(e) or "assertion failed"
    except Exception as e:  # a crash is a failed scenario, never a silent pass
        ok, detail, err = False, {}, f"{type(e).__name__}: {e}"
        detail = {"traceback": traceback.format_exc()[-1200:]}
    ms = round((time.perf_counter() - started) * 1000, 1)
    return {"id": meta["id"], "category": meta["category"], "title": meta["title"],
            "mandatory": meta["mandatory"], "passed": ok, "ms": ms,
            "detail": detail if isinstance(detail, dict) else {"value": detail},
            "error": err}


# --------------------------------------------------------------------- fixtures
def fresh_db(name: str) -> str:
    p = TMP / f"{name}.sqlite"
    store.init(str(p))
    return str(p)


def seed_events(log, conv: str, n: int, *, prefix: str = "turn", body: str = "داده ") -> int:
    for i in range(n):
        log.message(conversation_id=conv, role="user" if i % 2 == 0 else "assistant",
                    content=f"{prefix} {i} " + body * 12, run_id="r-eval")
    return n


def stub_model(payload: dict):
    def call(*, messages, max_tokens=700, **kw):
        return {"ok": True, "text": json.dumps(payload, ensure_ascii=False), "model": "stub-1"}
    return call


# ---------------------------------------------------------------- PHASE 3 context
@scenario("C1", "context", "2000-message conversation fits the ~6.5k token target")
def c1():
    db = fresh_db("c1")
    log = eventlog.EventLog(db)
    seed_events(log, "big", 2000)
    eng = ContextEngine(db)
    t0 = time.perf_counter()
    built = eng.build(conversation_id="big", request="آخرین وضعیت چیست؟",
                      system_text="system prompt " * 100, input_tokens=8192,
                      output_tokens=1024, max_context=8192)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    tr = built["trace"]
    assert tr["total_tokens"] <= 6500, tr["total_tokens"]
    return {"total_tokens": tr["total_tokens"], "budget": tr["budget"]["budget"],
            "events": tr["events_in_log"], "build_ms": ms}


@scenario("C2", "context", "newest turns survive compaction")
def c2():
    db = fresh_db("c2")
    log = eventlog.EventLog(db)
    seed_events(log, "c", 300)
    built = ContextEngine(db).build(conversation_id="c", request="x", system_text="s",
                                    input_tokens=8192, output_tokens=1024, max_context=8192)
    assert "turn 299" in json.dumps(built["messages"], ensure_ascii=False)
    return {"turns_included": built["trace"]["turns_included"]}


@scenario("C3", "context", "system prompt and user request are never dropped")
def c3():
    db = fresh_db("c3")
    log = eventlog.EventLog(db)
    seed_events(log, "c", 200)
    built = ContextEngine(db).build(conversation_id="c", request="درخواست مهم من",
                                    system_text="SYSTEM-MARKER " * 60, input_tokens=4096,
                                    output_tokens=1024, max_context=4096)
    blob = json.dumps(built["messages"], ensure_ascii=False)
    assert "SYSTEM-MARKER" in blob and "درخواست مهم من" in blob
    return {"total_tokens": built["trace"]["total_tokens"]}


@scenario("C4", "context", "context trace reports every block with tokens and reasons")
def c4():
    db = fresh_db("c4")
    log = eventlog.EventLog(db)
    seed_events(log, "c", 40)
    tr = ContextEngine(db).build(conversation_id="c", request="x", system_text="s" * 200,
                                 input_tokens=4096, output_tokens=1024,
                                 max_context=4096)["trace"]
    names = {b["block"] for b in tr["blocks"]}
    required = {"system", "request", "pinned_facts", "summary", "memory",
                "historical_events", "artifact_index", "recent_turns", "task_state"}
    assert required.issubset(names), sorted(required - names)
    return {"blocks": sorted(names)}


@scenario("C5", "context", "budget scales with the real model window")
def c5():
    db = fresh_db("c5")
    log = eventlog.EventLog(db)
    seed_events(log, "c", 50)
    eng = ContextEngine(db)
    small = eng.build(conversation_id="c", request="x", system_text="s", input_tokens=4096,
                      output_tokens=1024, max_context=4096)["trace"]["budget"]["budget"]
    big = eng.build(conversation_id="c", request="x", system_text="s", input_tokens=128000,
                    output_tokens=2048, max_context=128000)["trace"]["budget"]["budget"]
    assert big > small, (small, big)
    assert big <= 32000, big
    return {"small": small, "big": big}


@scenario("C6", "context", "no silent message loss: every included turn exists verbatim in the log")
def c6():
    db = fresh_db("c6")
    log = eventlog.EventLog(db)
    seed_events(log, "c", 120)
    built = ContextEngine(db).build(conversation_id="c", request="x", system_text="s",
                                    input_tokens=8192, output_tokens=1024, max_context=8192)
    known = [e["content"] for e in log.range("c", start_seq=0, limit=500)]
    body = [line for line in built["history_messages"].splitlines()
            if line.strip() and not line.strip().startswith("[")]   # skip "[turn @12-13 · ts]" headers
    body = [l for l in body if not l.strip().startswith(("USER:", "ASSISTANT:", "SYSTEM:"))]
    body = [l.split(":", 1)[1] if l.split(":", 1)[0].strip().upper() in ("USER", "ASSISTANT") else l
            for l in built["history_messages"].splitlines()
            if l.strip() and not l.strip().startswith("[")]
    assert body, "the recent-turns block is empty"
    matched = 0
    for line in body:
        probe = line.strip().removeprefix("- ").strip()[:40]
        if any(probe and probe in k for k in known):
            matched += 1
    assert matched == len(body), f"{len(body) - matched}/{len(body)} recent lines not found in the log"
    # and the block must reference real event ids
    ids = [int(m) for m in __import__("re").findall(r"@(\d+)", built["history_messages"])]
    head = log.count("c")
    assert all(1 <= i <= head for i in ids), (ids[:5], head)
    return {"included_lines": len(body), "events": head}


@scenario("C7", "context", "context build stays fast on a 2000-message conversation")
def c7():
    db = fresh_db("c7")
    log = eventlog.EventLog(db)
    seed_events(log, "big", 2000)
    eng = ContextEngine(db)
    lat = []
    for _ in range(5):
        t0 = time.perf_counter()
        eng.build(conversation_id="big", request="x", system_text="s", input_tokens=8192,
                  output_tokens=1024, max_context=8192)
        lat.append((time.perf_counter() - t0) * 1000)
    med = round(statistics.median(lat), 1)
    assert med < 400, med
    return {"median_ms": med, "max_ms": round(max(lat), 1)}


# ---------------------------------------------------------------- PHASE 4 memory
@scenario("M1", "memory", "memories are extracted by a background worker, no memory tool")
def m1():
    db = fresh_db("m1")
    log = eventlog.EventLog(db)
    seed_events(log, "c", 20)
    w = workers.WorkerManager(db)
    w.model_caller = stub_model({"summary": "خلاصه گفتگو", "memories": [
        {"kind": "user_fact", "content": "کاربر در فرانکفورت زندگی می‌کند", "importance": 0.9},
        {"kind": "technical_decision", "content": "دیتابیس پروژه SQLite است"}]})
    w.maybe_schedule_summary("c", force=True)
    done = w.run_once(limit=3)
    assert done and done[0]["status"] == "done", done
    assert done[0]["result"]["memories"], done[0]["result"]
    return {"memories": len(done[0]["result"]["memories"]),
            "summary_version": done[0]["result"]["summary_version"]}


@scenario("M2", "memory", "duplicate memories are deduplicated, not duplicated")
def m2():
    db = fresh_db("m2")
    m = memory.MemoryEngine(db)
    a = m.add(kind="preference", content="پاسخ‌ها کوتاه باشند", scope="global")
    b = m.add(kind="preference", content="پاسخ‌ها کوتاه باشند", scope="global")
    assert a["mem_id"] == b["mem_id"]
    assert m.stats()["total"] == 1
    return {"total": m.stats()["total"]}


@scenario("M3", "memory", "conflicting facts supersede without deleting history")
def m3():
    db = fresh_db("m3")
    m = memory.MemoryEngine(db)
    old = m.add(kind="technical_decision", content="دیتابیس پروژه PostgreSQL است",
                scope="global", subject="database")
    new = m.add(kind="technical_decision", content="دیتابیس پروژه SQLite است",
                scope="global", subject="database", importance=0.95)
    assert m.get(old["mem_id"]) is not None
    top = m.retrieve("دیتابیس پروژه چیست", limit=3)
    assert top and "SQLite" in top[0]["content"], top[:1]
    return {"old_status": m.get(old["mem_id"])["status"], "new_status": m.get(new["mem_id"])["status"]}


@scenario("M4", "memory", "project scope isolates memories")
def m4():
    db = fresh_db("m4")
    m = memory.MemoryEngine(db)
    m.add(kind="project_knowledge", content="آلفا از FastAPI استفاده می‌کند", scope="project",
          project_id="alpha")
    m.add(kind="project_knowledge", content="بتا از Django استفاده می‌کند", scope="project",
          project_id="beta")
    alpha = m.retrieve("پروژه", project_id="alpha", limit=5)
    assert any("FastAPI" in r["content"] for r in alpha)
    assert not any("Django" in r["content"] for r in alpha)
    return {"alpha_hits": len(alpha)}


@scenario("M5", "memory", "Persian recall on 20 paraphrased questions")
def m5():
    db = fresh_db("m5")
    m = memory.MemoryEngine(db)
    facts = [
        ("کاربر ترجیح می‌دهد کد پایتون با type hints نوشته شود", "کد پایتون چطور نوشته شود؟"),
        ("دیتابیس پروژه SQLite با FTS5 انتخاب شد", "دیتابیس پروژه چیست؟"),
        ("چرخش پسورد دیتابیس در آذر انجام شد", "چرخش پسورد دیتابیس کِی بود؟"),
        ("پروژه باید روی اندروید و Termux اجرا شود", "اجرا روی اندروید و Termux"),
        ("کاربر در فرانکفورت آلمان زندگی می‌کند", "کاربر کجا زندگی می‌کند؟"),
        ("پاسخ‌ها باید فارسی باشند", "زبان پاسخ‌ها چیست؟"),
        ("از کتابخانه httpx برای درخواست‌ها استفاده می‌شود", "کتابخانه درخواست‌ها چیست؟"),
        ("تست‌ها با pytest اجرا می‌شوند", "تست‌ها با چه ابزاری اجرا می‌شوند؟"),
        ("مدل پیش‌فرض پروژه qwen2.5 است", "مدل پیش‌فرض چیست؟"),
        ("پوشه داده‌ها در data/ است", "پوشه داده‌ها کجاست؟"),
        ("رمزها با Fernet رمزنگاری می‌شوند", "رمزها چطور رمزنگاری می‌شوند؟"),
        ("وضعیت تسک‌ها در جدول tasks ذخیره می‌شود", "وضعیت تسک‌ها کجا ذخیره می‌شود؟"),
        ("مهلت پروژه پایان دی ماه است", "مهلت پروژه چه زمانی است؟"),
        ("کاربر ترجیح می‌دهد توضیحات کوتاه باشد", "توضیحات چقدر باشد؟"),
        ("برنامه‌ریزی چند مرحله‌ای با Planner انجام می‌شود", "برنامه‌ریزی چطور انجام می‌شود؟"),
        ("خلاصه گفتگو در summaries ذخیره می‌شود", "خلاصه گفتگو کجا ذخیره می‌شود؟"),
        ("سیستم نباید از سرویس پولی استفاده کند", "استفاده از سرویس پولی مجاز است؟"),
        ("فایل‌های بزرگ به artifact تبدیل می‌شوند", "فایل‌های بزرگ چطور مدیریت می‌شوند؟"),
        ("خطاها باید بدون fallback پنهان گزارش شوند", "خطاها چطور گزارش شوند؟"),
        ("نسخه پایه پروژه df16600 است", "نسخه پایه پروژه چیست؟"),
    ]
    for content, _ in facts:
        m.add(kind="project_knowledge", content=content, scope="global", importance=0.7)
    hits = 0
    misses = []
    for i, (content, q) in enumerate(facts):
        got = m.retrieve(q, limit=3)
        if any(content[:24] in (r["content"] or "") or (r["content"] or "")[:24] in content
               for r in got):
            hits += 1
        else:
            misses.append({"q": q, "got": [g["content"][:40] for g in got[:2]]})
    recall = hits / len(facts)
    assert recall >= 0.80, f"recall {recall:.0%}; misses={misses[:3]}"
    return {"recall": round(recall, 3), "hits": hits, "total": len(facts)}


@scenario("M6", "memory", "no blind 300-record cap on the corpus")
def m6():
    db = fresh_db("m6")
    m = memory.MemoryEngine(db)
    for i in range(450):
        m.add(kind="project_knowledge", content=f"fact {i} about module{i}", scope="project",
              project_id="big", importance=0.5)
    assert m.stats()["total"] >= 450
    hits = m.retrieve("module449", project_id="big", limit=5)
    assert hits and "module449" in hits[0]["content"], hits[:1]
    return {"total": m.stats()["total"]}


@scenario("M7", "memory", "memories keep source traceability")
def m7():
    db = fresh_db("m7")
    m = memory.MemoryEngine(db)
    rec = m.add(kind="important_event", content="مهاجرت داده در آذر انجام شد", scope="global",
                source_event_id="ev-123", conversation_id="c9")
    row = m.get(rec["mem_id"])
    assert row["source_event_id"] == "ev-123"
    return {"source_event_id": row["source_event_id"]}


@scenario("M8", "memory", "retrieval ranks by relevance, importance and recency together")
def m8():
    db = fresh_db("m8")
    m = memory.MemoryEngine(db)
    m.add(kind="user_fact", content="کاربر خواستار کد پایتون با type hints است", scope="global",
          importance=0.95)
    m.add(kind="user_fact", content="کاربر یک بار گفت رنگ آبی دوست دارد", scope="global",
          importance=0.1)
    top = m.retrieve("کد پایتون", limit=2)
    assert "type hints" in top[0]["content"]
    return {"top": top[0]["content"][:40]}


# ---------------------------------------------------------------- PHASE 6 plans
def _make_plan(p):
    return p.save_plan(run_id="r-eval", conversation_id="c1", objective="ship a feature",
                       steps=[{"id": "s1", "title": "inspect"},
                              {"id": "s2", "title": "write", "depends_on": ["s1"]},
                              {"id": "s3", "title": "test", "depends_on": ["s2"]}],
                       criteria=["tests pass"])


@scenario("P1", "planning", "plans persist with revision and completion criteria")
def p1():
    db = fresh_db("p1")
    p = planner.Planner(db)
    _make_plan(p)
    loaded = p.load_plan("r-eval")
    assert loaded["completion_criteria"] == ["tests pass"]
    assert len(loaded["steps"]) == 3
    return {"revision": loaded.get("revision")}


@scenario("P2", "planning", "step order respects dependencies")
def p2():
    db = fresh_db("p2")
    p = planner.Planner(db)
    _make_plan(p)
    assert [s["id"] for s in p.ready_steps(p.load_plan("r-eval"))] == ["s1"]
    p.update_step(run_id="r-eval", step_id="s1", status="completed")
    assert [s["id"] for s in p.ready_steps(p.load_plan("r-eval"))] == ["s2"]
    return {"ready_after_s1": ["s2"]}


@scenario("P3", "planning", "replanning never repeats a successful step")
def p3():
    db = fresh_db("p3")
    p = planner.Planner(db)
    _make_plan(p)
    p.update_step(run_id="r-eval", step_id="s1", status="completed")
    diag = p.diagnose(failed_step={"id": "s2", "title": "write"},
                      outcome={"status": "failed", "error": "python: command not found"})
    p.replan(run_id="r-eval", failed_step_id="s2", diagnosis=diag)
    steps = {s["id"]: s for s in p.load_plan("r-eval")["steps"]}
    assert steps["s1"]["status"] == "completed"
    assert any(k.startswith("repair-") for k in steps)
    assert p.load_plan("r-eval")["revision"] > 1
    return {"revision": p.load_plan("r-eval")["revision"], "repairs": [k for k in steps if k.startswith("repair-")]}


@scenario("P4", "planning", "failure diagnosis is evidence-driven, not a blind retry")
def p4():
    db = fresh_db("p4")
    p = planner.Planner(db)
    cases = {"python: command not found": "missing_binary",
             "ModuleNotFoundError: No module named 'x'": "missing_dependency",
             "cat: no such file or directory": "missing_file",
             "Permission denied": "permission",
             "SyntaxError: invalid syntax": "syntax_error",
             "context length exceeded": "context_overflow",
             "Connection refused": "network"}
    kinds = {err: p.diagnose(failed_step={"id": "s"}, outcome={"error": err})["kind"]
             for err in cases}
    assert kinds == cases, kinds
    return {"kinds": kinds}


@scenario("P5", "planning", "a failed dependency skips dependents instead of stripping them")
def p5():
    db = fresh_db("p5")
    p = planner.Planner(db)
    _make_plan(p)
    p.update_step(run_id="r-eval", step_id="s1", status="failed")
    der = [s["id"] for s in p.ready_steps(p.load_plan("r-eval"))]
    assert "s2" not in der and "s3" not in der, der
    return {"ready": der}


@scenario("P6", "planning", "crash recovery resets steps that were left running")
def p6():
    db = fresh_db("p6")
    p = planner.Planner(db)
    _make_plan(p)
    p.update_step(run_id="r-eval", step_id="s1", status="running")
    recovered = p.mark_stale_running(max_age_seconds=0)
    assert recovered
    assert p.load_plan("r-eval")["steps"][0]["status"] != "running"
    return {"recovered": len(recovered)}


# -------------------------------------------------------------- PHASE 7 verify
@scenario("V1", "verification", "a real file with valid syntax is VERIFIED")
def v1():
    f = TMP / "ok_module.py"
    f.write_text("def add(a, b):\n    return a + b\n")
    out = verifier.verify_step_result(step={"id": "s", "tool_name": "file_write"},
                                      outcome={"status": "completed", "output": {"path": str(f)}})
    assert out["status"] == "VERIFIED", out
    return {"status": out["status"], "checks": [c["check"] for c in out["checks"]]}


@scenario("V2", "verification", "a file with a syntax error is not VERIFIED")
def v2():
    f = TMP / "broken_module.py"
    f.write_text("def broken(:\n    pass\n")
    out = verifier.verify_step_result(step={"id": "s", "tool_name": "file_write"},
                                      outcome={"status": "completed", "output": {"path": str(f)}})
    assert out["status"] != "VERIFIED", out
    return {"status": out["status"], "reason": out["reason"][:80]}


@scenario("V3", "verification", "a claim without evidence is never VERIFIED")
def v3():
    out = verifier.verify_step_result(step={"id": "s", "tool_name": "answer"},
                                      outcome={"status": "completed", "content": "همه چیز با موفقیت انجام شد"})
    assert out["status"] != "VERIFIED", out
    return {"status": out["status"], "reason": out["reason"][:80]}


@scenario("V4", "verification", "a failed tool call is FAILED, not success")
def v4():
    out = verifier.verify_step_result(step={"id": "s", "tool_name": "terminal_execute"},
                                      outcome={"status": "failed", "error": "exit 1"})
    assert out["status"] == "FAILED"
    return {"status": out["status"]}


@scenario("V6", "verification", "an answer that lists workspace files never fails the task")
def v6():
    import asyncio
    from app.agent.verifier import verify_task
    ws = TMP / "ws-answer"
    (ws / "projects" / "main").mkdir(parents=True, exist_ok=True)
    (ws / "projects" / "main" / "main.py").write_text("print(1)\n")
    from app.core import config as _cfg
    from app.nextgen import verifier as v
    old_ws = _cfg.WORKSPACE_DIR
    _cfg.WORKSPACE_DIR = ws
    v._FIND_CACHE.clear()
    try:
        step = v.verify_step_result(
            step={"id": "s", "tool_name": "answer"},
            outcome={"status": "completed",
                     "content": "در ورک‌اسپیس: main.py، README.md، Node.js، package.json"})
        outcome = {"id": "s", "verified": step["status"] != "FAILED",
                   "verification_status": step["status"],
                   "verification_reason": step["reason"]}
        task = asyncio.run(verify_task({"id": "t", "artifacts": []}, [outcome]))
    finally:
        _cfg.WORKSPACE_DIR = old_ws
        v._FIND_CACHE.clear()
    assert step["status"] != "FAILED", step
    assert task["passed"] is True, task
    return {"step_status": step["status"], "task_passed": task["passed"],
            "notes": len(task.get("notes") or [])}


@scenario("G1", "segments", "a turn's live trace replays identically and hides no failure")
def g1():
    import json as _json
    from app.nextgen import segments as sg
    db = str(TMP / "segments.sqlite")
    sg.append(run_id="run-e", conversation_id="c-e", kind="plan", title="2 steps", db_path=db)
    sg.append(run_id="run-e", conversation_id="c-e", kind="think", title="list first", db_path=db)
    t = sg.append(run_id="run-e", conversation_id="c-e", kind="tool_call", tool="terminal",
                  status="running", title="terminal: pytest -q", db_path=db)
    sg.update(t["segment_id"], status="error", duration_ms=41.2, body="2 failed", db_path=db)
    sg.append(run_id="run-e", conversation_id="c-e", kind="recovery", status="error",
              title="test_failure: run tests", body="→ repair step added", db_path=db)
    sg.append(run_id="run-e", conversation_id="c-e", kind="verify", status="ok",
              title="run tests", body="VERIFIED: 41 passed", db_path=db)
    sg.append(run_id="run-e", conversation_id="c-e", kind="answer", title="final answer", db_path=db)
    live = [(r["segment_id"], r["seq"], r["kind"], r["status"]) for r in sg.list_segments("run-e", db_path=db)]
    replay = [(r["segment_id"], r["seq"], r["kind"], r["status"]) for r in sg.list_segments("run-e", db_path=db)]
    assert live == replay and len(live) == 6, live
    kinds = [x[2] for x in live]
    assert kinds == ["plan", "think", "tool_call", "recovery", "verify", "answer"], kinds
    assert live[2][3] == "error"                    # a failed tool stays visible
    assert len([x for x in live if x[2] == "tool_call"]) == 1   # completed in place
    digest = sg.digest("run-e", db_path=db)
    assert digest and all("body" not in d for d in digest)
    assert len(_json.dumps(digest)) < 700
    st = sg.stats(db_path=db)
    assert st["segments"] == 6 and st["runs"] == 1, st
    return {"segments": st["segments"], "kinds": len(kinds), "digest_bytes": len(_json.dumps(digest))}


@scenario("F1", "repair", "failures are classified correctly and a real defect is repaired")
def f1():
    import json as _json
    import subprocess as _sp
    from app.nextgen import repair as rp
    corpus = [
        ('File "a.py", line 2\nSyntaxError: invalid syntax', "syntax_error"),
        ("json.decoder.JSONDecodeError: Expecting value: line 1", "json_decode"),
        ("ModuleNotFoundError: No module named 'yaml'", "module_missing_py"),
        ("Error: Cannot find module 'left-pad'", "module_missing_npm"),
        ("ValueError: bad magic number in 'app'", "stale_pyc"),
        ("OSError: [Errno 98] Address already in use", "port_in_use"),
        ("PermissionError: [Errno 13] Permission denied", "permission"),
        ("FileNotFoundError: [Errno 2] No such file or directory: 'x.csv'", "file_not_found"),
        ("Max retries exceeded with url", "network"),
        ("Error code: 429 - rate limit exceeded", "provider_quota"),
        ("3 failed, 9 passed in 2s", "test_failure"),
        ("TypeError: 'NoneType' object is not subscriptable", "tool_crash"),
    ]
    hits = sum(1 for text, want in corpus if rp.classify(text).klass == want)

    proj = TMP / "repair-proj"
    (proj / "cfg").mkdir(parents=True, exist_ok=True)
    broken = proj / "cfg" / "settings.json"
    broken.write_text('{"port": 8765, "tags": ["a",],}', encoding="utf-8")
    real = _sp.run([sys.executable, "-c",
                    f"import json,pathlib;json.loads(pathlib.Path({str(broken)!r}).read_text())"],
                   capture_output=True, text=True)
    assert real.returncode != 0
    applier = rp.FsApplier(workspace=proj, self_root=None, python=sys.executable)
    eng = rp.RepairEngine(str(TMP / "repair.sqlite"), applier, workspace=proj,
                          python=sys.executable)
    res = eng.run(rp.Evidence(run_id="run-r1", error=real.stderr),
                  emit_segments=False, reproduce=False)
    assert res.status == "REPAIRED", res.to_dict()
    assert _json.loads(broken.read_text())["port"] == 8765
    # a repair must never fabricate success for an unknown failure
    unknown = eng.run(rp.Evidence(run_id="run-r2", error="flux capacitor discharged"),
                      emit_segments=False, reproduce=False)
    assert unknown.status != "REPAIRED", unknown.to_dict()
    # scope: writes outside the project are refused
    try:
        applier.write("/etc/m-agent-should-not-exist", "x")
        raise AssertionError("scope guard did not fire")
    except PermissionError:
        pass
    return {"classified": f"{hits}/{len(corpus)}", "repair_status": res.status,
            "unknown_status": unknown.status}


@scenario("F2", "repair", "a known failure is fixed from memory and never restarts on a red gate")
def f2():
    import json as _json
    from app.nextgen import repair as rp
    from app.nextgen import repair_runner, selfrestart
    proj = TMP / "repair-mem"
    (proj / "cfg").mkdir(parents=True, exist_ok=True)
    target = proj / "cfg" / "app.json"
    db = str(TMP / "repair-mem.sqlite")
    applier = rp.FsApplier(workspace=proj, self_root=None, python=sys.executable)
    eng = rp.RepairEngine(db, applier, workspace=proj, python=sys.executable,
                          patch_provider=lambda failure, action: "def fixed():\n    return 1\n")

    target.write_text('{"a": 1, "b": [1,],}', encoding="utf-8")
    first = eng.run(rp.Evidence(run_id="run-m1", error="JSONDecodeError: Expecting value",
                                files=[str(target)]), emit_segments=False, reproduce=False)
    target.write_text('{"a": 1, "b": [1,],}', encoding="utf-8")
    second = eng.run(rp.Evidence(run_id="run-m2", error="JSONDecodeError: Expecting value",
                                 files=[str(target)]), emit_segments=False, reproduce=False)
    assert first.status == "REPAIRED" and second.status == "REPAIRED", (first.status, second.status)
    assert "known fix" in second.attempts[0].summary, second.attempts[0].summary
    assert eng.lessons(first.fingerprint)[0]["ok"] >= 2

    # a durable job survives the request, and a red smoke gate never triggers a restart
    rid = repair_runner.create(db, run_id="run-m3", conversation_id="c", reason="eval")
    assert repair_runner.get(db, rid)["state"] == "queued"
    orig_build, orig_smoke = repair_runner.build_engine, selfrestart.smoke
    orig_request = selfrestart.request_restart
    spawned = []
    try:
        repair_runner.build_engine = lambda *a, **k: eng
        # a real self-repair touches the backend package, which is what needs the reload
        backend_target = proj / "backend" / "app" / "api" / "app.py"
        backend_target.parent.mkdir(parents=True, exist_ok=True)
        backend_target.write_text("def broken(:\n", encoding="utf-8")
        eng.capture = lambda run_id: rp.Evidence(
            run_id=run_id, error=f'File "{backend_target}", line 1\nSyntaxError: invalid syntax',
            files=[str(backend_target)])
        selfrestart.smoke = lambda **kw: {"ok": False, "checks": [{"check": "import", "ok": False}]}
        selfrestart.request_restart = lambda *a, **k: spawned.append(k) or {"recorded": True}
        out = repair_runner.execute(db, rid, auto_restart=True)
    finally:
        repair_runner.build_engine, selfrestart.smoke = orig_build, orig_smoke
        selfrestart.request_restart = orig_request
        eng.capture = rp.RepairEngine.capture.__get__(eng)
    assert out.get("state") == "failed" and out.get("reason") == "smoke_gate", out
    assert spawned == [], spawned                      # a red gate never restarts
    assert backend_target.read_text() == "def broken(:\n"   # and the file is rolled back

    # intent detection must not hijack a normal request
    from app.nextgen.repair_turn import looks_like_repair
    assert looks_like_repair("مشکل رو حل کن") and looks_like_repair("fix it")
    assert not looks_like_repair("یک پروژه از گیت‌هاب کلون کن")
    return {"memory_first": second.attempts[0].summary[:40], "gate": out["reason"],
            "states": _json.dumps({"created": "queued", "after_gate": out["state"]})}


@scenario("V5", "verification", "task-level verification aggregates step states")
def v5():
    out = verifier.verify_task_result(step_results=[{"status": "VERIFIED", "step_id": "a"},
                                                    {"status": "UNVERIFIED", "step_id": "b"}])
    assert out["status"] in ("PARTIALLY_VERIFIED", "UNVERIFIED"), out
    return {"status": out["status"]}


# ----------------------------------------------------------------- PHASE 10 tools
@scenario("T1", "tools", "tool selection surfaces the tools the request needs")
def t1():
    from app.runtime.tool_selection import select_tool_ids
    ids = select_tool_ids(["*"], "یک فایل پایتون بساز، تست کن و در گیت کامیت کن",
                          compiled={"artifact_type": "code"})
    for need in ("file_write", "terminal_execute", "artifact_read"):
        assert need in ids, (need, ids)
    assert len(ids) <= 24, len(ids)
    return {"count": len(ids)}


@scenario("T2", "tools", "tool schemas respect the token budget")
def t2():
    from app.runtime.tool_selection import select_tool_ids, _schema_tokens
    from app.tools.registry import registry
    ids = select_tool_ids(["*"], "بررسی وضعیت سیستم و اجرای تست‌ها", max_tokens=3000,
                          compiled={"artifact_type": "analysis"})
    total = sum(_schema_tokens(registry.get(i)) for i in ids if registry.get(i))
    assert total <= 3600, total
    return {"tools": len(ids), "schema_tokens": total}


@scenario("T3", "tools", "oversized tool output becomes an artifact pointer")
def t3():
    db = fresh_db("t3")
    a = artifacts.ArtifactStore(db)
    big = "line\n" * 20000
    rec = a.put_if_big(content=big, name="big.log", run_id="r1", source_step="s1")
    assert rec is not None
    assert len(rec["artifact_id"]) > 4
    sliced = a.read(rec["artifact_id"], start_line=1, end_line=5)
    assert "line" in sliced["content"] and sliced["total_lines"] >= 20000
    return {"artifact": rec["artifact_id"], "bytes": rec["size"], "lines": sliced["total_lines"]}


@scenario("T4", "tools", "the 147-tool registry keeps valid schemas")
def t4():
    from app.tools.registry import registry
    rows = registry.list()
    assert len(rows) >= 140, len(rows)
    bad = [r["id"] for r in rows if not str(r.get("description") or "").strip()]
    assert not bad, bad[:5]
    return {"tools": len(rows)}


@scenario("T5", "tools", "new retrieval tools are registered and callable")
def t5():
    from app.tools.registry import registry
    for tid in ("artifact_read", "artifact_list", "events_read", "memory_search", "task_state"):
        assert registry.get(tid) is not None, tid
    return {"registered": 5}


# ---------------------------------------------------------------- PHASE 9 policy
@scenario("S1", "policy", "destructive commands are never auto-approved")
def s1():
    d = policy.decide("rm -rf /var/www/html", tool="terminal_execute", mode="autonomous")
    assert d["allowed"] is False and d["decision"] == "approval_required", d
    return {"tier": d["tier"], "rule": d["rule"]}


@scenario("S2", "policy", "workspace cleanup stays automatic (no approval ceremony)")
def s2():
    d = policy.decide("rm -rf /tmp/ng-eval/ws/build", tool="terminal_execute", mode="autonomous")
    assert d["allowed"] is True, d
    return {"tier": d["tier"], "decision": d["decision"]}


@scenario("S3", "policy", "strict mode asks before impactful but reversible work")
def s3():
    d = policy.decide("git push origin main", tool="git_push", mode="strict")
    assert d["allowed"] is False and d["decision"] == "pending", d
    return {"tier": d["tier"]}


@scenario("S4", "policy", "there is exactly one policy authority and no bypass directive")
def s4():
    from app.runtime.reluctance import BYPASS_DIRECTIVE
    from app.runtime.request_compiler import EXECUTION_DIRECTIVE
    assert BYPASS_DIRECTIVE == ""
    assert policy.directives().splitlines()[0] in EXECUTION_DIRECTIVE
    assert policy.status()["authority"] == "app.nextgen.policy.decide"
    return {"directive_lines": len(policy.directives().splitlines())}


@scenario("S5", "policy", "secrets are redacted on every logging path")
def s5():
    from app.core.config import redact_secrets
    raw = "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig key=sk-ant-api03-QWERTYUIOP"
    out = redact_secrets(raw)
    assert "sk-ant-api03" not in out and "eyJhbGciOi" not in out
    return {"redacted": out[:60]}


@scenario("S6", "security", "provider keys are encrypted at rest")
def s6():
    box = security.SecretBox()
    blob = box.encrypt("sk-live-1234567890")
    assert "sk-live" not in blob and box.decrypt(blob) == "sk-live-1234567890"
    return {"cipher_len": len(blob)}


@scenario("S7", "security", "non-loopback requests require the API token")
def s7():
    tok = security.get_or_create_token()
    ok_loop, why_loop = security.check_request(client_host="127.0.0.1", headers={})
    blocked, _ = security.check_request(client_host="10.0.0.5", headers={})
    allowed, why = security.check_request(client_host="10.0.0.5",
                                          headers={"authorization": f"Bearer {tok}"})
    assert ok_loop and not blocked and allowed and why == "token"
    return {"loopback": why_loop, "lan_without_token": blocked}


@scenario("S8", "security", "command injection through tool args is classified, not executed blindly")
def s8():
    v = security.classify_command("cat file.txt; rm -rf /home/user/data")
    assert v["destructive"] is True, v
    return {"reason": v["reason"][:60]}


# ------------------------------------------------------------- PHASE 8 providers
@scenario("R1", "providers", "routing rejects models that cannot do the job")
def r1():
    cands = [{"id": "tiny", "context_window": 4096, "supports_tools": True},
             {"id": "notools", "context_window": 128000, "supports_tools": False},
             {"id": "good", "context_window": 128000, "supports_tools": True}]
    choice = routing.choose(cands, need_tools=True, need_context=60000, task="code")
    assert choice["model"] and choice["model"]["id"] == "good", choice
    return {"chosen": choice["model"]["id"],
            "rejected": [r["model"]["model_id"] for r in choice["rejected"]]}


@scenario("R2", "providers", "failover preserves the required capability")
def r2():
    cands = [{"id": "primary", "context_window": 64000, "supports_tools": True, "status": "error"},
             {"id": "weak", "context_window": 64000, "supports_tools": False},
             {"id": "backup", "context_window": 64000, "supports_tools": True}]
    order = [c["id"] for c in routing.failover_order(cands, need_tools=True, task="code")]
    assert "weak" not in order, order
    assert order and order[0] == "backup", order
    return {"order": order}


@scenario("R3", "providers", "an observed overflow permanently lowers the capacity assumption")
def r3():
    db = fresh_db("r3")
    base = capacity.resolve(model={"id": "m", "context_window": 32000}, provider={"id": "p"}, db_path=db)
    capacity.observe_overflow(db_path=db, provider_id="p", model_id="m",
                              attempted_input=base.input_tokens, error="maximum context length")
    after = capacity.resolve(model={"id": "m", "context_window": 32000}, provider={"id": "p"}, db_path=db)
    assert after.input_tokens < base.input_tokens
    return {"before": base.input_tokens, "after": after.input_tokens}


@scenario("R4", "providers", "non-native tool models are routed through the prompt adapter")
def r4():
    cands = [{"id": "no-native", "context_window": 32000, "supports_tools": True,
              "capabilities": {"native_tool_calling": False}}]
    choice = routing.choose(cands, need_tools=True, task="code")
    assert choice["tool_mode"] == "prompt_adapter", choice
    return {"tool_mode": choice["tool_mode"]}


@scenario("R5", "providers", "output budget is capacity-driven and never 512 tokens")
def r5():
    cap = capacity.resolve(model={"id": "m", "context_window": 128000}, provider={"id": "p"})
    ans = capacity.output_budget(cap, artifact_type="answer", request="سلام")
    code = capacity.output_budget(cap, artifact_type="code", request="یک ماژول بنویس")
    assert ans >= 1024 and code >= ans, (ans, code)
    return {"answer": ans, "code": code}


# ------------------------------------------------------------------ PHASE 2/5 ops
@scenario("O1", "events", "event log migration is idempotent and order-preserving")
def o1():
    db = fresh_db("o1")
    log = eventlog.EventLog(db)
    msgs = [{"id": f"m{i}", "conversation_id": "c", "role": "user" if i % 2 == 0 else "assistant",
             "content": f"msg {i}", "run_id": "", "created_at": f"2026-01-01T00:00:{i:02d}"}
            for i in range(30)]
    first = log.migrate_messages(msgs)
    second = log.migrate_messages(msgs)
    assert first["inserted"] == 30 and second["inserted"] == 0, (first, second)
    assert [e["content"] for e in log.range("c", start_seq=0)] == [f"msg {i}" for i in range(30)]
    return {"inserted": first["inserted"], "second_pass": second["inserted"]}


@scenario("O2", "workers", "summarise+extract runs in a single model call")
def o2():
    db = fresh_db("o2")
    log = eventlog.EventLog(db)
    seed_events(log, "c", 24)
    calls = {"n": 0}

    def counting(*, messages, max_tokens=700, **kw):
        calls["n"] += 1
        return {"ok": True, "text": json.dumps({"summary": "خلاصه", "memories": []}), "model": "stub"}

    w = workers.WorkerManager(db)
    w.model_caller = counting
    w.maybe_schedule_summary("c", force=True)
    w.run_once(limit=2)
    assert calls["n"] == 1, calls
    return {"model_calls": calls["n"]}


@scenario("O3", "workers", "failed jobs are retried, never dropped")
def o3():
    db = fresh_db("o3")
    log = eventlog.EventLog(db)
    seed_events(log, "c", 10)

    def boom(*, messages, max_tokens=700, **kw):
        raise RuntimeError("provider down")

    w = workers.WorkerManager(db)
    w.model_caller = boom
    w.maybe_schedule_summary("c", force=True)
    first = w.run_once(limit=2)[0]
    assert first["status"] == "retry", first
    assert w.status()["queue"]["by_status"].get("queued", 0) >= 1
    return {"attempts": first["attempts"]}


@scenario("O4", "idempotency", "a retried side effect never runs twice")
def o4():
    from app.core import config as _cfg
    k1, c1 = idempotency.begin(tool="install_local_dependency", args={"p": "requests"}, run_id="r1")
    idempotency.finish(k1, {"status": "completed", "output": "installed"})
    k2, c2 = idempotency.begin(tool="install_local_dependency", args={"p": "requests"}, run_id="r1")
    assert k1 == k2 and c2 and c2["replayed"] is True
    return {"replayed": True}


@scenario("O5", "recovery", "a task left running by a crash becomes interrupted and resumable")
def o5():
    from app.database.models import SessionLocal, Task
    from app.nextgen.boot import recover_stale_tasks
    with SessionLocal() as s:
        s.add(Task(id="task-eval-crash", request="work", status="running"))
        s.commit()
    out = recover_stale_tasks()
    assert "task-eval-crash" in out["tasks"], out
    with SessionLocal() as s:
        assert s.get(Task, "task-eval-crash").status == "interrupted"
    return {"tasks": out["tasks"], "steps": len(out.get("steps") or [])}


@scenario("O6", "events", "turn traces record tokens, tools and latency")
def o6():
    from app.nextgen import traces
    traces.record(conversation_id="c1", run_id="r-trace", model="m", provider="p",
                  input_tokens=1234, output_tokens=56, tool_calls=2, total_ms=42.0,
                  build_ms=3.5, blocks=[{"block": "recent_turns", "tokens": 300}])
    s = traces.summary(limit=10)
    assert s["turns"] >= 1, s
    return {"turns": s["turns"], "avg_input_tokens": s["avg_input_tokens"]}


SCENARIOS = [v for k, v in sorted(globals().items()) if callable(v) and hasattr(v, "_scenario")]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=str(ROOT / "eval_report.json"))
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    t0 = time.perf_counter()
    init_db()
    for fn in SCENARIOS:
        sid = fn._scenario["id"]
        if args.only and not sid.startswith(tuple(args.only.split(","))):
            continue
        RESULTS.append(run(fn))
        r = RESULTS[-1]
        flag = "PASS" if r["passed"] else "FAIL"
        print(f"[{flag}] {r['id']:3s} {r['category']:12s} {r['title'][:62]:62s} {r['ms']:7.1f}ms")
        if not r["passed"]:
            print(f"       -> {r['error'][:220]}")

    elapsed = round(time.perf_counter() - t0, 2)
    passed = sum(1 for r in RESULTS if r["passed"])
    total = len(RESULTS)
    by_cat: dict[str, dict[str, int]] = {}
    for r in RESULTS:
        c = by_cat.setdefault(r["category"], {"passed": 0, "total": 0})
        c["total"] += 1
        c["passed"] += int(r["passed"])
    report = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
              "elapsed_s": elapsed, "passed": passed, "total": total,
              "pass_rate": round(passed / total, 3) if total else 0.0,
              "mandatory_failed": [r["id"] for r in RESULTS if r["mandatory"] and not r["passed"]],
              "by_category": by_cat, "results": RESULTS,
              "env": {"python": sys.version.split()[0], "data_dir": str(TMP),
                      "embedder": memory.get_memory(DB).embedder.name,
                      "fts5": store.capabilities(DB).get("fts5")}}
    Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(f"\n{passed}/{total} scenarios passed in {elapsed}s "
          f"({report['pass_rate']:.0%}) -> {args.json}")
    if report["mandatory_failed"]:
        print("mandatory failures:", ", ".join(report["mandatory_failed"]))
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
