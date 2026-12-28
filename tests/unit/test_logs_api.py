"""Backend diagnostics log feed: redaction, source filters and compact tails."""
from __future__ import annotations

import json

from app.api.logs import collect_logs, delete_old_logs, scrub
from app.core import config


def test_scrub_redacts_credentials():
    text = "sk-abcdefghijklmnop Bearer abcdefghijklmnop password=hunter2hunter2"
    out = scrub(text)
    assert "sk-abcdefghijklmnop" not in out
    assert "abcdefghijklmnop" not in out
    assert "hunter2hunter2" not in out
    assert "***REDACTED***" in out


def test_collect_logs_compact_and_source_filters(tmp_path, monkeypatch):
    (tmp_path / "server.log").write_text(
        "".join(f"INFO:     request {i}\n" for i in range(12)), encoding="utf-8")
    (tmp_path / "searxng.log").write_text(
        "".join(
            f"2026-12-25 21:56:30,{i:03d} {'ERROR' if i == 11 else 'WARNING'}:searx.test: failure {i}\n"
            for i in range(12)), encoding="utf-8")
    (tmp_path / "policy.jsonl").write_text(
        "".join(json.dumps({"run_id": f"run-{i}", "error": f"policy failure {i}"}) + "\n"
                for i in range(6)), encoding="utf-8")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)

    compact = collect_logs(limit=6, source="all")
    assert compact["count"] == 6
    assert {row["source"] for row in compact["logs"]} == {"server", "searxng", "policy"}
    assert all(len(row["message"]) <= 4000 for row in compact["logs"])

    server = collect_logs(limit=3, source="server")
    assert server["count"] == 3
    assert {row["source"] for row in server["logs"]} == {"server"}

    errors = collect_logs(limit=50, source="searxng", level="ERROR")
    assert errors["count"] == 1
    assert errors["logs"][0]["level"] == "ERROR"

    policy = collect_logs(limit=50, source="policy")
    assert policy["count"] == 6
    assert all(row["source"] == "policy" and row["level"] == "ERROR" for row in policy["logs"])


def test_delete_all_timestamped_logs_preserves_undated_records(tmp_path, monkeypatch):
    """Exercise bulk deletion only against an in-memory DB and temporary files."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database.models import Base, ExecutionLog

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    (tmp_path / "server.log").write_text(
        "2025-01-01T00:00:00+00:00 old file line\n"
        "2026-12-24T00:00:00+00:00 recent file line\n"
        "undated file line\n",
        encoding="utf-8",
    )
    db.add_all([
        ExecutionLog(message="old event", created_at="2025-01-01T00:00:00+00:00"),
        ExecutionLog(message="recent event", created_at="2026-12-24T00:00:00+00:00"),
        ExecutionLog(message="undated event", created_at="not-a-date"),
    ])
    db.commit()

    first = delete_old_logs(before="2026-01-01T00:00:00Z", source="all", db=db)
    assert first["database"] == 1
    assert db.query(ExecutionLog).count() == 2
    assert "old file line" not in (tmp_path / "server.log").read_text(encoding="utf-8")

    # A future cutoff is the API's explicit delete-all-timestamped-records path.
    second = delete_old_logs(before="2027-01-01T00:00:00Z", source="all", db=db)
    remaining = db.query(ExecutionLog).all()
    assert second["database"] == 1
    assert [row.message for row in remaining] == ["undated event"]
    assert (tmp_path / "server.log").read_text(encoding="utf-8") == "undated file line\n"
    assert second["retained_undated"] >= 1
    db.close()
    engine.dispose()
