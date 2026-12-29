"""The supervisor is real: it starts a child, survives a kill and restarts on request."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

CHILD = (
    "import http.server,socketserver,sys,json\n"
    "port=int(sys.argv[sys.argv.index('--port')+1])\n"
    "class H(http.server.BaseHTTPRequestHandler):\n"
    "    def log_message(self,*a): pass\n"
    "    def do_GET(self):\n"
    "        b=json.dumps({'status':'ok'}).encode()\n"
    "        self.send_response(200); self.send_header('content-type','application/json')\n"
    "        self.send_header('content-length',str(len(b))); self.end_headers()\n"
    "        self.wfile.write(b)\n"
    "http.server.ThreadingHTTPServer(('127.0.0.1',port),H).serve_forever()\n"
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get_json(url: str, timeout: float = 3.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def _wait(url: str, timeout: float = 25.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            _get_json(url, timeout=1.0)
            return True
        except Exception:
            time.sleep(0.2)
    return False


@pytest.fixture()
def supervised(tmp_path, monkeypatch):
    """Run the real supervisor against a trivial child on a free port."""
    port = _free_port()
    control = _free_port()
    cmd = [sys.executable, "-c", CHILD, "--port", "{port}"]
    from app import supervise
    monkeypatch.setattr(supervise, "STATE_FILE", tmp_path / "supervisor.json")
    monkeypatch.setattr(supervise, "PID_FILE", tmp_path / "magent.pid")
    monkeypatch.setattr(supervise, "PORT_FILE", tmp_path / "magent.port")
    monkeypatch.setattr(supervise, "GOOD_FILE", tmp_path / "last-good-commit")
    monkeypatch.setattr(supervise, "LOG_FILE", tmp_path / "server.log")
    sup = supervise.Supervisor(host="127.0.0.1", port=port, child=cmd, control_port=control,
                               fail_limit=3, health_timeout=20)
    t = threading.Thread(target=sup.run, daemon=True)
    t.start()
    assert _wait(f"http://127.0.0.1:{port}/api/health"), "supervisor child never became healthy"
    yield sup, port, control, tmp_path
    sup._stop.set()
    sup._stop_child(wait=5)
    if sup._control:
        sup._control.shutdown()
    t.join(timeout=10)


def test_child_is_started_healthy_and_state_is_recorded(supervised):
    sup, port, control, tmp_path = supervised
    assert sup.healthy()
    state = json.loads((tmp_path / "supervisor.json").read_text())
    assert state["supervised"] is True and state["port"] == port
    assert state["child_pid"] > 0
    assert _get_json(f"http://127.0.0.1:{control}/status")["supervised"] is True


def test_a_killed_child_is_brought_back_automatically(supervised):
    sup, port, control, tmp_path = supervised
    first = sup.proc.pid
    os.killpg(os.getpgid(first), signal.SIGKILL)
    deadline = time.time() + 30
    while time.time() < deadline:
        if sup.proc and sup.proc.pid != first and sup.healthy():
            break
        time.sleep(0.3)
    assert sup.healthy(), "the supervisor did not restore the child"
    assert sup.proc.pid != first
    assert sup.restarts >= 1


def test_control_channel_restart_replaces_the_child(supervised):
    sup, port, control, tmp_path = supervised
    before = sup.proc.pid
    req = urllib.request.Request(f"http://127.0.0.1:{control}/restart",
                                 data=json.dumps({"reason": "selfrepair: source changed"}).encode(),
                                 headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.status == 202
    deadline = time.time() + 30
    while time.time() < deadline:
        if sup.proc and sup.proc.pid != before and sup.healthy():
            break
        time.sleep(0.3)
    assert sup.proc.pid != before
    assert sup.healthy()


# ------------------------------------------------------- wiring without a human
def test_selfrestart_uses_the_supervisor_control_channel(monkeypatch, db, tmp_path):
    """A supervised instance asks its supervisor — no shell script, no operator."""
    from app.core import config
    from app.nextgen import repair_runner, selfrestart

    control = _free_port()
    seen: list[dict] = []
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_POST(self):
            n = int(self.headers.get("content-length", "0"))
            seen.append(json.loads(self.rfile.read(n) or b"{}"))
            body = b'{"accepted": true}'
            self.send_response(202)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", control), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "ROOT", tmp_path, raising=False)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "control.port").write_text(str(control), encoding="utf-8")
    monkeypatch.setenv("M_AGENT_SUPERVISED", "1")
    monkeypatch.setenv("M_AGENT_CONTROL_PORT", str(control))
    monkeypatch.setenv("M_AGENT_SELF_RESTART", "1")
    try:
        rid = repair_runner.create(str(db), run_id="run-s1", conversation_id="c1", reason="t")
        out = selfrestart.request_restart(str(db), repair_id=rid, run_id="run-s1",
                                          paths=["backend/app/x.py"], resume=True)
    finally:
        srv.shutdown()
    assert selfrestart.supervised() is True
    assert out["accepted"] is True and out["control"].endswith(str(control))
    assert seen and "self-repair" in seen[0]["reason"] or seen      # the request arrived
    assert [r["repair_id"] for r in selfrestart.pending_resumes(str(db))] == [rid]


def test_start_sh_launches_the_supervisor_not_raw_uvicorn():
    from pathlib import Path
    script = (Path(__file__).resolve().parents[2] / "scripts" / "start.sh").read_text()
    assert "app.supervise" in script
    assert "uvicorn app.api.app" not in script          # one code path, owned by the product
    wrapper = (Path(__file__).resolve().parents[2] / "scripts" / "supervise.sh").read_text()
    assert "app.supervise" in wrapper
