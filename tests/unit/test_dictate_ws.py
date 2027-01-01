"""/ws/dictate relay tests: framing, live JSON relay, resident-session ops, honest unavailability.

Runs against a stub child (a python one-liner mimicking transcribe-stream's
[u32 len][pcm] → one JSON line protocol, including the 0xFFFFFFFE reset marker)
so the suite never needs the real engine; a separate skip-if-missing test
drives the real binary when setup.sh has been run.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

RESET = 0xFFFF_FFFE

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
    if n == 0xFFFFFFFE:
        emit({"reset": True}); continue
    if n == 0:
        emit({}); continue
    if n == 9999: sys.exit(3)              # simulate a child crash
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


def test_relay_live_lines_and_final(client):
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_text(json.dumps({"op": "reset"}))
        ack = json.loads(ws.receive_text())
        assert ack["reset"] is True and ack["final"] is False
        ws.send_bytes(b"\x00" * 6400)          # 200ms of silence
        first = json.loads(ws.receive_text())
        assert first["partial"] == "s" * 2 and first["final"] is False
        ws.send_bytes(b"\x01" * 9600)          # 300ms
        second = json.loads(ws.receive_text())
        assert second["partial"] == "s" * 3


def test_reset_gives_fresh_session(client):
    """After reset the child acks and keeps serving — the resident-press model."""
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_text(json.dumps({"op": "reset"}))
        assert json.loads(ws.receive_text())["reset"] is True
        ws.send_bytes(b"\x00" * 6400)
        assert json.loads(ws.receive_text())["partial"] == "s" * 2
        ws.send_text(json.dumps({"op": "reset"}))
        assert json.loads(ws.receive_text())["reset"] is True
        ws.send_bytes(b"\x01" * 9600)
        # fresh session: the counter restarts (9600 bytes → 'sss', no accumulation)
        assert json.loads(ws.receive_text())["partial"] == "s" * 3


def test_end_op_is_a_flush_and_keeps_child(client):
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_text(json.dumps({"op": "reset"}))
        json.loads(ws.receive_text())
        ws.send_bytes(b"\x00" * 6400)
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"op": "end"}))
        flushed = json.loads(ws.receive_text())
        assert flushed["final"] is False       # state re-emit, child stays alive
        ws.send_bytes(b"\x02" * 6400)
        assert json.loads(ws.receive_text())["partial"] == "s" * 2


def test_cancel_kills_child_but_connection_survives(client):
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_text(json.dumps({"op": "reset"}))
        json.loads(ws.receive_text())
        ws.send_bytes(b"\x00" * 3200)
        json.loads(ws.receive_text())
        ws.send_text(json.dumps({"op": "cancel"}))
        assert json.loads(ws.receive_text()) == {"cancelled": True}
        # next press: transparent respawn, no reconnect needed
        ws.send_text(json.dumps({"op": "reset"}))
        assert json.loads(ws.receive_text())["reset"] is True
        ws.send_bytes(b"\x03" * 3200)
        assert json.loads(ws.receive_text())["partial"] == "s" * 1


def test_garbage_frames_ignored(client):
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_text("not json")               # ignored
        ws.send_bytes(b"")                     # empty: ignored
        ws.send_bytes(b"\xff" * (1 << 21))     # oversized: ignored
        ws.send_text(json.dumps({"op": "reset"}))
        assert json.loads(ws.receive_text())["reset"] is True


def test_child_crash_closes_socket(client):
    with client.websocket_connect("/ws/dictate") as ws:
        ws.send_text(json.dumps({"op": "reset"}))
        json.loads(ws.receive_text())
        ws.send_bytes(b"\x00" * 9999)          # stub exits(3) on this size
        with pytest.raises(Exception):
            for _ in range(10):
                ws.receive_text(timeout=5)


def test_unavailable_is_honest(monkeypatch):
    from app.api.app import app
    from app.multimodal import dictate
    monkeypatch.setattr(dictate, "available", lambda: (False, "models missing"))
    with TestClient(app) as c:
        with c.websocket_connect("/ws/dictate") as ws:
            err = json.loads(ws.receive_text())
        assert err["error"] == "stt-unavailable" and "missing" in err["detail"]


def test_real_engine_smoke():
    """Real transcribe-stream, real fa models: reset ack + silence feed + flush."""
    from app.multimodal import dictate
    ready, why = dictate.available()
    if not ready:
        pytest.skip(f"tinyasr not set up: {why}")
    with TestClient(__import__("app.api.app", fromlist=["app"]).app) as c:
        with c.websocket_connect("/ws/dictate") as ws:
            ws.send_text(json.dumps({"op": "reset"}))
            t0 = __import__("time").time()
            ack = json.loads(ws.receive_text())
            assert ack["reset"] is True
            ws.send_bytes(b"\x00" * 32000)     # 1s silence
            line = json.loads(ws.receive_text())
            assert line["final"] is False and "reset" not in line
            ws.send_text(json.dumps({"op": "end"}))
            flushed = json.loads(ws.receive_text())
            assert flushed["final"] is False
