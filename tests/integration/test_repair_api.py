"""Self-repair over the HTTP surface: a real failed run, real evidence, real fix."""
from __future__ import annotations

import json

import pytest

from app.database.models import Message, SessionLocal, Task, TaskStep, utcnow


def _failed_task(conversation_id: str, error: str, step_error: str = "") -> str:
    """Persist a genuinely failed run exactly like the orchestrator does."""
    import uuid
    run_id = "run-" + uuid.uuid4().hex[:12]
    with SessionLocal() as db:
        db.add(Task(id=run_id, conversation_id=conversation_id, request="inspect the project",
                    status="failed", plan={}, result="", error=error, selected_model="m"))
        db.add(TaskStep(id="step-" + uuid.uuid4().hex[:8], task_id=run_id, order_index=0, title="read config",
                        description="", agent_id="main", tool_name="file_read",
                        status="failed", error=step_error or error))
        db.commit()
    return run_id


@pytest.fixture()
def conversation(client) -> str:
    r = client.post("/api/conversations", json={"title": "repair test"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_repair_endpoint_fixes_a_real_broken_json_in_the_workspace(client, conversation):
    from app.core import config
    target = config.WORKSPACE_DIR / "projects" / "repairdemo" / "settings.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"a": 1, "b": [1,2,],}', encoding="utf-8")

    # produce the error with a real interpreter, not a hand-written string
    import subprocess, sys
    real = subprocess.run([sys.executable, "-c",
                           f"import json,pathlib;json.loads(pathlib.Path({str(target)!r}).read_text())"],
                          capture_output=True, text=True)
    assert real.returncode != 0 and "JSONDecodeError" in real.stderr

    run_id = _failed_task(conversation, real.stderr.strip())   # the real traceback
    r = client.post("/api/nextgen/repair", json={"run_id": run_id, "allow_self": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["klass"] == "json_decode", body
    assert body["status"] == "REPAIRED", body
    assert json.loads(target.read_text())["a"] == 1        # the file really parses now
    assert body["snapshot_dir"]                          # original was preserved
    assert body["diagnosis"].startswith("json_decode")

    # the repair is auditable and shows up in the run's timeline
    segs = client.get(f"/api/nextgen/turns/{run_id}/segments").json()["segments"]
    assert [s["kind"] for s in segs][:1] == ["repair"]
    assert any(s["kind"] == "repair" and s["status"] == "ok" for s in segs)
    assert client.get("/api/nextgen/repairs").json()["count"] >= 1


def test_repair_endpoint_does_not_invent_a_fix_for_unknown_failures(client, conversation):
    run_id = _failed_task(conversation, "weird explosion: flux capacitor discharged")
    body = client.post("/api/nextgen/repair", json={"run_id": run_id}).json()
    assert body["status"] in ("UNREPAIRED", "EXHAUSTED", "NEEDS_MODEL")
    assert body["status"] != "REPAIRED"
    assert "unknown" in body["diagnosis"]


def test_repair_endpoint_captures_evidence_from_the_database_only(client, conversation):
    """No re-execution at capture time: the evidence comes from persisted rows."""
    run_id = _failed_task(conversation, "ModuleNotFoundError: No module named 'definitely_absent'",
                          step_error="ModuleNotFoundError: No module named 'definitely_absent'")
    segs_before = client.get(f"/api/nextgen/turns/{run_id}/segments").json()["segments"]
    assert segs_before == []
    body = client.post("/api/nextgen/repair",
                       json={"run_id": run_id, "reproduce": False}).json()
    assert body["klass"] == "module_missing_py"
    assert body["status"] in ("EXHAUSTED", "NEEDS_MODEL", "UNREPAIRED")
