"""Self-repair: classification, deterministic fixes, snapshot/rollback, guards.

The end-to-end test uses a real temporary project, a real `python3` check as the
failure and as the verification, and the real `FsApplier` — no mocks of the pipeline.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.nextgen import repair as rp


@pytest.fixture()
def project(tmp_path):
    p = tmp_path / "proj"
    (p / "config").mkdir(parents=True)
    (p / "src").mkdir(parents=True)
    (p / "config" / "settings.json").write_text(
        '{\n  "name": "demo",\n  "port": 8765,\n  "tags": ["a", "b",],\n}\n', encoding="utf-8")
    (p / "src" / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    return p


@pytest.fixture()
def engine(project, tmp_path, monkeypatch):
    monkeypatch.setenv("M_AGENT_DATA_DIR", str(tmp_path / "data"))
    applier = rp.FsApplier(workspace=project, self_root=None)
    return rp.RepairEngine(str(tmp_path / "ng.sqlite"), applier, workspace=project,
                           python=sys.executable)


# ------------------------------------------------------------------ classify
@pytest.mark.parametrize("text,expected", [
    ('File "src/app.py", line 3\n    def f(\n         ^\nSyntaxError: invalid syntax', "syntax_error"),
    ("json.decoder.JSONDecodeError: Expecting property name enclosed in double quotes",
     "json_decode"),
    ("ModuleNotFoundError: No module named 'yaml'", "module_missing_py"),
    ("Error: Cannot find module 'left-pad'", "module_missing_npm"),
    ("ValueError: bad magic number in 'app': b'\\x00\\x00'", "stale_pyc"),
    ("OSError: [Errno 98] Address already in use", "port_in_use"),
    ("PermissionError: [Errno 13] Permission denied: 'out/x.txt'", "permission"),
    ("FileNotFoundError: [Errno 2] No such file or directory: 'data/in.csv'", "file_not_found"),
    ("socket.timeout: timed out", "timeout"),
    ("Max retries exceeded with url / Connection refused", "network"),
    ("openai.AuthenticationError: Error code: 401 - invalid_api_key", "provider_auth"),
    ("Error code: 429 - rate limit exceeded", "provider_quota"),
    ("2 failed, 5 passed in 1.2s", "test_failure"),
    ("TypeError: 'NoneType' object is not subscriptable", "tool_crash"),
])
def test_classification_is_specific(text, expected):
    assert rp.classify(text).klass == expected


def test_fingerprint_is_stable_and_collapses_volatile_numbers():
    a = rp.classify("FileNotFoundError: no such file: run 12345/x.csv")
    b = rp.classify("FileNotFoundError: no such file: run 98765/x.csv")
    c = rp.classify("ModuleNotFoundError: No module named 'yaml'")
    assert a.fingerprint == b.fingerprint
    assert a.fingerprint != c.fingerprint
    assert rp.classify("boom").confidence < 0.9


def test_strategies_are_ordered_and_end_with_report(engine):
    f = engine.diagnose("ModuleNotFoundError: No module named 'yaml'")
    acts = engine.strategies(f)
    assert acts[0].kind == "install_py" and acts[0].params["package"] == "PyYAML"
    assert acts[-1].kind == "report"
    assert all(a.risk != "high" for a in acts)
    patched = engine.strategies(engine.diagnose("SyntaxError: invalid syntax"))
    assert any(a.kind == "patch" and a.requires == "patch" for a in patched)


# ------------------------------------------------------------- real repairs
def test_json_repair_is_verified_by_reparsing(engine, project):
    target = project / "config" / "settings.json"
    raw = subprocess.run([sys.executable, "-c",
                          f"import json,pathlib;json.loads(pathlib.Path({str(target)!r}).read_text())"],
                         capture_output=True, text=True)
    assert raw.returncode != 0 and "JSONDecodeError" in raw.stderr  # a real failure

    ev = rp.Evidence(run_id="r-json", error=raw.stderr, files=[str(target)])
    res = engine.run(ev, emit_segments=False)
    assert res.klass == "json_decode"
    assert res.status == "REPAIRED", res.to_dict()
    assert json.loads(target.read_text())["port"] == 8765        # fixed and valid
    check = subprocess.run([sys.executable, "-c",
                            f"import json,pathlib;json.loads(pathlib.Path({str(target)!r}).read_text())"])
    assert check.returncode == 0                                 # real verifier agrees


def test_missing_directory_is_created_and_verified(engine, project):
    ev = rp.Evidence(run_id="r-dir",
                     error="FileNotFoundError: [Errno 2] No such file or directory: "
                           f"'{project}/outputs/report/out.csv'")
    res = engine.run(ev, emit_segments=False)
    assert res.status in ("REPAIRED", "IMPROVED"), res.to_dict()
    assert (project / "outputs" / "report").is_dir()


def test_stale_bytecode_is_cleared(engine, project):
    cache = project / "src" / "__pycache__"
    cache.mkdir()
    (cache / "app.cpython-313.pyc").write_bytes(b"\x00\x00")
    ev = rp.Evidence(run_id="r-pyc", error="ValueError: bad magic number in 'app'")
    res = engine.run(ev, emit_segments=False)
    assert res.status == "REPAIRED", res.to_dict()
    assert not cache.exists()


def test_missing_module_uses_the_real_package_name(engine, monkeypatch):
    calls = {}

    class Fake(rp.Applier):
        workspace = "/tmp/fake"

        def read(self, path): return ""
        def write(self, path, content): pass
        def exists(self, path): return False

        def run(self, command, cwd="", timeout=60):
            calls.setdefault("cmds", []).append(command)
            if "pip install" in command:
                return {"exit_code": 0, "output": "ok", "error": "", "duration_ms": 1}
            return {"exit_code": 0, "output": "", "error": "", "duration_ms": 1}

    eng = rp.RepairEngine("/tmp/repair-test.sqlite", Fake(), max_attempts=2)
    res = eng.run(rp.Evidence(run_id="r-pip", error="ModuleNotFoundError: No module named 'yaml'"),
                  emit_segments=False)
    assert res.status == "REPAIRED", res.to_dict()
    assert any("pip install" in c and "PyYAML" in c for c in calls["cmds"])
    assert any("import yaml" in c for c in calls["cmds"])   # verified by import, not hope


# ----------------------------------------------------------------- guards
def test_patch_that_does_not_parse_is_rolled_back(engine, project):
    target = project / "src" / "app.py"
    before = target.read_text()
    ev = rp.Evidence(run_id="r-patch", error=f'File "{target}", line 1\nSyntaxError: invalid syntax',
                     files=[str(target)])
    res = engine.run(ev, patch=lambda failure, action: "def broken(:\n", emit_segments=False)
    assert res.status in ("EXHAUSTED", "UNREPAIRED"), res.to_dict()
    assert target.read_text() == before          # byte-identical restore
    assert res.rolled_back and str(target) in res.rolled_back


def test_patch_without_a_model_is_reported_honestly(engine, project):
    target = project / "src" / "app.py"
    ev = rp.Evidence(run_id="r-need", error=f'File "{target}", line 1\nSyntaxError: invalid syntax',
                     files=[str(target)])
    res = engine.run(ev, patch=None, emit_segments=False)
    assert res.status == "NEEDS_MODEL", res.to_dict()
    assert "needs_model" in [a.detail for a in res.attempts]
    assert res.next_step and "minimal reproduction" in res.next_step


def test_good_patch_is_verified_and_kept(engine, project):
    target = project / "src" / "app.py"
    target.write_text("def broken(:\n", encoding="utf-8")
    ev = rp.Evidence(run_id="r-ok", error=f'File "{target}", line 1\nSyntaxError: invalid syntax',
                     files=[str(target)])
    res = engine.run(ev, patch=lambda failure, action: "def fixed():\n    return 42\n",
                     emit_segments=False)
    assert res.status == "REPAIRED", res.to_dict()
    assert "return 42" in target.read_text()
    assert engine.rollback(res)                             # snapshots exist
    assert "broken" in target.read_text()


def test_attempt_budget_is_respected(project, tmp_path):
    class AlwaysFails(rp.Applier):
        workspace = str(project)
        calls = 0

        def read(self, path): return "{}"
        def write(self, path, content): pass
        def exists(self, path): return True

        def run(self, command, cwd="", timeout=60):
            AlwaysFails.calls += 1
            return {"exit_code": 1, "output": "", "error": "still broken", "duration_ms": 1}

    eng = rp.RepairEngine(str(tmp_path / "b.sqlite"), AlwaysFails(), max_attempts=2)
    res = eng.run(rp.Evidence(run_id="r-budget", error="ModuleNotFoundError: No module named 'zzz'"),
                  emit_segments=False)
    assert res.status == "EXHAUSTED"
    assert len(res.attempts) <= 2
    assert AlwaysFails.calls <= 4


def test_repeating_the_same_action_is_refused(engine, project, monkeypatch):
    target = project / "config" / "settings.json"
    seen: list[str] = []

    def fake_run(command, cwd="", timeout=60):
        seen.append(command)
        return {"exit_code": 1, "output": "", "error": "nope", "duration_ms": 1}

    monkeypatch.setattr(engine.applier, "run", fake_run)
    # A patch strategy that keeps failing must not loop forever on the same fingerprint.
    engine.max_attempts = 5
    ev = rp.Evidence(run_id="r-loop", error=f'File "{target}"\nSyntaxError: invalid syntax',
                     files=[str(target)])
    res = engine.run(ev, patch=lambda f, a: '{"bad": }', emit_segments=False)
    assert len(res.attempts) <= 5
    assert res.status in ("EXHAUSTED", "UNREPAIRED")


# ------------------------------------------------------------------ safety
def test_scope_guard_refuses_paths_outside_the_project(project, tmp_path):
    applier = rp.FsApplier(workspace=project, self_root=None)
    with pytest.raises(PermissionError):
        applier.write("/etc/passwd", "x")
    with pytest.raises(PermissionError):
        applier.read(str(tmp_path / "outside.txt"))
    # the m-agent source is reachable only when explicitly enabled
    applier2 = rp.FsApplier(workspace=project, self_root=tmp_path, allow_self=True)
    applier2.write(str(tmp_path / "inside.txt"), "ok")
    assert (tmp_path / "inside.txt").read_text() == "ok"
    applier3 = rp.FsApplier(workspace=project, self_root=tmp_path, allow_self=False)
    with pytest.raises(PermissionError):
        applier3.write(str(tmp_path / "nope.txt"), "x")


def test_secrets_are_redacted_in_persisted_evidence(engine, project):
    ev = rp.Evidence(run_id="r-sec",
                     error="AuthenticationError: 401 invalid_api_key sk-abcdef1234567890abcdefghij")
    engine.run(ev, emit_segments=False)
    rows = engine.history()
    assert rows
    assert "sk-abcdef1234567890abcdefghij" not in (rows[0]["evidence"] + rows[0]["diagnosis"])


def test_failed_repair_never_claims_success(engine, project):
    ev = rp.Evidence(run_id="r-honest", error="some totally unknown explosion")
    res = engine.run(ev, emit_segments=False)
    assert res.status in ("UNREPAIRED", "EXHAUSTED", "NEEDS_MODEL")
    assert res.status != "REPAIRED"
    assert res.diagnosis.startswith("unknown")


def test_repair_is_persisted_with_attempts(engine, project):
    target = project / "config" / "settings.json"
    res = engine.run(rp.Evidence(run_id="r-persist", conversation_id="c1",
                                 error="JSONDecodeError: Expecting value", files=[str(target)]),
                     emit_segments=False)
    rows = engine.history()
    row = [r for r in rows if r["repair_id"] == res.repair_id][0]
    assert row["status"] == "REPAIRED" and row["klass"] == "json_decode"
    assert json.loads(row["attempts"])[0]["kind"] == "fix_json"
    assert row["run_id"] == "r-persist" and row["snapshot_dir"].endswith(res.repair_id)
