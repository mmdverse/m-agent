"""Factory reset: it must either refuse, or leave a genuinely fresh installation.

The destructive case runs in a subprocess with its own data/workspace directories — a
reset deletes databases, so testing it against the shared fixture would poison every
other test in the session.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------- guards
def test_reset_without_the_confirmation_string_is_refused():
    from app.core import factory_reset

    with pytest.raises(PermissionError):
        factory_reset.reset("")
    with pytest.raises(PermissionError):
        factory_reset.reset("yes please")


def test_inventory_reports_counts_and_the_confirmation_word():
    from app.core import factory_reset

    inv = factory_reset.inventory()
    assert inv["confirmation"] == "RESET"
    assert "counts" in inv and "workspace_files" in inv
    assert isinstance(inv["data_size_bytes"], int)


def test_api_rejects_a_reset_without_confirmation(client):
    """A stray POST from the UI must not destroy anything."""
    r = client.post("/api/system/factory-reset", json={"confirm": ""})
    assert r.status_code == 400
    assert "RESET" in r.text


def test_api_preview_is_read_only(client):
    before = client.get("/api/system/factory-reset").json()
    again = client.get("/api/system/factory-reset").json()
    assert before["counts"].keys() == again["counts"].keys()


# --------------------------------------------------------------------- real run
SCRIPT = r"""
import json, os, sys
from pathlib import Path

data = Path(os.environ["M_AGENT_DATA_DIR"])
ws = Path(os.environ["M_AGENT_WORKSPACE_DIR"])
skills = Path(os.environ["M_AGENT_SKILLS_DIR"])

from app.core import config
from app.core import factory_reset
from app.database.models import (Conversation, Memory, Message, Provider, SessionLocal, Task,
                                 utcnow)

# --- seed a realistic installation
with SessionLocal() as db:
    db.add(Provider(id="p1", name="Seed", base_url="http://127.0.0.1:9", api_key_enc="x",
                    enabled=True, created_at=utcnow()))
    db.add(Conversation(id="c1", title="hello", created_at=utcnow()))
    db.add(Message(id="m1", conversation_id="c1", role="user", content="hi", created_at=utcnow()))
    db.add(Memory(id="mem1", content="remember me", category="fact", created_at=utcnow()))
    db.add(Task(id="t1", status="completed", request="x", created_at=utcnow()))
    db.commit()

(ws / "projects" / "demo").mkdir(parents=True, exist_ok=True)
(ws / "projects" / "demo" / "main.py").write_text("print('hi')\n")
(ws / "uploads" / "photo.png").write_bytes(b"\x89PNG")
(ws / "outputs" / "report.md").write_text("# report\n")
(data / "logs" / "old.log").write_text("noise\n")
(data / ".secret.key").write_text("key")
skills.mkdir(parents=True, exist_ok=True)
(skills / "myskill.md").write_text("user skill")

before = factory_reset.inventory()
summary = factory_reset.reset("RESET")

# --- fresh installation checks
after = factory_reset.inventory()
checks = {
    "ok": summary["ok"],
    "db_empty_conversations": after["counts"].get("conversations") == 0,
    "db_empty_messages": after["counts"].get("messages") == 0,
    "db_empty_tasks": after["counts"].get("tasks") == 0,
    "db_empty_memories": after["counts"].get("memories") == 0,
    "db_empty_providers": after["counts"].get("providers") == 0,
    "workspace_empty": after["workspace_files"] == 0,
    "no_project_files": not (ws / "projects" / "demo" / "main.py").exists(),
    "secret_key_gone": not (data / ".secret.key").exists(),
    "old_log_gone": not (data / "logs" / "old.log").exists(),
    "user_skill_gone": not (skills / "myskill.md").exists(),
    "workspace_dir_recreated": (ws / "projects").is_dir() and (ws / "outputs").is_dir(),
    "db_file_recreated": Path(config.DB_PATH).exists(),
}
checks["before_had_messages"] = before["counts"].get("messages") == 1
checks["before_workspace_files"] = before["workspace_files"] == 3
print(json.dumps({"before_counts": before.get("counts"), "checks": checks, "summary": {
    "removed": summary["removed"], "ok": summary["ok"],
    "reset_state": summary["reset_state"]}}, ensure_ascii=False))
"""


def test_factory_reset_leaves_a_first_start_installation(tmp_path):
    data = tmp_path / "data"
    ws = tmp_path / "workspace"
    skills = tmp_path / "skills"
    for d in (data / "logs", data / "cache", data / "database", ws / "projects",
              ws / "uploads", ws / "outputs", skills):
        d.mkdir(parents=True, exist_ok=True)

    env = {
        **os.environ,
        "M_AGENT_DATA_DIR": str(data),
        "M_AGENT_WORKSPACE_DIR": str(ws),
        "M_AGENT_SKILLS_DIR": str(skills),
        "PYTHONPATH": str(ROOT / "backend"),
        "PYTHONUNBUFFERED": "1",
    }
    proc = subprocess.run([sys.executable, "-c", SCRIPT], env=env, capture_output=True,
                          text=True, timeout=180, cwd=str(ROOT))
    assert proc.returncode == 0, proc.stderr[-3000:]
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    checks = payload["checks"]
    failed = [name for name, ok in checks.items() if not ok]
    assert not failed, {"failed": failed, "summary": payload["summary"], "checks": checks}
    assert payload["summary"]["ok"] is True
    assert payload["summary"]["removed"]["database_files"] >= 1
