#!/usr/bin/env python3
"""End-to-end tests for the cinematic launcher (`agent`).

Run inside the repo:  python3 scripts/agent-launcher-e2e.py

Everything here runs against the REAL repo, REAL supervisor and REAL API —
no mocks. The launcher itself is driven in QA mode (fast animations, recorded
output, bounded dashboard) via M_AGENT_LAUNCHER_* env vars, which change only
speed/observability, never the data.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = str(ROOT / "scripts" / "agent")
PY = sys.executable
VENV_PY = ROOT / ".venv" / "bin" / "python"
if VENV_PY.exists():
    PY = str(VENV_PY)

SHOT_DIR = Path("/tmp/agent-e2e-records")
RESULTS: list[tuple[str, bool, str]] = []
LOCAL_BIN = str(Path.home() / ".local" / "bin")


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'✓' if ok else '✗'} {name}" + (f"  ({detail})" if detail and not ok else ""))


def run_agent(args: list[str], env_extra: dict, timeout: float = 120,
              cwd: str = "/home/user") -> subprocess.CompletedProcess:
    env = {"PATH": f"/usr/local/bin:{LOCAL_BIN}:/usr/bin:/bin",
           "HOME": "/home/user", "TERM": "dumb"}
    env.update(env_extra)
    return subprocess.run([AGENT] + args, env=env, capture_output=True,
                          text=True, timeout=timeout, cwd=cwd)


def qa_env(records: str, dash: float = 4, extra: dict | None = None) -> dict:
    env = {
        "M_AGENT_LAUNCHER_FAST": "1",
        "M_AGENT_LAUNCHER_RECORD": records,
        "M_AGENT_LAUNCHER_NO_BROWSER": "1",
        "M_AGENT_LAUNCHER_DASHBOARD_SECONDS": str(dash),
    }
    if extra:
        env.update(extra)
    return env


def stop_all() -> None:
    """Kill any backend the launcher started in earlier tests (test hygiene)."""
    for name in (ROOT / "data" / "magent.pid",):
        try:
            pid = int(name.read_text().strip() or 0)
            if pid > 1:
                os.kill(pid, signal.SIGKILL)
        except Exception:
            pass
    subprocess.run(["pkill", "-9", "-f", "app.supervise"], capture_output=True)
    subprocess.run(["pkill", "-9", "-f", "uvicorn app.api"], capture_output=True)
    for f in ("data/magent.pid", "data/magent.port", "data/launcher.pid"):
        try:
            (ROOT / f).unlink()
        except Exception:
            pass
    time.sleep(1)


def backend_alive() -> tuple[bool, int, int]:
    try:
        pid = int((ROOT / "data" / "magent.pid").read_text().strip() or 0)
    except Exception:
        pid = 0
    try:
        port = int((ROOT / "data" / "magent.port").read_text().strip() or 0)
    except Exception:
        port = 0
    alive = False
    if pid > 1:
        try:
            os.kill(pid, 0)
            alive = True
        except OSError:
            alive = False
    return alive, pid, port


def main() -> int:
    import shutil
    print("m-agent launcher e2e —", time.strftime("%Y-%m-%d %H:%M:%S"))

    # 0 ── installer (the bridge that makes `agent` resolvable) ---------------
    inst = subprocess.run([str(ROOT / "scripts" / "install-agent.sh")],
                          capture_output=True, text=True, timeout=60,
                          env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                               "HOME": str(Path.home())})
    check("installer exits 0", inst.returncode == 0, inst.stderr[-150:])
    check("installer reports link", "installed:" in inst.stdout)
    check("installer is idempotent (double-run)",
          subprocess.run([str(ROOT / "scripts" / "install-agent.sh")],
                         capture_output=True, timeout=60,
                         env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                              "HOME": str(Path.home())}).returncode == 0)
    env_probe = dict(os.environ)
    env_probe["PATH"] = f"/usr/local/bin:{LOCAL_BIN}:/usr/bin:/bin"
    assert shutil.which("agent", path=env_probe["PATH"]), (
        "global `agent` command not on PATH after installer")
    stop_all()
    SHOT_DIR.mkdir(parents=True, exist_ok=True)

    # 1 ── cold boot ----------------------------------------------------------
    r = run_agent([], qa_env(str(SHOT_DIR / "cold")))
    check("cold boot exits 0", r.returncode == 0, r.stderr[-200:])
    rec = SHOT_DIR / "cold"
    names = {p.name for p in rec.iterdir()}
    needed = {"stage1-logo.svg", "stage3-init.txt", "stage4-deps.txt",
              "stage5-providers.txt", "stage6-engines.txt", "stage7-backend.txt",
              "stage8-health.txt", "stage9-online.svg", "dashboard.txt", "exit.txt"}
    check("all 10 QA records written", needed <= names,
          f"missing {needed - names}")
    full = "\n".join(p.read_text() for p in rec.iterdir()).replace("\xa0", " ")
    check("boot stages 2-8 each reached",
          all(f"STAGE {n}/9" in full for n in range(2, 9)))
    check("M-AGENT ONLINE shown", "M-AGENT ONLINE" in full)
    alive, pid, port = backend_alive()
    check("backend started & alive", alive and pid > 0, f"pid={pid}")
    check("health endpoint answers", port > 0 and _health_ok(port), f"port={port}")
    check("dashboard shows real pid", f"pid {pid}" in (rec / "dashboard.txt").read_text())
    check("dashboard shows real url", f"127.0.0.1:{port}" in (rec / "dashboard.txt").read_text())
    check("exit panel detaches cleanly",
          "LAUNCHER DETACHED" in (rec / "exit.txt").read_text())
    check("no service kill on exit", backend_alive()[0])

    # 2 ── warm boot: adopt, never duplicate ---------------------------------
    r = run_agent([], qa_env(str(SHOT_DIR / "warm")))
    warm_pid = backend_alive()[1]
    check("warm boot exits 0", r.returncode == 0)
    s7 = (SHOT_DIR / "warm" / "stage7-backend.txt").read_text()
    check("warm boot adopts running service", "already active" in s7, s7[-150:])
    check("no duplicate backend (same pid)", warm_pid == pid, f"{pid}→{warm_pid}")
    online9 = (SHOT_DIR / "warm" / "stage9-online.svg").read_text().replace("\xa0", " ").replace("&#160;", " ")
    check("warm boot reports adopted", "supervisor adopted" in online9)

    # 3 ── duplicate launcher prevention --------------------------------------
    env = qa_env(str(SHOT_DIR / "dup"), dash=0)  # dash=0 → runs until killed
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    env["HOME"] = "/home/user"
    first = subprocess.Popen([AGENT], env=env, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, cwd="/home/user")
    time.sleep(6)
    r2 = run_agent(["status"], {})
    # second launcher while first holds the lock
    env2 = qa_env(str(SHOT_DIR / "dup2"))
    t0 = time.time()
    r3 = run_agent([], env2, timeout=60)
    dt = time.time() - t0
    first.send_signal(signal.SIGINT)
    try:
        first.wait(20)
    except Exception:
        first.kill()
    check("second launcher refuses fast", r3.returncode == 0 and dt < 45,
          f"{dt:.1f}s exit={r3.returncode}")
    check("refusal names the running launcher",
          "another launcher" in r3.stdout)

    # 4 ── SIGINT safety: services survive ------------------------------------
    alive_after = backend_alive()[0]
    check("backend survives ctrl+c of launcher", alive_after)

    # 5 ── small screens -------------------------------------------------------
    for w in (44, 56):
        r = run_agent([], qa_env(str(SHOT_DIR / f"w{w}"), extra={"COLUMNS": str(w)}))
        check(f"boot at {w} columns", r.returncode == 0)
    s1 = (SHOT_DIR / "w44" / "stage1-logo.svg").read_text().replace("\xa0", " ").replace("&#160;", " ")
    emblem = ("███╗   ███╗" in s1) and ("███╗   ███╗ █████╗" not in s1)
    check("narrow logo variant (emblem)", emblem)
    d44 = (SHOT_DIR / "w44" / "dashboard.txt").read_text()
    check("compact dashboard stacks services", "core engine" in d44 and "ai provider" in d44)

    # 6 ── status mode ---------------------------------------------------------
    r = run_agent(["status"], {})
    check("agent status online", r.returncode == 0 and "online" in r.stdout)
    check("status shows real pid", f"pid {pid}" in r.stdout)

    # 7 ── path independence ---------------------------------------------------
    r = run_agent(["status"], {}, cwd="/tmp")
    check("works from any cwd", r.returncode == 0)

    # 8 ── offline status ------------------------------------------------------
    stop_all()
    r = run_agent(["status"], {})
    check("agent status offline reads db", r.returncode == 1 and "offline" in r.stdout)

    # 9 ── failure path: ports occupied by silent listeners --------------------
    socks = []
    for p in range(8765, 8806):
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", p)); s.listen(5); socks.append(s)
        except OSError:
            pass
    try:
        r = run_agent([], qa_env(str(SHOT_DIR / "fail"), extra={
            "M_AGENT_LAUNCHER_HEALTH_TIMEOUT": "8"}), timeout=150)
        check("occupied ports → exit 1", r.returncode == 1)
        check("failure names the timeout", "did not become healthy" in r.stdout)
        check("failure leaves services untouched",
              "left untouched" in r.stdout or "boot did not complete" in r.stdout)
        check("no backend spawned on failure", not backend_alive()[0])
    finally:
        for s in socks:
            s.close()
    subprocess.run(["pkill", "-9", "-f", "app.supervise"], capture_output=True)
    for f in ("data/magent.pid", "data/magent.port", "data/launcher.pid"):
        try:
            (ROOT / f).unlink()
        except Exception:
            pass

    # summary -----------------------------------------------------------------
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} checks passed")
    if passed != len(RESULTS):
        for name, ok, detail in RESULTS:
            if not ok:
                print(f"  ✗ {name} {detail}")
        return 1
    return 0


def _health_ok(port: int) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health",
                                    timeout=3) as r:
            return json.loads(r.read()).get("status") == "ok"
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main())
