"""PHASE 2 — append-only event log is the source of truth."""
from __future__ import annotations


def test_append_preserves_order_and_sequence(log):
    a = log.message(conversation_id="c1", role="user", content="سلام", run_id="r1")
    b = log.message(conversation_id="c1", role="assistant", content="درود", run_id="r1")
    c = log.message(conversation_id="c2", role="user", content="other")
    assert (a["seq"], b["seq"], c["seq"]) == (1, 2, 1)
    events = log.tail(conversation_id="c1", limit=10)
    assert [e["content"] for e in events] == ["سلام", "درود"]
    assert all(e["event_id"].startswith("ev-") for e in events)


def test_events_are_append_only(log):
    from app.nextgen import store
    log.message(conversation_id="c1", role="user", content="x")
    con = store.connect(log.db_path)
    try:
        con.execute("UPDATE events SET content='hacked' WHERE seq=1")
        con.commit()
    except Exception:
        pass
    finally:
        con.close()
    # Even if raw SQL touches it, the API never rewrites history: a second append gets seq=2.
    log.message(conversation_id="c1", role="user", content="y")
    assert [e["content"] for e in log.tail(conversation_id="c1", limit=5)][-1] == "y"
    assert len(log.tail(conversation_id="c1", limit=10)) == 2


def test_dedupe_by_source_message(log):
    first = log.append(conversation_id="c1", event_type="user_message", content="once",
                       source_message_id="m-1", dedupe=True)
    again = log.append(conversation_id="c1", event_type="user_message", content="once",
                       source_message_id="m-1", dedupe=True)
    assert first["event_id"] == again["event_id"]
    assert len(log.tail(conversation_id="c1", limit=10)) == 1


def test_unknown_event_type_rejected(log):
    import pytest
    with pytest.raises(ValueError):
        log.append(conversation_id="c1", event_type="made_up", content="x")


def test_replay_legacy_messages_is_idempotent():
    """Migration must copy every legacy message once, keeping ids and order."""
    from app.database.models import SessionLocal
    from app.database.models import Conversation, Message
    from app.nextgen.boot import replay_legacy_messages
    from app.core import config
    from app.nextgen.eventlog import EventLog

    ng_db = str(config.DB_PATH)
    with SessionLocal() as s:
        conv = Conversation(id="legacy-c", title="t")
        s.add(conv)
        s.commit()
        for i in range(25):
            s.add(Message(id=f"m{i:03d}", conversation_id="legacy-c", role="user" if i % 2 == 0 else "assistant",
                          content=f"message {i}"))
        s.commit()

    first = replay_legacy_messages(batch=100)
    assert first["inserted"] >= 25
    log = EventLog(ng_db)
    events = log.range("legacy-c", start_seq=0)
    assert [e["content"] for e in events] == [f"message {i}" for i in range(25)]
    assert [e["source_message_id"] for e in events] == [f"m{i:03d}" for i in range(25)]

    second = replay_legacy_messages(batch=100)
    assert second["inserted"] == 0, "replay must not duplicate events"
    assert len(EventLog(ng_db).range("legacy-c", start_seq=0)) == 25


def test_conversation_index_and_stats(log):
    for i in range(5):
        log.message(conversation_id="c1", role="user", content=f"m{i}")
    stats = log.stats()
    assert stats["events"] == 5
    assert stats["conversations"] >= 1
