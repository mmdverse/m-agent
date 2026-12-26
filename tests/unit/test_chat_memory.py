"""Cross-chat recall and complete session erasure."""
from __future__ import annotations
from app.database.models import (
    Conversation, ExecutionLog, Memory, Message, SessionLocal, Task, ToolExecution, utcnow,
)
from app.memory.recall import context_block, search


def test_recall_sees_other_chats_and_excludes_self(client):
    with SessionLocal() as db:
        c1 = Conversation(id="conv-alpha", title="Quantum notes")
        c2 = Conversation(id="conv-beta", title="Groceries")
        db.add_all([c1, c2])
        db.add(Message(id="m1", conversation_id="conv-alpha", role="user",
                       content="We discussed quantum entanglement and Bell inequality in detail."))
        db.add(Message(id="m2", conversation_id="conv-beta", role="user", content="Buy milk and bread."))
        db.commit()

    hits = search("quantum entanglement", exclude_conversation_id="conv-beta")
    assert hits and hits[0]["conversation_id"] == "conv-alpha"
    assert "quantum" in hits[0]["snippet"].lower()
    assert not search("quantum entanglement", exclude_conversation_id="conv-alpha")
    assert "quantum" in context_block("quantum entanglement", exclude_conversation_id="conv-beta").lower()


def test_delete_erases_every_trace(client):
    with SessionLocal() as db:
        db.add(Conversation(id="conv-erase", title="Secret topic"))
        db.add(Message(id="me1", conversation_id="conv-erase", role="user",
                       content="Secret topic details about zephyr topology", run_id="run-erase"))
        db.add(Task(id="run-erase", conversation_id="conv-erase", request="Secret topic", status="completed"))
        db.add(ExecutionLog(run_id="run-erase", component="runtime", message="secret log line"))
        db.add(ToolExecution(id="te-erase", task_id="run-erase", tool_id="terminal", arguments={}))
        db.add(Memory(id="mem-erase", category="conversation", conversation_id="conv-erase",
                      content="Secret topic memory"))
        db.commit()

    r = client.delete("/api/conversations/conv-erase")
    assert r.status_code == 200 and r.json()["deleted"] is True

    with SessionLocal() as db:
        assert db.get(Conversation, "conv-erase") is None
        assert db.query(Message).filter_by(conversation_id="conv-erase").count() == 0
        assert db.get(Task, "run-erase") is None
        assert db.query(ExecutionLog).filter_by(run_id="run-erase").count() == 0
        assert db.query(ToolExecution).filter_by(task_id="run-erase").count() == 0
        assert db.query(Memory).filter_by(conversation_id="conv-erase").count() == 0
    assert search("zephyr topology") == []
