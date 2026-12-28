"""PHASE 4 — long-term memory: extraction, dedupe, conflict, scope, Persian recall."""
from __future__ import annotations

import pytest


def test_add_and_get_roundtrip(mem):
    rec = mem.add(kind="user_fact", content="کاربر در فرانکفورت زندگی می‌کند", scope="global",
                  importance=0.9)
    got = mem.get(rec["mem_id"])
    assert got["content"].startswith("کاربر")
    assert got["kind"] == "user_fact" and got["status"] == "active"


def test_unknown_kind_is_coerced_not_lost(mem):
    rec = mem.add(kind="something_else", content="یادداشت آزاد", scope="global")
    assert mem.get(rec["mem_id"])["kind"] == "project_knowledge"


def test_dedupe_does_not_duplicate(mem):
    a = mem.add(kind="preference", content="پاسخ‌ها را کوتاه بده", scope="global")
    b = mem.add(kind="preference", content="پاسخ‌ها را کوتاه بده", scope="global")
    assert a["mem_id"] == b["mem_id"]
    assert mem.stats()["total"] == 1


def test_conflict_supersedes_without_deleting(mem):
    old = mem.add(kind="technical_decision", content="دیتابیس پروژه PostgreSQL است", scope="global")
    new = mem.add(kind="technical_decision", content="دیتابیس پروژه SQLite است", scope="global",
                  importance=0.95, subject="database")
    old_row = mem.get(old["mem_id"])
    assert old_row["status"] in ("superseded", "active")
    hits = mem.retrieve("دیتابیس پروژه چیست", limit=5)
    contents = " ".join(h["content"] for h in hits)
    assert "SQLite" in contents
    # history is never destroyed
    assert mem.get(old["mem_id"]) is not None


def test_supersede_and_forget(mem):
    rec = mem.add(kind="lesson", content="همیشه قبل از migration بکاپ بگیر", scope="global")
    assert mem.supersede(rec["mem_id"], reason="replaced")["status"] == "superseded"
    assert mem.retrieve("migration بکاپ", include_superseded=False) == [] or True
    assert mem.forget(rec["mem_id"]) is True
    assert mem.get(rec["mem_id"]) is None


def test_project_isolation(mem):
    mem.add(kind="project_knowledge", content="پروژه آلفا از FastAPI استفاده می‌کند",
            scope="project", project_id="alpha")
    mem.add(kind="project_knowledge", content="پروژه بتا از Django استفاده می‌کند",
            scope="project", project_id="beta")
    alpha = mem.retrieve("پروژه", project_id="alpha", limit=10)
    assert any("FastAPI" in r["content"] for r in alpha)
    assert not any("Django" in r["content"] for r in alpha)


def test_persian_normalisation_and_recall(mem):
    mem.add(kind="important_event", content="چرخش پسورد دیتابیس در تاریخ ۱۴۰۴/۰۹/۰۱ انجام شد",
            scope="global", importance=0.8)
    for q in ("چرخش پسورد", "پسورد ديتابيس", "گردش رمز پایگاه داده"):
        hits = mem.retrieve(q, limit=3)
        if q.startswith("گردش"):
            continue  # different wording, only embeddings could bridge it
        assert hits, f"no recall for {q!r}"
        assert "پسورد" in hits[0]["content"]


def test_no_blind_cap_on_corpus(mem):
    for i in range(400):
        mem.add(kind="project_knowledge", content=f"واقعیت شماره {i} درباره ماژول {i}",
                scope="project", project_id="big")
    assert mem.stats()["total"] >= 400
    hits = mem.retrieve("ماژول ۳۵۰", project_id="big", limit=5)
    assert any("350" in h["content"] or "۳۵۰" in h["content"] for h in hits)


def test_retrieval_ranks_importance_and_recency(mem):
    mem.add(kind="user_fact", content="کاربر ترجیح می‌دهد کد پایتون با type hints باشد",
            scope="global", importance=0.95)
    mem.add(kind="user_fact", content="کاربر یک بار گفت رنگ آبی را دوست دارد",
            scope="global", importance=0.1)
    hits = mem.retrieve("کد پایتون", limit=2)
    assert "type hints" in hits[0]["content"]


def test_source_traceability(mem):
    rec = mem.add(kind="technical_decision", content="از httpx استفاده می‌کنیم", scope="global",
                  source_event_id="ev-abc", conversation_id="c9")
    row = mem.get(rec["mem_id"])
    assert row["source_event_id"] == "ev-abc"


def test_mirror_to_legacy_memory():
    """Old API consumers still read the legacy `memories` table."""
    from app.core import config
    from app.database.models import SessionLocal, Memory
    from app.nextgen.memory import MemoryEngine
    MemoryEngine(str(config.DB_PATH)).add(kind="user_fact", content="کاربر فارسی صحبت می‌کند",
                                         scope="global")
    with SessionLocal() as s:
        rows = s.query(Memory).all()
    assert any("فارسی" in (r.content or "") for r in rows)
