"""Retention sweeper contract — the 'memory_retention_days' key finally opens a door.

Plain rule: verbatim history (events, turn_traces) older than the configured
number of days is pruned in BOUNDED passes; the extracted ink (summaries,
memory items, plans) is NEVER touched; days <= 0 disables the sweeper; the
last run is recorded so the dashboard shows real state.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.nextgen import retention, store


@pytest.fixture()
def ng_db(tmp_path):
    db_path = str(tmp_path / "ng.db")
    store.init(db_path)
    return db_path


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _seed(db_path: str, *, old: int, fresh: int):
    """Insert `old` ancient rows and `fresh` recent rows into events+traces."""
    con = store.connect(db_path)
    old_ts = _iso(datetime.now(timezone.utc) - timedelta(days=400))
    new_ts = store.now()
    for i in range(old):
        con.execute("INSERT INTO events(event_id, conversation_id, seq, event_type, content, created_at)"
                    " VALUES(?,?,?,?,?,?)",
                    (store.new_id("ev-"), "conv", i + 1, "user_message", f"old {i}", old_ts))
        con.execute("INSERT INTO turn_traces(trace_id, conversation_id, created_at) VALUES(?,?,?)",
                    (store.new_id("tr-"), "conv", old_ts))
    for i in range(fresh):
        con.execute("INSERT INTO events(event_id, conversation_id, seq, event_type, content, created_at)"
                    " VALUES(?,?,?,?,?,?)",
                    (store.new_id("ev-"), "conv", 10_000 + i, "user_message", f"fresh {i}", new_ts))
    # the extracted ink that must survive any sweep
    con.execute("INSERT INTO summaries(summary_id, conversation_id, upto_seq, version, text, tokens, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (store.new_id("sum-"), "conv", 500, 1, "تا اینجا چه شد: همه‌چیز مهم", 64, old_ts))
    con.execute("INSERT INTO mem_items(mem_id, kind, subject, content, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?)",
                (store.new_id("mem-"), "fact", "user", "زبان من فارسی است", old_ts, old_ts))
    con.commit()
    con.close()


def _counts(db_path: str) -> dict[str, int]:
    con = sqlite3.connect(db_path)
    try:
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("events", "turn_traces", "summaries", "mem_items")}
    finally:
        con.close()


def test_old_verbatim_history_is_pruned_ink_is_kept(ng_db):
    _seed(ng_db, old=12, fresh=3)
    r = retention.run_once(ng_db, days=365)
    assert r["ran"] is True and r["days"] == 365
    c = _counts(ng_db)
    assert c["events"] == 3, "only the fresh rows must survive"
    assert c["turn_traces"] == 0
    assert c["summaries"] == 1, "rolling summary is the extracted ink — never deleted"
    assert c["mem_items"] == 1, "memory items are never deleted by the sweeper"


def test_second_pass_is_a_no_op_and_run_is_recorded(ng_db):
    _seed(ng_db, old=4, fresh=2)
    retention.run_once(ng_db, days=365)
    again = retention.run_once(ng_db, days=365)
    assert again["events"] == 0 and again["turn_traces"] == 0
    lr = retention.last_run(ng_db)
    assert lr["at"] and lr["result"]["cutoff"], lr
    assert not retention.due(ng_db), "just ran → the daily slot must not be due"


def test_zero_or_negative_days_disables_the_sweeper(ng_db):
    _seed(ng_db, old=5, fresh=1)
    r = retention.run_once(ng_db, days=0)
    assert r["ran"] is False and "disabled" in r["reason"]
    c = _counts(ng_db)
    assert c["events"] == 6 and c["turn_traces"] == 5, "disabled → nothing is deleted"


def test_bounded_pass_never_deletes_more_than_the_limit(ng_db):
    _seed(ng_db, old=50, fresh=0)
    r = retention.run_once(ng_db, days=365, max_rows=10)
    assert r["events"] == 10, "a bounded pass deletes at most max_rows; the rest waits for tomorrow"
    assert _counts(ng_db)["events"] == 40


def test_sweeper_reads_the_real_setting(monkeypatch, ng_db):
    """The door is really connected to the key the user turns in Settings."""
    _seed(ng_db, old=2, fresh=2)
    from app.database.models import Setting, SessionLocal
    with SessionLocal() as db:
        db.add(Setting(key="memory_retention_days", value={"value": 1}))
        db.commit()
    r = retention.run_once(ng_db)
    assert r["ran"] is True and r["days"] == 1
    c = _counts(ng_db)
    assert c["events"] == 2, "rows older than 1 day must go when the user set 1"
