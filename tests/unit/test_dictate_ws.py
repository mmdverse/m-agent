"""/ws/dictate relay tests: framing, live JSON relay, end/cancel ops, honest unavailability.

Runs against a stub child (a python one-liner mimicking transcribe-stream's
[u32 len][pcm] → one JSON line protocol) so the suite never needs the real
engine; a separate skip-if-missing test drives the real binary when setup.sh
has been run.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

STUB = r'''
import struct, sys, json
stdin = sys.stdin.buffer
def emit(extra):
    sys.stdout.write(json.dumps({"committed":"", "partial":"", "final": False, **extra}) + "\n")
    sys.stdout.flush()
while True:
    hdr = stdin.read(4)
    if len(hdr) < 4: break
    (n,) = struct.unpack("<I", hdr)
    if n == 0:
        emit({}); continue
    pcm = stdin.read(n)
    if len(pcm) < n: break
    emit({"partial": "s" * (n // 3200)})
emit({"committed":"done", "partial":"", "final":True, "words":1, "seconds":1.0, "rtf":0.1})
'''


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from app.api.app import app
    from app.multimodal import dictate

    monkeypatch.setattr(dictate, "BIN_PATH", Path("stubbin"))
    monkeypatch.setattr(dictate, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(dictate, "_child_cmd", lambda lang, beam, threads:
                        ["python3", "-c", STUB])
    # readiness probe must pass even though the stub path doesn't exist
    monkeypatch.setattr(dictate, "available", lambda: (True, "ok"))
    with TestClient(app) as c:
        yield c


def test_relay_live_lines_and_final(client, capsys):
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_bytes(b"\x00" * 6400)          # 200ms of silence
        first = json.loads(ws.receive_text())
        assert first["partial"] == "s" * 2 and first["final"] is False
        ws.send_bytes(b"\x01" * 9600)          # 300ms
        second = json.loads(ws.receive_text())
        assert second["partial"] == "s" * 3
        ws.send_text(json.dumps({"op": "end"}))
        final = json.loads(ws.receive_text())
        assert final["final"] is True and final["committed"] == "done"


def test_flush_message(client):
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_text(json.dumps({"op": "noop"}))   # unknown op: no reply, connection stays
        ws.send_text("not json")                   # garbage: ignored
        ws.send_text(json.dumps({"op": "end"}))
        final = json.loads(ws.receive_text())      # EOF path still reached
        assert final["final"] is True


def test_cancel_op(client):
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_bytes(b"\x00" * 3200)
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"op": "cancel"}))
        assert json.loads(ws.receive_text()) == {"cancelled": True}


def test_unavailable_is_honest(monkeypatch, tmp_path):
    from app.api.app import app
    from app.multimodal import dictate
    monkeypatch.setattr(dictate, "available", lambda: (False, "models missing"))
    with TestClient(app) as c:
        with c.websocket_connect("/ws/dictate") as ws:
            err = json.loads(ws.receive_text())
        assert err["error"] == "stt-unavailable" and "missing" in err["detail"]


def test_real_engine_smoke():
    """Real transcribe-stream, real fa models: 1s of silence must produce a final line."""
    from app.multimodal import dictate
    ready, why = dictate.available()
    if not ready:
        pytest.skip(f"tinyasr not set up: {why}")
    with TestClient(__import__("app.api.app", fromlist=["app"]).app) as c:
        with c.websocket_connect("/ws/dictate") as ws:
            ws.send_bytes(b"\x00" * 32000)     # 1s silence
            first = json.loads(ws.receive_text())
            assert first["final"] is False
            ws.send_text(json.dumps({"op": "end"}))
            final = json.loads(ws.receive_text())
            assert final["final"] is True
