"""m-agent supervisor — the process that owns the process.

Why this file exists
--------------------
A self-repair can change m-agent's own source, and Python only loads source at import
time. So a repair ends with a restart. But a process cannot bring *itself* back after it
dies — something outside it has to. That "something" used to be a shell script the
operator had to remember to start, which is a design smell: a capability that only works
if a human typed a command is not a capability.

So supervision is now part of the product:

    .venv/bin/python -m app.supervise        # supervised start (what scripts/start.sh runs)

The supervisor
  * starts uvicorn as a child in its own process group and waits for `/api/health`,
  * serves a tiny localhost control API (`/status`, `/restart`) so the child can ask for
    a restart instead of killing itself and hoping,
  * restarts the child after a crash (with backoff),
  * rolls back to `data/last-good-commit` when the child keeps failing to become healthy
    (bounded attempts, no infinite crash loop),
  * records everything in `data/supervisor.json` for the UI/API,
  * exits cleanly on SIGTERM/SIGINT and takes the child with it.

`--child-cmd` exists so the supervisor can be tested against a trivial child; production
always uses uvicorn + `app.api.app:app`.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PID_FILE = ROOT / "data" / "magent.pid"
PORT_FILE = ROOT / "data" / "magent.port"
STATE_FILE = ROOT / "data" / "supervisor.json"
GOOD_FILE = ROOT / "data" / "last-good-commit"
LOG_FILE = ROOT / "data" / "logs" / "server.log"
VENV_PY = ROOT / ".venv" / "bin" / "python"


def _log(msg: str) -> None:
    line = f"[supervise {time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def _free_port(start: int) -> int:
    for port in range(start, start + 60):
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


def _pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_pid() -> int:
    try:
        return int(PID_FILE.read_text().strip() or "0")
    except Exception:
        return 0


class Supervisor:
    def __init__(self, *, host: str = "127.0.0.1", port: int = 0, child: list[str] | None = None,
                 fail_limit: int = 2, backoff: float = 1.0, health_timeout: float = 60.0,
                 control_port: int = 0, takeover: bool = False) -> None:
        self.host = host
        self.port = int(port or os.getenv("M_AGENT_PORT", "8765"))
        self.base = f"http://{self.host}:{self.port}"
        self.child_cmd = child or [str(VENV_PY if VENV_PY.exists() else sys.executable),
                                   "-m", "uvicorn", "app.api.app:app",
                                   "--app-dir", str(ROOT / "backend"),
                                   "--host", self.host, "--port", "{port}"]
        self.fail_limit = int(fail_limit)
        self.backoff = float(backoff)
        self.health_timeout = float(health_timeout)
        self.control_port = int(control_port or 0)
        self.takeover = takeover
        self.proc: subprocess.Popen | None = None
        self.restarts = 0
        self.fails = 0
        self.last_error = ""
        self.started_at = time.time()
        self._stop = threading.Event()
        self._control: ThreadingHTTPServer | None = None

    # ------------------------------------------------------------- health/state
    def healthy(self, timeout: float = 3.0) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base}/api/health", timeout=timeout) as r:
                return r.status == 200
        except Exception:
            return False

    def state(self) -> dict:
        return {"supervised": True, "pid": os.getpid(),
                "child_pid": self.proc.pid if self.proc else 0,
                "port": self.port, "host": self.host,
                "restarts": self.restarts, "fails": self.fails,
                "healthy": self.healthy(1.0), "last_error": self.last_error,
                "started_at": self.started_at, "updated_at": time.time(),
                "last_good_commit": GOOD_FILE.read_text().strip() if GOOD_FILE.exists() else "",
                "control_port": self.control_port}

    def write_state(self) -> None:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(json.dumps(self.state(), indent=2), encoding="utf-8")
        except Exception:
            pass

    def mark_good(self) -> None:
        try:
            rev = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                                 capture_output=True, text=True, timeout=5)
            if rev.returncode == 0 and rev.stdout.strip():
                GOOD_FILE.parent.mkdir(parents=True, exist_ok=True)
                GOOD_FILE.write_text(rev.stdout.strip(), encoding="utf-8")
        except Exception:
            pass

    # ------------------------------------------------------------------ child
    def _spawn(self) -> None:
        cmd = [c.replace("{port}", str(self.port)) for c in self.child_cmd]
        env = {**os.environ, "M_AGENT_SUPERVISED": "1", "M_AGENT_PORT": str(self.port),
               "M_AGENT_CONTROL_PORT": str(self.control_port)}
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        log = LOG_FILE.open("a", encoding="utf-8")
        log.write(f"\n=== supervised start {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        log.flush()
        self.proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=log, stderr=log,
                                     stdin=subprocess.DEVNULL, start_new_session=True)
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(self.proc.pid), encoding="utf-8")
        PORT_FILE.write_text(str(self.port), encoding="utf-8")
        _log(f"child started pid={self.proc.pid} port={self.port}")
        self.write_state()                     # state is readable the moment it exists

    def _wait_healthy(self) -> bool:
        deadline = time.time() + self.health_timeout
        while time.time() < deadline and not self._stop.is_set():
            if self.healthy(2.0):
                return True
            if self.proc and self.proc.poll() is not None:
                return False
            time.sleep(0.4)
        return False

    def _stop_child(self, sig: int = signal.SIGTERM, wait: float = 20.0) -> None:
        if not self.proc or self.proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(self.proc.pid), sig)
        except Exception:
            try:
                self.proc.terminate()
            except Exception:
                pass
        t0 = time.time()
        while time.time() - t0 < wait:
            if self.proc.poll() is not None:
                return
            time.sleep(0.2)
        try:
            os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
        except Exception:
            pass

    def _rollback(self) -> bool:
        """Last resort: boot the last commit that was healthy."""
        if not GOOD_FILE.exists():
            _log("rollback requested but no last-good commit recorded")
            return False
        good = GOOD_FILE.read_text().strip()
        if not good:
            return False
        _log(f"rolling back to last known good commit {good[:10]}")
        try:
            subprocess.run(["git", "-C", str(ROOT), "stash", "push", "-u", "-m",
                            f"supervisor-rollback-{int(time.time())}"],
                           capture_output=True, text=True, timeout=30)
            subprocess.run(["git", "-C", str(ROOT), "checkout", good, "--", "."],
                           capture_output=True, text=True, timeout=60)
            return True
        except Exception as e:
            _log(f"rollback failed: {e}")
            return False

    # ---------------------------------------------------------------- control
    def start_control(self) -> None:
        sup = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def _send(self, code: int, payload: dict) -> None:
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/status"):
                    self._send(200, sup.state())
                elif self.path.startswith("/health"):
                    self._send(200, {"ok": True})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("content-length", "0") or 0)
                raw = self.rfile.read(length).decode() if length else "{}"
                if not self.path.startswith("/restart"):
                    self._send(404, {"error": "not found"})
                    return
                try:
                    reason = (json.loads(raw or "{}") or {}).get("reason", "")
                except Exception:
                    reason = ""
                _log(f"restart requested over the control channel: {reason[:200]}")
                threading.Thread(target=sup.restart_child, args=(reason,), daemon=True).start()
                self._send(202, {"accepted": True, "reason": reason[:200]})

        self._control = ThreadingHTTPServer((self.host, self.control_port), Handler)
        self.control_port = self._control.server_address[1]
        threading.Thread(target=self._control.serve_forever, daemon=True).start()
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        (ROOT / "data" / "control.port").write_text(str(self.control_port), encoding="utf-8")
        self.write_state()
        _log(f"control channel on {self.host}:{self.control_port}")

    def restart_child(self, reason: str = "") -> dict:
        self.restarts += 1
        self.last_error = reason[:400]
        self.write_state()
        _log(f"restarting child (#{self.restarts}): {reason[:160]}")
        self._stop_child()
        self._spawn()
        ok = self._wait_healthy()
        self.fails = 0 if ok else self.fails + 1
        if ok:
            self.mark_good()
            _log("child healthy again")
        else:
            _log("child did not become healthy after restart")
        self.write_state()
        return {"ok": ok, "health": ok, "restarts": self.restarts}

    # ------------------------------------------------------------------- loop
    def run(self) -> int:
        if self.takeover:
            old = _read_pid()
            if old and _pid_alive(old) and old != os.getpid():
                _log(f"takeover: stopping previous instance pid={old}")
                try:
                    os.kill(old, signal.SIGTERM)
                    for _ in range(50):
                        if not _pid_alive(old):
                            break
                        time.sleep(0.2)
                    if _pid_alive(old):
                        os.kill(old, signal.SIGKILL)
                except Exception as e:
                    _log(f"takeover: could not stop pid {old}: {e}")
        if not self.takeover and self.healthy(1.0):
            _log(f"an instance is already healthy on {self.base}; supervising it is not needed")
            return 0
        self.port = int(os.getenv("M_AGENT_PORT") or self.port or _free_port(8765))
        self.base = f"http://{self.host}:{self.port}"
        self.start_control()

        def _shutdown(*_a):
            _log("shutdown signal received")
            self._stop.set()
            self._stop_child(wait=10)
            if self._control:
                self._control.shutdown()
            try:
                STATE_FILE.write_text(json.dumps({**self.state(), "supervised": False,
                                                  "stopped_at": time.time()}), encoding="utf-8")
            except Exception:
                pass
            sys.exit(0)

        try:                       # signals only work in the main thread (tests run it
            signal.signal(signal.SIGTERM, _shutdown)   # in a worker thread)
            signal.signal(signal.SIGINT, _shutdown)
        except ValueError:
            _log("not in the main thread: signal handlers left to the caller")

        while not self._stop.is_set():
            self._spawn()
            ok = self._wait_healthy()
            if ok:
                self.fails = 0
                self.mark_good()
                self.write_state()
                _log(f"healthy on {self.base}")
            else:
                self.fails += 1
                self.last_error = "child did not become healthy"
                self.write_state()
                _log(f"child unhealthy ({self.fails}/{self.fail_limit})")
                if self.fails >= self.fail_limit:
                    if self._rollback():
                        self.fails = 0
                        continue
                    _log("giving up: no last-good commit to roll back to")
                    self._stop_child(wait=5)
                    return 1
            # watch the child until it exits
            while not self._stop.is_set():
                if self.proc is None or self.proc.poll() is not None:
                    code = self.proc.poll() if self.proc else None
                    self.last_error = f"child exited with {code}"
                    _log(f"child exited (code={code})")
                    break
                time.sleep(0.5)
            if self._stop.is_set():
                break
            self.restarts += 1
            self.write_state()
            time.sleep(self.backoff)
        return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="m-agent supervisor")
    ap.add_argument("--host", default=os.getenv("M_AGENT_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("M_AGENT_PORT", "8765")))
    ap.add_argument("--fail-limit", type=int, default=int(os.getenv("M_AGENT_SUPERVISE_FAILS", "2")))
    ap.add_argument("--health-timeout", type=float,
                    default=float(os.getenv("M_AGENT_HEALTH_TIMEOUT", "60")))
    ap.add_argument("--control-port", type=int, default=0)
    ap.add_argument("--child-cmd", default="", help="override the child command (tests)")
    ap.add_argument("--takeover", action="store_true",
                    help="stop a running unsupervised instance first")
    ap.add_argument("--status", action="store_true", help="print the recorded state and exit")
    args = ap.parse_args(argv)

    if args.status:
        print(STATE_FILE.read_text() if STATE_FILE.exists() else "{}")
        return 0

    child = [c for c in args.child_cmd.split() if c] if args.child_cmd else None
    sup = Supervisor(host=args.host, port=args.port, child=child,
                     fail_limit=args.fail_limit, health_timeout=args.health_timeout,
                     control_port=args.control_port, takeover=args.takeover)
    return sup.run()


if __name__ == "__main__":
    raise SystemExit(main())
