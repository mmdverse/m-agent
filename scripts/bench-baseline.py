#!/usr/bin/env python3
"""Phase-0 baseline benchmark — numbers before any infrastructure work.

Measures, against a fresh isolated backend (never the live one):
  * cold start: seconds from process spawn until /api/health answers
  * warm p95 for /api/health, /api/conversations, /api/system/resources
  * message-list latency on a conversation seeded with 500 real rows
  * backend RSS after warmup

Writes data/benchmarks/<stamp>.json + prints a short table. Read-only towards
the user's real data dir (its own M_AGENT_DATA_DIR is used).
"""
from __future__ import annotations

import json
import os
import pathlib
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def http(path: str, timeout: float = 5.0) -> tuple[int, bytes]:
    with urllib.request.urlopen("http://127.0.0.1" + path, timeout=timeout) as r:
        return r.status, r.read()


def wait_health(port: int, deadline: float) -> float:
    t0 = time.time()
    while time.time() - t0 < deadline:
        try:
            if http(f":{port}/api/health", 1.0)[0] == 200:
                return time.time() - t0
        except Exception:
            time.sleep(0.05)
    raise RuntimeError("backend never became healthy; log tail:\n"
                       + (data / "uvicorn.log").read_text()[-600:])


def main() -> int:
    data = pathlib.Path(tempfile.mkdtemp(prefix="magent-bench-"))
    env = {**os.environ,
           "M_AGENT_PORT": "0", "M_AGENT_DATA_DIR": str(data / "data"),
           "M_AGENT_WORKSPACE_DIR": str(data / "workspace"),
           "M_AGENT_WORKERS": "0", "M_AGENT_PERSONAL_MODE": "1",
           "PYTHONPATH": str(ROOT / "backend")}
    py = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv/bin/python").exists() else sys.executable
    # pick a free port ourselves so the URL is known
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env["M_AGENT_PORT"] = str(port)

    t_spawn = time.time()
    log = open(data / "uvicorn.log", "w")
    proc = subprocess.Popen([py, "-m", "uvicorn", "app.api.app:app", "--host", "127.0.0.1",
                             "--port", str(port), "--log-level", "warning"],
                            cwd=str(ROOT), env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    results: dict = {"stamp": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        results["cold_start_s"] = round(wait_health(port, 120.0), 2)
        results["rss_mb_after_cold"] = round(
            int(pathlib.Path(f"/proc/{proc.pid}/statm").read_text().split()[1]) * 4096 / 1e6, 1)

        def timed(path: str, n: int = 40) -> dict:
            samples = []
            for _ in range(n):
                t0 = time.perf_counter()
                http(f":{port}{path}")
                samples.append((time.perf_counter() - t0) * 1000)
            samples.sort()
            return {"p50_ms": round(statistics.median(samples), 1),
                    "p95_ms": round(samples[int(len(samples) * 0.95) - 1], 1)}

        results["api_health"] = timed("/api/health")
        results["api_conversations"] = timed("/api/conversations")
        results["api_resources"] = timed("/api/system/resources", 20)

        # seed one conversation with 500 messages through the REAL model layer
        sys.path.insert(0, str(ROOT / "backend"))
        os.environ["M_AGENT_DATA_DIR"] = str(data / "data")
        from app.database.models import Conversation, Message, SessionLocal
        with SessionLocal() as db:
            conv = Conversation(id="benchconv000000", title="bench")
            db.add(conv)
            bulk = []
            for i in range(500):
                bulk.append(Message(id=f"bm{i:06d}", conversation_id=conv.id,
                                    role="user" if i % 2 == 0 else "assistant",
                                    content=("خط شماره " + str(i)) * 12,
                                    created_at=f"2026-01-01T00:00:{i % 60:02d}"))
            db.add_all(bulk)
            db.commit()
        results["messages_500_list"] = timed(f"/api/conversations/{conv.id}/messages", 30)
        results["rss_mb_after_load"] = round(
            int(pathlib.Path(f"/proc/{proc.pid}/statm").read_text().split()[1]) * 4096 / 1e6, 1)
    finally:
        proc.terminate()
        try:
            proc.wait(8)
        except Exception:
            proc.kill()

    out_dir = ROOT / "data" / "benchmarks"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"baseline-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
    print("saved:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
