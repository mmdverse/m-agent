"""Self-repair phase 2: repair memory, model patch channel, durable jobs, safe restart."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.nextgen import repair as rp
from app.nextgen import repair_model, repair_runner, selfrestart


@pytest.fixture()
def project(tmp_path):
    p = tmp_path / "proj"
    (p / "cfg").mkdir(parents=True)
    (p / "cfg" / "settings.json").write_text('{"a": 1, "b": [1,2,],}', encoding="utf-8")
    (p / "src").mkdir()
    (p / "src" / "app.py").write_text("def broken(:\n", encoding="utf-8")
    return p


def _engine(project, db, **kw):
    applier = rp.FsApplier(workspace=project, self_root=None, python=__import__("sys").executable)
    return rp.RepairEngine(str(db), applier, workspace=project,
                           python=__import__("sys").executable, **kw)


# ------------------------------------------------------------------- memory
def test_a_known_fix_is_tried_first_next_time(project, db):
    eng = _engine(project, db)
    ev = rp.Evidence(run_id="r1", error="JSONDecodeError: Expecting value",
                     files=[str(project / "cfg" / "settings.json")])
    first = eng.run(ev, emit_segments=False)
    assert first.status == "REPAIRED"
    assert first.attempts[0].summary == "strip trailing commas / repair the JSON document"

    # second identical failure, same fingerprint → learned action leads and is labelled
    (project / "cfg" / "settings.json").write_text('{"a": 1,,}', encoding="utf-8")
    second = eng.run(rp.Evidence(run_id="r2", error="JSONDecodeError: Expecting value",
                                 files=[str(project / "cfg" / "settings.json")]),
                     emit_segments=False)
    assert second.fingerprint == first.fingerprint
    assert "known fix for this failure" in second.attempts[0].summary
    lessons = eng.lessons(first.fingerprint)
    assert lessons and lessons[0]["ok"] >= 1


def test_memory_can_be_disabled(project, db, monkeypatch):
    eng = _engine(project, db)
    monkeypatch.setattr(eng, "use_memory", False)
    eng.run(rp.Evidence(run_id="r1", error="JSONDecodeError: bad json",
                        files=[str(project / "cfg" / "settings.json")]), emit_segments=False)
    assert eng.lessons(rp.classify("JSONDecodeError: bad json").fingerprint) == []


# ------------------------------------------------------------ patch channel
def test_patch_provider_is_used_and_verified(project, db):
    target = project / "src" / "app.py"
    eng = _engine(project, db, patch_provider=lambda failure, action:
                  "def fixed():\n    return 1\n")
    res = eng.run(rp.Evidence(run_id="r1", error=f'File "{target}"\nSyntaxError: invalid syntax',
                              files=[str(target)]), emit_segments=False)
    assert res.status == "REPAIRED", res.to_dict()
    assert "return 1" in target.read_text()


def test_patch_provider_failure_does_not_break_the_engine(project, db):
    target = project / "src" / "app.py"
    def boom(failure, action):
        raise RuntimeError("channel offline")
    eng = _engine(project, db, patch_provider=boom)
    res = eng.run(rp.Evidence(run_id="r1", error=f'File "{target}"\nSyntaxError: invalid syntax',
                              files=[str(target)]), emit_segments=False)
    assert res.status in ("NEEDS_MODEL", "EXHAUSTED")
    assert any("channel offline" in a.detail for a in res.attempts)
    assert target.read_text() == "def broken(:\n"      # untouched


class _Chat(BaseHTTPRequestHandler):
    reply = "```python\ndef fixed():\n    return 7\n```"
    status = 200

    def log_message(self, *_a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length", "0"))
        self.rfile.read(n)
        body = json.dumps({"id": "x", "object": "chat.completion",
                           "choices": [{"index": 0, "message": {"role": "assistant",
                                        "content": _Chat.reply}}]}).encode()
        self.send_response(_Chat.status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def channel_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def _add_provider(base_url: str, name: str = "Repair Test Provider"):
    from app.database.models import ModelConfig, Provider, SessionLocal
    from app.core.security import obfuscate_key
    with SessionLocal() as db:
        p = Provider(id="prov-" + name.replace(" ", "")[:8], name=name, base_url=base_url,
                     api_key_enc=obfuscate_key("sk-test-repair"), enabled=True)
        db.add(p)
        db.flush()
        db.add(ModelConfig(id="mdl-" + name.replace(" ", "")[:8], provider_id=p.id,
                           model_id="repair-mock", display_name="Repair Mock",
                           enabled=True, is_default=True, priority=0, capabilities={}))
        db.commit()
    return p.id, f"mdl-{name.replace(' ', '')[:8]}"


def test_repair_channel_reads_the_database_and_returns_a_patch(channel_server):
    from app.core import config
    # Pin the preferred model explicitly: the session DB may hold leftover mock
    # providers from earlier suites, and the channel must answer from THIS test's
    # provider regardless of candidate order.
    _prov_id, _row_id = _add_provider(channel_server, name="Repair Test Provider")
    ch = repair_model.RepairChannel(str(config.DB_PATH), timeout=10, preferred_model_id=_row_id)
    patch = ch.propose_patch(path="src/app.py", content="def broken(:\n",
                             failure_text="SyntaxError: invalid syntax", failure_kind="syntax_error")
    assert patch and "def fixed" in patch
    assert ch.last_model


def test_repair_channel_returns_none_when_everything_is_down(monkeypatch):
    """Everything unreachable → None (never an exception), so the engine degrades safely."""
    from app.core import config
    from app.database.models import Provider, SessionLocal
    with SessionLocal() as db:                 # isolate: only the dead provider is enabled
        db.query(Provider).update({Provider.enabled: False})
        db.commit()
    try:
        _add_provider("http://127.0.0.1:1/v1", name="Dead Provider")
        ch = repair_model.RepairChannel(str(config.DB_PATH), timeout=3)
        assert ch.propose_patch(path="a.py", content="x", failure_text="boom") is None
        assert ch.last_error
    finally:
        with SessionLocal() as db:
            db.query(Provider).update({Provider.enabled: True})
            db.commit()


@pytest.mark.parametrize("text,expected", [
    ("```python\nprint(1)\n```", "print(1)\n"),
    ("UNFIXABLE", None),
    ("Sorry, I cannot fix this file", None),
    ("", None),
])
def test_patch_extraction_is_strict(text, expected):
    assert repair_model.extract_patch(text) == expected


# --------------------------------------------------------- durable job state
def test_durable_job_moves_through_its_states(project, db, monkeypatch):
    repair_id = repair_runner.create(str(db), run_id="run-x", conversation_id="c1",
                                     parent_run_id="run-failed", reason="test")
    row = repair_runner.get(str(db), repair_id)
    assert row["state"] == "queued" and row["parent_run_id"] == "run-failed"

    eng = _engine(project, db)
    monkeypatch.setattr(repair_runner, "build_engine", lambda *a, **k: eng)
    monkeypatch.setattr(repair_runner, "_resume", lambda run_id: True)
    monkeypatch.setattr(eng, "capture", lambda run_id: rp.Evidence(
        run_id=run_id, error="JSONDecodeError: bad json",
        files=[str(project / "cfg" / "settings.json")]))
    out = repair_runner.execute(str(db), repair_id, auto_restart=False)
    assert out["ok"] and out["status"] == "REPAIRED", out
    row = repair_runner.get(str(db), repair_id)
    # the job is finished; the resume itself belongs to the async wrapper (event loop)
    assert row["state"] == "done" and row["resume_requested"] == 1
    assert out["resume_requested"] is True
    assert row["result"]["status"] == "REPAIRED"


def test_a_failed_smoke_gate_rolls_back_and_never_restarts(project, db, monkeypatch):
    repair_id = repair_runner.create(str(db), run_id="run-y", conversation_id="c1",
                                     reason="test")
    eng = _engine(project, db, patch_provider=lambda f, a: "def fixed():\n    return 1\n")
    monkeypatch.setattr(repair_runner, "build_engine", lambda *a, **k: eng)
    # a real self-repair touches the backend package, which is what needs the reload
    target = project / "backend" / "app" / "api" / "app.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("def broken(:\n", encoding="utf-8")
    monkeypatch.setattr(eng, "capture", lambda run_id: rp.Evidence(
        run_id=run_id, error=f'File "{target}"\nSyntaxError: invalid syntax',
        files=[str(target)]))
    monkeypatch.setattr(selfrestart, "smoke",
                        lambda **kw: {"ok": False, "checks": [{"check": "import", "ok": False,
                                                               "output": "ImportError"}]})
    spawned: list = []
    monkeypatch.setattr(selfrestart, "request_restart",
                        lambda *a, **k: spawned.append(k) or {"recorded": True})
    out = repair_runner.execute(str(db), repair_id, auto_restart=True)
    assert out["state"] == "failed" and out["reason"] == "smoke_gate"
    assert spawned == []                                  # no restart on a red gate
    assert target.read_text() == "def broken(:\n"         # rolled back


def test_interrupted_jobs_are_recovered_at_boot(db):
    rid = repair_runner.create(str(db), run_id="run-z", reason="crash")
    con = __import__("app.nextgen.store", fromlist=["store"]).connect(str(db))
    con.execute("UPDATE repair_jobs SET state='running' WHERE repair_id=?", (rid,))
    con.close()
    out = repair_runner.recover_interrupted(str(db))
    assert rid in out["interrupted"]
    assert repair_runner.get(str(db), rid)["state"] == "interrupted"


# ------------------------------------------------------------ restart protocol
def test_restart_is_recorded_but_not_spawned_in_dry_run(db, monkeypatch):
    monkeypatch.setenv("M_AGENT_SELF_RESTART", "0")
    rid = repair_runner.create(str(db), run_id="run-r", conversation_id="c1", reason="test")
    out = selfrestart.request_restart(str(db), repair_id=rid, run_id="run-r",
                                      paths=["backend/app/x.py"], resume=True)
    assert out["recorded"] and not out["spawned"] and "dry run" in out["note"]
    assert out["backend_files"] == ["backend/app/x.py"]
    assert [r["repair_id"] for r in selfrestart.pending_resumes(str(db))] == [rid]
    selfrestart.consume(str(db), rid)
    assert selfrestart.pending_resumes(str(db)) == []


def test_frontend_and_backend_paths_are_classified():
    assert selfrestart.backend_files(["backend/app/api/x.py", "README.md"]) == ["backend/app/api/x.py"]
    assert selfrestart.touches_frontend(["frontend/src/components/A.tsx"])
    assert not selfrestart.touches_frontend(["backend/app/x.py"])
    assert not selfrestart.touches_frontend(["frontend/node_modules/x.js"])


def test_smoke_gate_catches_a_broken_import(tmp_path, monkeypatch):
    """A real subprocess import: the gate must fail for a broken module."""
    from app.core import config
    root = tmp_path / "root"
    (root / "backend" / "app").mkdir(parents=True)
    (root / "backend" / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "backend" / "app" / "api").mkdir()
    (root / "backend" / "app" / "api" / "__init__.py").write_text("", encoding="utf-8")
    (root / "backend" / "app" / "api" / "app.py").write_text("import missing_module_xyz\n",
                                                             encoding="utf-8")
    monkeypatch.setattr(config, "ROOT", root, raising=False)
    bad = selfrestart.smoke(root=root)
    assert bad["ok"] is False and bad["checks"][0]["ok"] is False
    (root / "backend" / "app" / "api" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    good = selfrestart.smoke(root=root)
    assert good["ok"] is True and "import-ok" in good["checks"][0]["output"]


# ------------------------------------------------------------------- trigger
def test_repair_intent_detection_is_narrow():
    from app.nextgen.repair_turn import looks_like_repair
    for text in ("مشکل رو حل کن", "این خطا رو درست کن", "fix it", "Please fix this",
                 "can you repair it?"):
        assert looks_like_repair(text), text
    for text in ("یک پروژه از گیت‌هاب کلون کن و بررسیش کن",
                 "این فایل را بخوان و خلاصه کن", "write a report", "hello",
                 "درست است که این فایل بزرگ است؟"):
        assert not looks_like_repair(text), text


def test_only_a_managed_process_is_restarted(tmp_path):
    """A repair must never kill a process that this project does not own."""
    root = tmp_path
    (root / "data").mkdir()
    ok, why = selfrestart._is_managed_process(root)
    assert not ok and "pid file" in why

    (root / "data" / "magent.pid").write_text("1", encoding="utf-8")
    ok, why = selfrestart._is_managed_process(root)
    assert not ok and "invalid pid" in why

    (root / "data" / "magent.pid").write_text("999999", encoding="utf-8")
    ok, why = selfrestart._is_managed_process(root)
    assert not ok


def test_restart_skips_an_unmanaged_process_but_keeps_the_resume_marker(db, monkeypatch):
    monkeypatch.setenv("M_AGENT_SELF_RESTART", "1")
    rid = repair_runner.create(str(db), run_id="run-u", conversation_id="c1", reason="test")
    monkeypatch.setattr(selfrestart, "_is_managed_process",
                        lambda root: (False, "started outside scripts/start.sh"))
    out = selfrestart.request_restart(str(db), repair_id=rid, run_id="run-u",
                                      paths=["backend/app/x.py"], resume=True)
    assert out["recorded"] and not out["spawned"]
    assert "outside m-agent's supervisor" in out["note"]
    assert [r["repair_id"] for r in selfrestart.pending_resumes(str(db))] == [rid]
