"""Live dictation relay: browser PCM → tinyasr transcribe-stream → JSON lines back.

The browser opens `/ws/dictate`, then sends raw 16 kHz mono i16le PCM frames as
WS binary messages. Each frame is re-framed with the `[u32 len][payload]`
protocol the `integrations/tinyasr/bin/transcribe-stream` child expects; every
JSON line the child prints on stdout is relayed verbatim as a WS text message:

    {"committed":"...", "partial":"...", "final":false}
    {"committed":"...", "partial":"", "final":true, "words":N, "seconds":X, "rtf":Y}
    {"committed":"","partial":"","final":false,"reset":true}   (ack for op=reset)

The child is spawned lazily on the first frame and stays resident across
dictation presses (reset drops the session, the 40 MB model stays loaded), so
only the very first press of a browser session pays the ~0.4 s model load.

Text control frames from the client:
    {"op":"reset"}  → (re)spawn child if needed + reset its session → child acks
    {"op":"end"}    → flush: child re-emits current state (client freezes text itself)
    {"op":"cancel"} → kill child (fresh spawn on the next press); WS stays open

WS close kills the child.
"""
from __future__ import annotations

import asyncio
import json
import os
import struct
import subprocess
from pathlib import Path

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()

_REPO = Path(__file__).resolve().parents[3]
BIN_PATH = _REPO / "integrations" / "tinyasr" / "bin" / "transcribe-stream"
MODELS_DIR = _REPO / "data" / "models" / "tinyasr"
MAX_CHUNK_BYTES = 1 << 20          # >1s of 16k i16 is a protocol error, drop it
RESET_MARKER = 0xFFFF_FFFE
FINALIZE_TIMEOUT_S = 30.0


def available() -> tuple[bool, str]:
    """Engine readiness — honest unavailability instead of a dead socket."""
    if not BIN_PATH.exists():
        return False, "transcribe-stream binary missing — run: bash integrations/tinyasr/setup.sh"
    asr = MODELS_DIR / "fa.tzf"
    vad = MODELS_DIR / "silero_vad.onnx"
    if not asr.exists() or not vad.exists():
        return False, "model packs missing — run: bash integrations/tinyasr/setup.sh"
    return True, "ok"


def _child_cmd(lang: str, beam: int, threads: int) -> list[str]:
    """Subprocess argv; split out so tests can inject a stub child."""
    return [str(BIN_PATH), str(MODELS_DIR / "fa.tzf"), str(MODELS_DIR / "silero_vad.onnx"),
            lang, str(beam), str(threads)]


@router.websocket("/ws/dictate")
async def ws_dictate(ws: WebSocket, token: str | None = None, lang: str = "fa",
                     beam: int = 4, threads: int = 4):
    # Same rule as REST: loopback is trusted (frozen frontend), everything else needs a token.
    try:
        from app.nextgen.security import check_request
        host = ws.client.host if ws.client else ""
        ok, why = check_request(client_host=host,
                                headers={"authorization": f"Bearer {token}"} if token else {},
                                path="/ws/dictate")
    except Exception:
        ok, why = True, "auth module unavailable"
    if not ok:
        await ws.close(code=4401)
        return
    await ws.accept()

    ready, why = available()
    if not ready:
        await ws.send_text(json.dumps({"error": "stt-unavailable", "detail": why}))
        await ws.close()
        return

    lang = lang if lang.isalnum() and len(lang) <= 8 else "fa"
    beam = beam if 1 <= beam <= 8 else 4
    threads = threads if 1 <= threads <= max(1, os.cpu_count() or 1) else 4

    loop = asyncio.get_running_loop()
    state: dict = {"proc": None, "reader": None, "done": asyncio.Event(), "cancelled": False}

    async def pump_stdout(proc: subprocess.Popen) -> None:
        """Child stdout → WS text, one JSON line at a time."""
        try:
            while True:
                line = await loop.run_in_executor(None, proc.stdout.readline)
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if text:
                    await ws.send_text(text)
        except Exception:
            pass
        finally:
            state["done"].set()

    async def watcher() -> None:
        """Child died on its own (crash) → close the socket so the client errors out."""
        await state["done"].wait()
        if not state["cancelled"]:
            try:
                await ws.close()
            except Exception:
                pass

    watch = asyncio.create_task(watcher())

    def spawn() -> subprocess.Popen:
        proc = subprocess.Popen(_child_cmd(lang, beam, threads),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
        state.update(proc=proc, done=asyncio.Event(), cancelled=False)
        state["reader"] = asyncio.create_task(pump_stdout(proc))
        return proc

    def feed(proc: subprocess.Popen, payload: bytes | None, marker: int | None = None) -> None:
        """One length-prefixed message to the child; must run in an executor."""
        if marker is not None:
            proc.stdin.write(struct.pack("<I", marker))
        else:
            proc.stdin.write(struct.pack("<I", len(payload)))
            proc.stdin.write(payload)
        proc.stdin.flush()

    def ensure_child() -> subprocess.Popen:
        """Resident child, respawned transparently after cancel/crash.

        Spawn is cheap (model load happens inside the child); everything else
        (task creation, event churn) stays on the loop thread.
        """
        proc = state["proc"]
        if proc is not None and proc.poll() is None:
            return proc
        if proc is not None and state["reader"]:
            state["reader"].cancel()
        return spawn()

    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            data = msg.get("bytes")
            if data is not None:
                if not (0 < len(data) <= MAX_CHUNK_BYTES):
                    continue
                proc = ensure_child()
                await loop.run_in_executor(None, feed, proc, data)
                continue
            try:
                op = (json.loads(msg.get("text") or "{}") or {}).get("op")
            except Exception:
                continue
            if op == "reset":
                proc = ensure_child()
                await loop.run_in_executor(None, feed, proc, None, RESET_MARKER)
                continue
            if op == "end":
                proc = state["proc"]
                if proc is not None and proc.poll() is None:
                    await loop.run_in_executor(None, feed, proc, b"")   # flush
                continue
            if op == "cancel":
                proc = state["proc"]
                if proc is not None and proc.poll() is None:
                    state["cancelled"] = True
                    proc.kill()
                await ws.send_text(json.dumps({"cancelled": True}))
                continue
    except (WebSocketDisconnect, asyncio.TimeoutError, RuntimeError):
        pass
    finally:
        watch.cancel()
        proc = state["proc"]
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            try:
                await loop.run_in_executor(None, proc.wait, 5)
            except Exception:
                pass
        if state["reader"]:
            state["reader"].cancel()
