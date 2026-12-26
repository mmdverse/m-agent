"""Providers must receive real prior turns in the same chat and recall of recent chats."""
import sys
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import pytest

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.database import models
from app.database.models import Conversation, Message, utcnow
from app.memory import history as hist_mod


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(hist_mod, "SessionLocal", Session)
    with Session() as s:
        c1 = Conversation(id="c1", title="First chat", updated_at=utcnow())
        c2 = Conversation(id="c2", title="Second chat", updated_at=utcnow())
        s.add_all([c1, c2])
        s.add_all([
            Message(id="m1", conversation_id="c1", role="user", content="Remember: my name is Ali", run_id="r1", created_at=utcnow()),
            Message(id="m2", conversation_id="c1", role="assistant", content="Got it, Ali.", run_id="r1", created_at=utcnow()),
            Message(id="m3", conversation_id="c2", role="user", content="What is my name?", run_id="r2", created_at=utcnow()),
            Message(id="m4", conversation_id="c2", role="assistant", content="You are Ali.", run_id="r2", created_at=utcnow()),
            Message(id="m5", conversation_id="c2", role="user", content="And now?", run_id="r3", created_at=utcnow()),
        ])
        s.commit()
    yield Session
    engine.dispose()


def test_same_chat_history_excludes_current_run(db):
    rows = hist_mod.conversation_messages("c2", exclude_run_id="r3")
    assert [r["role"] for r in rows] == ["user", "assistant"]
    assert rows[0]["content"] == "What is my name?"
    assert rows[1]["content"] == "You are Ali."
    all_rows = hist_mod.conversation_messages("c2")
    assert [r["content"] for r in all_rows][-1] == "And now?"


def test_new_chat_recalls_recent_chats(db):
    block = hist_mod.recent_chats_block("c2")
    assert "First chat" in block
    assert "my name is Ali" in block
    assert "Second chat" not in block
