"""The conversational trigger, end to end: "fix it" after a failed turn really fixes it."""
from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid

import pytest

from app.database.models import SessionLocal, Task, TaskStep


def _failed_run_with_broken_json(conversation_id: str):
    """A real failure: an existing project config that genuinely does not parse."""
    from app.core import config
    target = config.WORKSPACE_DIR / "projects" / "turns" / "settings.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"name": "turns", "tags": ["a", "b",],}', encoding="utf-8")
    real = subprocess.run([sys.executable, "-c",
                           f"import json,pathlib;json.loads(pathlib.Path({str(target)!r}).read_text())"],
                          capture_output=True, text=True)
    assert real.returncode != 0
    run_id = "run-" + uuid.uuid4().hex[:12]
    with SessionLocal() as db:
        db.add(Task(id=run_id, conversation_id=conversation_id, request="settings.json را بخوان",
                    status="failed", plan={}, result="", error=real.stderr.strip()[-1500:],
                    selected_model="m"))
        db.add(TaskStep(id="step-" + uuid.uuid4().hex[:8], task_id=run_id, order_index=0,
                        title="read settings", description="", agent_id="main",
                        tool_name="file_read", status="failed", error=real.stderr.strip()))
        db.commit()
    return run_id, target


def _wait_message(client, conversation_id: str, run_id: str, timeout: float = 90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        conv = client.get(f"/api/conversations/{conversation_id}").json()
        for m in conv["messages"]:
            if m["role"] == "assistant" and m.get("run_id") == run_id:
                return m
        time.sleep(0.3)
    raise TimeoutError("repair turn produced no answer")


@pytest.fixture()
def conversation(client) -> str:
    r = client.post("/api/conversations", json={"title": "repair turn"})
    return r.json()["id"]


def test_fix_it_message_starts_a_repair_turn_that_really_fixes_the_file(client, conversation):
    failed_run, target = _failed_run_with_broken_json(conversation)

    r = client.post("/api/conversations/chat", json={
        "message": "این خطا رو درست کن", "conversation_id": conversation,
        "stream": False, "auto_model": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "repairing", body
    assert body["parent_run_id"] == failed_run
    repair_run = body["run_id"]

    message = _wait_message(client, conversation, repair_run)
    assert message["metadata"]["repair_of"] == failed_run
    assert json.loads(target.read_text())["name"] == "turns"      # the file is fixed
    assert "برطرف" in message["content"] or "fix" in message["content"].lower()

    job = client.get(f"/api/nextgen/repair/jobs/{body['repair_id']}").json()
    assert job["state"] in ("verified", "done"), job
    segs = client.get(f"/api/nextgen/turns/{repair_run}/segments").json()["segments"]
    assert any(s["kind"] == "repair" for s in segs)

    # the repair turn itself is a normal turn: both messages are persisted for replay
    conv = client.get(f"/api/conversations/{conversation}").json()
    mine = [m for m in conv["messages"] if m.get("run_id") == repair_run]
    assert [m["role"] for m in mine] == ["user", "assistant"], mine


def test_an_ordinary_message_is_never_hijacked_by_the_repair_trigger(client, conversation):
    _failed_run_with_broken_json(conversation)
    r = client.post("/api/conversations/chat", json={
        "message": "یک پروژه از گیت‌هاب کلون کن و ساختارش را بررسی کن",
        "conversation_id": conversation, "stream": False, "auto_model": True})
    assert r.status_code == 200, r.text
    assert r.json()["status"] != "repairing"


def test_fix_it_without_a_failed_turn_is_not_a_repair(client, conversation):
    r = client.post("/api/conversations/chat", json={
        "message": "درستش کن", "conversation_id": conversation,
        "stream": False, "auto_model": True})
    assert r.status_code == 200, r.text
    assert r.json()["status"] != "repairing"


def test_durable_job_endpoint_survives_the_request(client, conversation):
    failed_run, target = _failed_run_with_broken_json(conversation)
    start = client.post("/api/nextgen/repair/jobs",
                        json={"run_id": failed_run, "allow_self": True})
    assert start.status_code == 200
    repair_id = start.json()["repair_id"]
    assert start.json()["state"] == "queued"
    t0 = time.time()
    while time.time() - t0 < 60:
        job = client.get(f"/api/nextgen/repair/jobs/{repair_id}").json()
        if job["state"] in ("done", "failed", "needs_model"):
            break
        time.sleep(0.2)
    assert job["state"] in ("done", "failed"), job
    assert json.loads(target.read_text())["name"] == "turns"
    assert client.get("/api/nextgen/repair/channel").status_code == 200
