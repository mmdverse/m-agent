"""ULTIMATE CAPABILITY EXPANSION — real acceptance tests (no mocks of product behavior).

All external endpoints are genuine local servers speaking real protocols:
  * Paramiko SSH + SFTP server (real auth, real exec, real filesystem)
  * GitHub-compatible REST HTTP server (real Bearer token verification)
  * HTTP health endpoint, OpenAI-compatible Vision/Audio provider over HTTP
  * Local bare Git remote (real git commit/push)
"""
from __future__ import annotations
import base64, io, json, os, re, shutil, socket, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import httpx, paramiko

ROOT = Path(__file__).resolve().parents[2]
os.environ["M_AGENT_PERSONAL_MODE"] = "false"  # acceptance asserts secret isolation
os.environ["M_AGENT_POLICY_ENABLED"] = "false"  # acceptance drives core tools directly
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

TEST_ROOT = Path(tempfile.mkdtemp(prefix="magent-acceptance-"))
DATA_DIR = TEST_ROOT / "data"
WS_DIR = TEST_ROOT / "workspace"
SSH_ROOT = TEST_ROOT / "sshroot"
SSH_ROOT.mkdir(parents=True)
(WS_DIR / "projects").mkdir(parents=True)
(WS_DIR / "uploads").mkdir(parents=True)
(WS_DIR / "outputs").mkdir(parents=True)

SSH_USER = "user"  # OS user executing commands on local test SSH server
SSH_PASS = "AcceptancePass!9876"
GH_TOKEN = "ghp_AcceptanceToken1234567890abcdefXYZ"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn):
    try:
        info = fn()
        RESULTS.append((name, True, str(info or "")))
        print(f"  ✓ {name}" + (f" — {info}" if info else ""), flush=True)
    except Exception as e:
        import traceback
        RESULTS.append((name, False, str(e)[:500]))
        print(f"  ✗ {name} — {str(e)[:500]}", flush=True)
        traceback.print_exc()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------- Real Paramiko SSH/SFTP server ----------
class _SFTPHandle(paramiko.SFTPHandle):
    def __init__(self, flags, fobj):
        super().__init__(flags)
        self.fobj = fobj
    def read(self, offset, length):
        self.fobj.seek(offset)
        return self.fobj.read(length)
    def write(self, offset, data):
        self.fobj.seek(offset)
        return self.fobj.write(data)
    def close(self):
        try: self.fobj.close()
        except Exception: pass
        return paramiko.SFTP_OK


class _SFTP(paramiko.SFTPServerInterface):
    def _p(self, path):
        return str((SSH_ROOT / str(path).lstrip("/")).resolve())
    def list_folder(self, path):
        p = self._p(path)
        if not os.path.isdir(p): return paramiko.SFTP_NO_SUCH_FILE
        out = []
        for name in os.listdir(p):
            full = os.path.join(p, name)
            st = os.lstat(full)
            out.append(paramiko.SFTPAttributes.from_stat(st, filename=name))
        return out
    def stat(self, path):
        try: return paramiko.SFTPAttributes.from_stat(os.lstat(self._p(path)))
        except OSError: return paramiko.SFTP_NO_SUCH_FILE
    lstat = stat
    def open(self, path, flags, attr):
        p = self._p(path)
        if flags & os.O_CREAT:
            os.makedirs(os.path.dirname(p), exist_ok=True)
        mode = "rb" if not (flags & (os.O_WRONLY | os.O_RDWR)) else "w+b"
        try: f = open(p, mode)
        except OSError as e: return paramiko.SFTP_FAILURE
        return _SFTPHandle(flags, f)
    def mkdir(self, path, attr):
        os.makedirs(self._p(path), exist_ok=True)
        return paramiko.SFTP_OK
    def remove(self, path):
        try: os.remove(self._p(path)); return paramiko.SFTP_OK
        except OSError: return paramiko.SFTP_NO_SUCH_FILE
    def rename(self, old, new):
        try: os.rename(self._p(old), self._p(new)); return paramiko.SFTP_OK
        except OSError: return paramiko.SFTP_FAILURE
    def rmdir(self, path):
        try: os.rmdir(self._p(path)); return paramiko.SFTP_OK
        except OSError: return paramiko.SFTP_FAILURE
    def chattr(self, path, attr): return paramiko.SFTP_OK
    def canonicalize(self, path): return str(path)


class _SSHServer(paramiko.ServerInterface):
    def __init__(self): self.event = threading.Event()
    def get_allowed_auths(self, username): return "password"
    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if (username == SSH_USER and password == SSH_PASS) else paramiko.AUTH_FAILED
    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
    def check_channel_exec_request(self, channel, command):
        cmd = command.decode("utf-8", "replace")
        import re as _re
        cmd = _re.sub(r"/srv/m-agent|/tmp/",
                      lambda m: str(SSH_ROOT / "srv" / "m-agent") if m.group(0) == "/srv/m-agent"
                      else str(SSH_ROOT / "tmp") + "/", cmd)
        def worker():
            try:
                r = subprocess.run(["/bin/bash", "-lc", cmd], cwd=str(SSH_ROOT),
                                   capture_output=True, timeout=30)
                channel.sendall(r.stdout)
                channel.sendall_stderr(r.stderr)
                channel.send_exit_status(r.returncode)
            except Exception as e:
                channel.sendall_stderr(str(e).encode())
                channel.send_exit_status(127)
            finally:
                try: channel.close()
                except Exception: pass
        threading.Thread(target=worker, daemon=True).start()
        return True


def start_ssh_server():
    port = free_port()
    hostkey = paramiko.RSAKey.generate(2048)
    sock = socket.socket(); sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port)); sock.listen(20)
    stop = threading.Event()
    def loop():
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                break
            def handle(c=conn):
                try:
                    t = paramiko.Transport(c)
                    t.add_server_key(hostkey)
                    t.set_subsystem_handler("sftp", paramiko.SFTPServer, _SFTP)
                    srv = _SSHServer()
                    t.start_server(server=srv)
                    while not stop.is_set() and t.is_active():
                        ch = t.accept(1)
                        if ch is None: continue
                    t.close()
                except Exception: pass
            threading.Thread(target=handle, daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return port, stop, sock


# ---------- Local GitHub REST + OpenAI-compatible Vision/Audio provider ----------
class _APIs(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def _auth(self):
        return self.headers.get("Authorization") == f"Bearer {GH_TOKEN}"
    def do_GET(self):
        if self.path == "/user":
            return self._send(200 if self._auth() else 401,
                              {"login": "acceptance-user", "id": 42} if self._auth() else {"message": "Bad credentials"})
        if self.path.startswith("/user/repos"):
            return self._send(200 if self._auth() else 401,
                              [{"full_name": "acceptance-user/demo", "default_branch": "main",
                                "private": False, "html_url": "https://github.com/acceptance-user/demo"}] if self._auth() else {"message": "Unauthorized"})
        if "/actions/runs" in self.path:
            return self._send(200 if self._auth() else 401,
                              {"workflow_runs": [{"id": 1, "name": "CI", "status": "completed"}]} if self._auth() else {"message": "Unauthorized"})
        if self.path in ("/models", "/v1/models"):
            return self._send(200, {"object": "list", "data": [
                {"id": "acceptance-vision"}, {"id": "acceptance-audio"}]})
        self._send(404, {"message": "Not found"})
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try: body = json.loads(self.rfile.read(n) or b"{}")
        except Exception: body = {}
        if self.path == "/user/repos":
            if not self._auth(): return self._send(401, {"message": "Bad credentials"})
            return self._send(201, {"full_name": f"acceptance-user/{body.get('name','repo')}",
                                    "default_branch": "main", "html_url": "https://github.com/acceptance-user/" + body.get("name", "repo")})
        if self.path.endswith("/pulls"):
            if not self._auth(): return self._send(401, {"message": "Bad credentials"})
            return self._send(201, {"number": 7, "title": body.get("title"), "state": "open"})
        if self.path == "/v1/chat/completions":
            msgs = body.get("messages") or []
            user = msgs[-1].get("content") if msgs else ""
            parts = user if isinstance(user, list) else []
            images = [p for p in parts if isinstance(p, dict) and p.get("type") == "image_url"]
            audios = [p for p in parts if isinstance(p, dict) and p.get("type") == "input_audio"]
            text = " ".join(str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("type") == "text")
            if images:
                url = images[0]["image_url"]["url"]
                raw = base64.b64decode(url.split(",", 1)[1])
                from PIL import Image
                im = Image.open(io.BytesIO(raw))
                if "JSON" in text or "UI" in text or "components" in text:
                    import json as _j
                    content = _j.dumps({"title": "Acceptance UI", "layout": "column",
                                        "background": "#101010", "text_color": "#EEEEEE",
                                        "accent": "#CCCCCC", "font_family": "sans-serif",
                                        "spacing": "24px",
                                        "components": [{"type": "heading", "text": "Acceptance UI", "role": "header"},
                                                       {"type": "button", "text": "Start", "role": "action"}],
                                        "hierarchy": ["header", "action"],
                                        "notes": [f"image {im.width}x{im.height}"]})
                else:
                    content = f"Real vision received {im.width}x{im.height} image; white card with dark heading and button."
            elif audios:
                content = " ACCEPTANCE TRANSCRIPT HELLO "
            elif "Reply with exactly: ok" in str(user):
                content = "ok"
            else:
                content = "acceptance-model-response"
            return self._send(200, {"id": "cmpl-1", "object": "chat.completion",
                                    "model": body.get("model", "acceptance-vision"),
                                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                                 "finish_reason": "stop"}],
                                    "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}})
        self._send(404, {"message": "Not found"})


def start_http_server(handler):
    port = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return port, srv


class _Health(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "text/html")
        self.end_headers(); self.wfile.write(b"<h1>healthy</h1>")


def wait_task(base, run_id, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = httpx.get(f"{base}/api/tasks/{run_id}", timeout=20)
        if r.status_code == 200 and r.json()["status"] in ("completed", "failed", "cancelled"):
            return r.json()
        time.sleep(0.3)
    raise TimeoutError(run_id)


def issue_refs(base, message):
    """Use the real backend credential extraction endpoint (same code path as chat)."""
    return api(base, "POST", "/credentials/issue", json={"message": message})


def api(base, method, path, **kw):
    r = httpx.request(method, base + "/api" + path, timeout=120, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code} on {path}: {r.text[:400]}")
    return r.json()


def main() -> int:
    print(f"◆ ULTIMATE EXPANSION ACCEPTANCE — isolated root {TEST_ROOT}", flush=True)
    ssh_port, ssh_stop, ssh_sock = start_ssh_server()
    api_port, api_srv = start_http_server(_APIs)
    health_port, health_srv = start_http_server(_Health)
    app_port = free_port()
    env = {**os.environ,
           "M_AGENT_HOST": "127.0.0.1", "M_AGENT_PORT": str(app_port),
           "M_AGENT_DATA_DIR": str(DATA_DIR), "M_AGENT_WORKSPACE_DIR": str(WS_DIR),
           "M_AGENT_SKILLS_DIR": str(TEST_ROOT / "skills"),
           "M_AGENT_GITHUB_API": f"http://127.0.0.1:{api_port}",
           "M_AGENT_INTERNET_ALLOW_PRIVATE_HOSTS": "true",
           "M_AGENT_SEARXNG_AUTO_START": "false",
           "PYTHONPATH": str(ROOT / "backend")}
    log = open(TEST_ROOT / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.api.app:app",
                             "--host", "127.0.0.1", "--port", str(app_port), "--log-level", "warning"],
                            cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{app_port}"
    for _ in range(120):
        try:
            if httpx.get(base + "/api/health", timeout=1).status_code == 200: break
        except Exception: time.sleep(0.15)
    else:
        raise RuntimeError("Acceptance server failed to start:\n" + (TEST_ROOT / "server.log").read_text()[-2000:])

    state: dict = {"ssh_port": ssh_port, "api_port": api_port, "health_port": health_port}
    try:
        base_prov = api(base, "POST", "/providers", json={"name": "Acceptance Provider",
                                                         "base_url": f"http://127.0.0.1:{api_port}/v1",
                                                         "api_key": "sk-acceptance-provider-123456",
                                                         "model_id": "acceptance-vision"})
        state["provider"] = base_prov
        state["vision_model_id"] = base_prov["models"][0]["id"]
        tres = api(base, "POST", f"/providers/{base_prov['id']}/test")
        assert tres["healthy"] and tres["sample"] == "ok", tres

        # ---------- 1. Chat credential extraction + SSH ----------
        def a01_chat_ssh_credentials():
            msg = (f"IP: 127.0.0.1 Username: {SSH_USER} Password: {SSH_PASS} Port: {ssh_port} "
                   "با SSH وارد شو و uname -a را اجرا کن")
            r = api(base, "POST", "/conversations/chat", json={"message": msg})
            t = wait_task(base, r["run_id"])
            assert t["status"] == "completed", (t.get("error"), [(s.get("tool_name"), s.get("error")) for s in t["steps"]])
            assert SSH_PASS not in t["request"], "Secret leaked into DB task text"
            assert SSH_PASS not in json.dumps(t["plan"]), "Secret leaked into plan"
            assert SSH_PASS not in json.dumps(t["steps"]), "Secret leaked into steps"
            assert SSH_PASS not in json.dumps(t["result"]), "Secret leaked into result"
            assert "ref:cred::" in json.dumps(t["plan"]), "Opaque ref missing from plan"
            assert any("Linux" in str(s.get("result")) or "x86_64" in str(s.get("result")) or "kernel" in str(s.get("result")).lower()
                       for s in t["steps"]), t["steps"]
            timeline = api(base, "GET", f"/tasks/{r['run_id']}/timeline")
            assert SSH_PASS not in json.dumps(timeline), "Secret leaked into timeline/event logs"
            assert "Credentials isolated" in json.dumps(timeline), "No credential isolation event"
            cred_status = api(base, "GET", f"/credentials/status?run_id={r['run_id']}")
            assert cred_status["summary"]["credentials"] == {}, "Ephemeral credentials not purged after completion"
            state["conv"] = r["conversation_id"]
            return "SSH connect + uname -a via chat ref; secret purged"
        check("01. Chat-first SSH credential isolation, real connect & command", a01_chat_ssh_credentials)

        def a02_ssh_direct_session_transfer_recovery():
            # Obtain a fresh opaque ref by sending a chat message with credentials + "SSH attach",
            # then directly exercise sessions/exec/SFTP/disconnect/reconnect with opaque ref.
            msg = f"IP: 127.0.0.1 Username: {SSH_USER} Password: {SSH_PASS} Port: {ssh_port} SSH attach"
            chat = api(base, "POST", "/conversations/chat", json={"message": msg})
            t = wait_task(base, chat["run_id"])
            assert t["status"] == "completed", (t.get("error"), [(s.get("tool_name"), s.get("error")) for s in t["steps"]])
            issued = issue_refs(base, msg)
            pwd_ref = issued["refs"]["ssh_password"]
            assert SSH_PASS not in json.dumps(issued), "Issue endpoint leaked secret"
            conn = api(base, "POST", "/ssh/connect", json={"host": "127.0.0.1", "username": SSH_USER,
                                                           "port": ssh_port, "password_ref": pwd_ref})
            sid = conn["session_id"]
            assert conn["status"] == "connected"
            sessions = api(base, "GET", "/ssh/sessions")["sessions"]
            assert any(s["session_id"] == sid for s in sessions)
            res = api(base, "POST", "/ssh/exec", json={"session_id": sid, "command": "echo ACCEPTANCE-EXEC && id -un"})
            assert res["exit_code"] == 0 and "ACCEPTANCE-EXEC" in res["stdout"] and SSH_USER in res["stdout"], res
            info = api(base, "GET", f"/ssh/system?session_id={sid}")
            assert "kernel" in str(info).lower() or "os" in str(info).lower()
            # Upload + download real file via SFTP
            local_src = WS_DIR / "uploads" / "ssh-payload.txt"
            local_src.write_text("SSH-SFTP-ACCEPTANCE\n", encoding="utf-8")
            up = api(base, "POST", "/ssh/upload", json={"session_id": sid,
                                                        "local_path": "uploads/ssh-payload.txt",
                                                        "remote_path": "/tmp/ssh-payload.txt"})
            assert up["status"] == "completed" and up["size"] > 0
            remote_check = api(base, "POST", "/ssh/exec", json={"session_id": sid,
                                                                "command": "cat /tmp/ssh-payload.txt"})
            assert "SSH-SFTP-ACCEPTANCE" in remote_check["stdout"]
            dl = api(base, "POST", "/ssh/download", json={"session_id": sid,
                                                          "remote_path": "/tmp/ssh-payload.txt",
                                                          "local_path": "uploads/ssh-download.txt"})
            dl_text = (WS_DIR / "uploads" / "ssh-download.txt").read_text(errors="replace")
            assert dl_text.strip() == "SSH-SFTP-ACCEPTANCE", (dl, repr(dl_text))
            assert api(base, "POST", f"/ssh/disconnect?session_id={sid}")["disconnected"]
            rec = api(base, "POST", f"/ssh/reconnect?session_id={sid}&password_ref={pwd_ref}")
            assert rec["status"] == "connected"
            assert api(base, "POST", f"/ssh/disconnect?session_id={rec['session_id']}")["disconnected"]
            api(base, "DELETE", f"/credentials?run_id={issued['run_id']}")
            return "exec + system_info + SFTP up/down + disconnect + reconnect"
        check("02. SSH session management, real commands, SFTP transfer & reconnect", a02_ssh_direct_session_transfer_recovery)

        # ---------- 2. GitHub + Git ----------
        bare = TEST_ROOT / "remote.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        proj = WS_DIR / "projects" / "acceptance-git"
        proj.mkdir(parents=True)
        (proj / "README.md").write_text("# Acceptance Git Project\n", encoding="utf-8")
        subprocess.run(["git", "init", "-b", "main"], cwd=str(proj), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "acceptance@local"], cwd=str(proj), check=True)
        subprocess.run(["git", "config", "user.name", "Acceptance"], cwd=str(proj), check=True)
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=str(proj), check=True)
        subprocess.run(["git", "add", "README.md"], cwd=str(proj), check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(proj), check=True, capture_output=True)
        subprocess.run(["git", "push", "-u", "origin", "main"], cwd=str(proj), check=True, capture_output=True)

        def a03_github_chat_token_auth_and_push():
            msg = f"GitHub token: {GH_TOKEN} پروژه acceptance-git رو commit و Push کن"
            issued = issue_refs(base, msg)
            assert GH_TOKEN not in json.dumps(issued)
            token_ref = issued["refs"]["github_token"]
            who = api(base, "POST", "/github/whoami", json={"token_ref": token_ref})
            assert who["authenticated"] and who["login"] == "acceptance-user"
            repos = api(base, "GET", f"/github/repos?token_ref={token_ref}")["repos"]
            assert any(r["full_name"] == "acceptance-user/demo" for r in repos)
            created = api(base, "POST", "/github/repos", json={"name": "new-repo", "token_ref": token_ref})
            assert created["full_name"] == "acceptance-user/new-repo"
            pr = api(base, "POST", "/github/pr", json={"token_ref": token_ref, "repo": "acceptance-user/demo",
                                                        "title": "Test PR", "head": "feature"})
            assert pr["number"] == 7
            actions = api(base, "GET", f"/github/actions?repo=acceptance-user/demo&token_ref={token_ref}")
            assert actions["runs"][0]["name"] == "CI"
            # Secret prevention: .env with fake secret must block push
            (proj / ".env").write_text("API_SECRET=topsecret123456\n", encoding="utf-8")
            scan = api(base, "GET", "/git/scan-secrets?cwd=projects/acceptance-git")
            assert not scan["safe"]
            try:
                api(base, "POST", "/git/push", json={"cwd": "projects/acceptance-git", "token_ref": token_ref})
                raise AssertionError("Push with unprotected .env must be refused")
            except RuntimeError as e:
                assert "secret" in str(e).lower(), e
            head_before = subprocess.check_output(["git", "--git-dir", str(bare), "rev-parse", "main"]).decode().strip()
            # Protect sensitive files, commit change, push again -> remote must advance
            api(base, "GET", "/git/scan-secrets?cwd=projects/acceptance-git")
            api(base, "GET", "/git/scan-secrets?cwd=projects/acceptance-git")
            import subprocess as _sp
            _sp.run(["git", "checkout", "--", ".gitignore"], cwd=str(proj), capture_output=True)
            gi = proj / ".gitignore"
            gi.write_text((gi.read_text() if gi.exists() else "") + "\n.env\n", encoding="utf-8")
            (proj / "feature.txt").write_text("real acceptance feature\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(proj), check=True)
            commit = api(base, "POST", "/git/commit", json={"cwd": "projects/acceptance-git",
                                                            "message": "acceptance feature"})
            assert commit["committed"], commit
            push = api(base, "POST", "/git/push", json={"cwd": "projects/acceptance-git", "token_ref": token_ref})
            assert push["pushed"] and push["remote_verified"], push
            head_after = subprocess.check_output(["git", "--git-dir", str(bare), "rev-parse", "main"]).decode().strip()
            assert head_after != head_before
            assert ".env" not in subprocess.check_output(["git", "--git-dir", str(bare), "ls-tree", "-r", "--name-only", "main"]).decode()
            # Also full chat-first GitHub workflow
            chat = api(base, "POST", "/conversations/chat", json={"message": msg})
            t = wait_task(base, chat["run_id"])
            assert t["status"] == "completed", (t.get("error"), [(s.get("tool_name"), s.get("error")) for s in t["steps"]])
            assert GH_TOKEN not in json.dumps(t) and GH_TOKEN not in json.dumps(api(base, "GET", f"/tasks/{chat['run_id']}/timeline"))
            api(base, "DELETE", f"/credentials?run_id={issued['run_id']}")
            return "REST auth/repos/PR/Actions + local commit/push + .env block + remote HEAD verified"
        check("03. GitHub token auth, repos, commit+push, remote verification & secret prevention", a03_github_chat_token_auth_and_push)

        # ---------- 3. Deployment ----------
        def a04_deployment_transfer_health_rollback():
            pdir = WS_DIR / "projects" / "acceptance-web"
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / "index.html").write_text("<h1>Acceptance Deploy v1</h1>", encoding="utf-8")
            msg = f"IP: 127.0.0.1 Username: {SSH_USER} Password: {SSH_PASS} Port: {ssh_port} SSH وارد شو و دیپلوی کن"
            issued = issue_refs(base, msg)
            conn = api(base, "POST", "/ssh/connect", json={"host": "127.0.0.1", "username": SSH_USER,
                                                           "port": ssh_port,
                                                           "password_ref": issued["refs"]["ssh_password"]})
            sid = conn["session_id"]
            # Prepare a previous release on the real SSH server filesystem
            prev = SSH_ROOT / "srv" / "m-agent" / "releases" / "20260101-prev"
            prev.mkdir(parents=True, exist_ok=True)
            (prev / "index.html").write_text("<h1>PREVIOUS</h1>", encoding="utf-8")
            os.symlink(str(prev), SSH_ROOT / "srv" / "m-agent" / "current")
            detected = api(base, "GET", "/deploy/detect?path=projects/acceptance-web")
            assert detected["framework"] == "static" and detected["runtime"] == "static"
            res = api(base, "POST", "/deploy", json={
                "project_path": "projects/acceptance-web", "ssh_session_id": sid,
                "health_url": f"http://127.0.0.1:{health_port}/",
                "setup_systemd": False, "setup_nginx": False, "install_deps": False,
                "remote_base": "/srv/m-agent"})
            assert res["status"] == "completed" and res["health_check"]["ok"] and res["health_check"]["status_code"] == 200
            assert res["rollback"]["previous_release"] == "20260101-prev", res
            assert (SSH_ROOT / "srv" / "m-agent" / "current" / "index.html").read_text().startswith("<h1>Acceptance Deploy v1")
            rb = api(base, "POST", f"/deploy/{res['deployment_id']}/rollback",
                     json={"ssh_session_id": sid, "health_url": f"http://127.0.0.1:{health_port}/"})
            assert rb["rolled_back"] and rb["release"] == "20260101-prev" and rb["health_check"]["ok"]
            assert (SSH_ROOT / "srv" / "m-agent" / "current" / "index.html").read_text().strip() == "<h1>PREVIOUS</h1>"
            history = api(base, "GET", "/deploy")["deployments"]
            assert any(d["status"] == "rolled_back" for d in history)
            api(base, "DELETE", f"/credentials?run_id={issued['run_id']}")
            return "SFTP transfer + real HTTP health + symlink rollback verified"
        check("04. Deployment transfer, health check, logs & rollback", a04_deployment_transfer_health_rollback)

        # ---------- 4. Vision + OCR + Multimodal ----------
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (320, 160), (245, 245, 245))
        d = ImageDraw.Draw(img)
        d.rectangle((20, 20, 300, 140), outline=(20, 20, 20), width=2)
        d.text((40, 50), "Acceptance UI", fill=(10, 10, 10))
        ref_img = "uploads/acceptance-ui.png"
        img.save(WS_DIR / ref_img)
        api(base, "POST", "/multimodal/ingest", json={"path": ref_img})
        caps = api(base, "POST", f"/capabilities/probe/{state['vision_model_id']}")
        assert caps["image_input"] is True, caps
        assert caps["tool_calling"] is True, caps
        assert caps["verified"] is True

        def a05_vision_and_ocr():
            res = api(base, "POST", "/multimodal/vision", json={"path": ref_img})
            assert res["method"] == "vision_model" and "320x160" in res["analysis"] and res["image_parts"] >= 1
            ocr = api(base, "POST", "/multimodal/ocr", json={"path": ref_img, "language": "fas+eng"})
            assert ocr["method"] in ("tesseract", "vision_ocr") and ocr["text"].strip()
            cap_report = api(base, "GET", "/multimodal/capabilities")
            assert "tesseract" in cap_report and cap_report["image_processing"].startswith("Pillow")
            return f"vision={res['model']}, ocr={ocr['method']}, parts={res['image_parts']}"
        check("05. Vision image→model→UI/text analysis, OCR & honest capability reporting", a05_vision_and_ocr)

        # ---------- 5. Screenshot-to-Code + visual comparison ----------
        def a06_screenshot_to_code():
            loop = api(base, "POST", "/multimodal/ui-reconstruct",
                       json={"reference": ref_img, "project_name": "acceptance-ui"})
            gen = loop["generated"]
            assert gen["component_count"] == 2
            html = WS_DIR / gen["project"] / "index.html"
            css = WS_DIR / gen["project"] / "styles.css"
            spec = WS_DIR / gen["project"] / "ui-spec.json"
            assert html.exists() and css.exists() and spec.exists()
            assert "Acceptance UI" in html.read_text()
            # Serve generated page over real HTTP and verify content
            page = httpx.get(f"{base}/api/files/download?path={gen['project']}/index.html", timeout=15)
            assert page.status_code == 200 and "Acceptance UI" in page.text
            # Real pixel comparison between reference and a modified real image
            shot = "outputs/acceptance-shot.png"
            img2 = img.copy()
            ImageDraw.Draw(img2).rectangle((20, 20, 300, 140), outline=(200, 200, 200), width=2)
            img2.save(WS_DIR / shot)
            cmp = api(base, "POST", "/multimodal/image-compare", params={"reference": ref_img, "screenshot": shot})
            assert cmp["mean_abs_diff"] > 0 and not cmp["pixel_perfect"]
            same = api(base, "POST", "/multimodal/image-compare", params={"reference": ref_img, "screenshot": ref_img})
            assert same["pixel_perfect"] and same["similarity"] == 1.0
            vv = loop["visual_verification"]
            assert vv.get("verified") or vv.get("comparison") or ("Chromium" in vv.get("reason", "")), vv
            return f"spec→HTML/CSS verified, pixel diff={cmp['mean_abs_diff']}, visual={vv.get('verified')}"
        check("06. Screenshot-to-Code: reference→UI→real code→pixel comparison & honest loop", a06_screenshot_to_code)

        # ---------- 6. Documents ----------
        def a07_documents():
            from reportlab.pdfgen import canvas as pdfcanvas
            import docx, openpyxl
            from pptx import Presentation
            pdf_path = WS_DIR / "uploads" / "acceptance.pdf"
            c = pdfcanvas.Canvas(str(pdf_path))
            c.drawString(72, 720, "Acceptance Report Page One: revenue 42 percent")
            c.showPage()
            c.drawString(72, 720, "Page Two: invoice total 1200 USD")
            c.save()
            pr = api(base, "GET", "/documents/read?path=uploads/acceptance.pdf")
            assert pr["page_count"] == 2 and "revenue 42 percent" in pr["text"] and "[Page 2]" in pr["text"]
            facts = api(base, "POST", "/documents/search", json={"paths": ["uploads/acceptance.pdf"], "query": "invoice"})
            assert facts["hits"] and facts["hits"][0]["page"] == 2
            dpath = WS_DIR / "uploads" / "acceptance.docx"
            doc = docx.Document(); doc.add_paragraph("Old acceptance wording")
            t = doc.add_table(rows=2, cols=2); t.cell(0,0).text="Name"; t.cell(0,1).text="Value"
            t.cell(1,0).text="Metric"; t.cell(1,1).text="99"
            doc.save(str(dpath))
            dr = api(base, "GET", "/documents/read?path=uploads/acceptance.docx")
            assert "Old acceptance wording" in dr["text"] and dr["tables"][0][1][1] == "99"
            ed = api(base, "POST", "/documents/edit-docx", json={"path": "uploads/acceptance.docx",
                                                                 "old_text": "Old", "new_text": "New"})
            assert ed["replacements"] == 1
            xlsx = api(base, "POST", "/documents/write-xlsx", json={"path": "outputs/acceptance.xlsx",
                                                                    "rows": [["Item", "Qty"], [" pen", "3"]]})
            assert xlsx["rows"] == 2
            api(base, "POST", "/documents/edit-xlsx", json={"path": "outputs/acceptance.xlsx",
                                                            "cell": "B2", "value": "9"})
            wb = openpyxl.load_workbook(str(WS_DIR / "outputs" / "acceptance.xlsx"))
            assert wb.active["B2"].value == "9"
            tabs = api(base, "GET", "/documents/tables?path=outputs/acceptance.xlsx")
            assert tabs["tables"][0]["rows"][0][1] == "9"
            pptx_path = WS_DIR / "uploads" / "acceptance.pptx"
            prs = Presentation(); sl = prs.slides.add_slide(prs.slide_layouts[5])
            sl.shapes.title.text = "Acceptance Slide Title"
            prs.save(str(pptx_path))
            pd = api(base, "GET", "/documents/read?path=uploads/acceptance.pptx")
            assert "Acceptance Slide Title" in pd["text"]
            cmp = api(base, "GET", "/documents/compare", params={"path_a": "uploads/acceptance.docx",
                                                                  "path_b": "uploads/acceptance.pptx"})
            assert cmp["added_lines"] > 0 or cmp["removed_lines"] > 0
            ocr_pdf = api(base, "POST", "/multimodal/ocr", json={"path": "uploads/acceptance.pdf"})
            assert ocr_pdf["method"] == "native_text_extraction" and "invoice total" in ocr_pdf["text"]
            return "PDF(pages/quotes), DOCX(tables/edit), XLSX(write/edit/tables), PPTX, compare, OCR"
        check("07. Document PDF/table/OCR/Excel/DOCX/PPTX real read & edit", a07_documents)

        # ---------- 7. Audio / Video honest adapters ----------
        def a08_media_capabilities():
            caps = api(base, "GET", "/media/capabilities")
            assert "ffmpeg" in caps and "ffprobe" in caps and "local_tts" in caps
            try:
                api(base, "POST", "/media/frames", json={"path": "uploads/acceptance.pdf"})
                raise AssertionError("Frames should fail without ffmpeg")
            except RuntimeError as e:
                assert "ffmpeg" in str(e).lower()
            # Real audio provider transcription via verified audio model
            fetched = api(base, "POST", f"/providers/{state['provider']['id']}/fetch-models")
            assert "acceptance-audio" in fetched["models"]
            am = api(base, "POST", f"/providers/{state['provider']['id']}/models",
                     json={"model_id": "acceptance-audio", "display_name": "Acceptance Audio"})
            api(base, "PATCH", f"/models/{am['id']}", json={"capabilities": {"audio_input": True, "verified": True},
                                                           "is_default": False})
            wav = WS_DIR / "uploads" / "acceptance.wav"
            import wave
            with wave.open(str(wav), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\x00\x00" * 1600)
            tr = api(base, "POST", "/media/transcribe", json={"path": "uploads/acceptance.wav",
                                                              "model_id": str(am["id"])})
            assert "ACCEPTANCE TRANSCRIPT" in tr["text"]
            return f"ffmpeg={caps['ffmpeg']} honest, provider STT verified"
        check("08. Audio/Video real metadata, honest ffmpeg limitation & provider STT", a08_media_capabilities)

        # ---------- 8. Browser navigation/click/form/screenshot/download ----------
        def a09_browser():
            bnav = api(base, "POST", "/browser/navigate", json={"url": f"http://127.0.0.1:{api_port}/user"})
            assert "id" in bnav
            tab = bnav["id"]
            links = api(base, "POST", "/browser/action", json={"action": "inspect", "tab_id": tab})
            assert links["status_code"] == 401  # unauthenticated endpoint
            perf = api(base, "GET", f"/browser/performance?url=http://127.0.0.1:{api_port}/user")
            assert perf["status_code"] == 401 and perf["bytes"] > 0 and perf["ttfb_ms"] >= 0
            form = api(base, "POST", "/browser/action", json={"action": "submit_form", "tab_id": tab,
                                                              "selector": "/user/repos",
                                                              "fields": {"name": "browser-repo"}, "method": "GET"})
            assert form["status_code"] == 401
            dl = api(base, "POST", "/browser/action", json={"action": "download",
                                                            "url": f"http://127.0.0.1:{api_port}/models",
                                                            "dest": "uploads/browser-models.json"})
            assert dl["size"] > 0 and (WS_DIR / "uploads" / "browser-models.json").exists()
            caps = api(base, "GET", "/browser/capabilities")
            if caps["playwright_available"]:
                shot = api(base, "POST", "/browser/action",
                           json={"action": "screenshot", "path": "outputs/browser.png", "tab_id": tab})
                assert shot["size"] > 100 and (WS_DIR / "outputs" / "browser.png").exists()
                js_tab = api(base, "POST", "/browser/navigate",
                             json={"url": f"http://127.0.0.1:{api_port}/models"})["id"]
                assert api(base, "POST", "/browser/action",
                           json={"action": "inspect", "tab_id": js_tab})["status_code"] in (200, 401)
                note = "real Playwright screenshot + JS-capable browser"
            else:
                assert caps["mode"] == "http_extraction"
                try:
                    api(base, "POST", "/browser/action",
                        json={"action": "screenshot", "path": "outputs/browser.png", "tab_id": tab})
                    raise AssertionError("Screenshot must fail honestly without Chromium")
                except RuntimeError as e:
                    assert "Chromium" in str(e) or "Playwright" in str(e)
                note = "honest screenshot limitation"
            gw = api(base, "GET", "/internet/status")
            assert gw["independent_of_ai_model"] is True
            try:
                api(base, "POST", "/internet/extract",
                    json={"url": "http://169.254.169.254/latest/meta-data/"})
                raise AssertionError("Metadata SSRF must be blocked")
            except RuntimeError as e:
                assert "Blocked" in str(e) or "private" in str(e).lower() or "SSRF" in str(e) or "forbidden" in str(e).lower() or "blocked" in str(e).lower()
            return "navigate, inspect, form submit, performance, download, " + note + ", SSRF blocked"
        check("09. Browser navigation, click/form, download & honest screenshot limitation", a09_browser)

        # ---------- 9. Research & Project Intelligence ----------
        def a10_research_and_project():
            r = api(base, "POST", "/research", json={"query": "local research acceptance", "depth": 1})
            assert r["report_path"].startswith("outputs/research-") and (WS_DIR / r["report_path"]).exists()
            assert "untrusted data" in (WS_DIR / r["report_path"]).read_text()
            assert isinstance(r["sources"], list) and isinstance(r["contradictions"], list)
            pi = api(base, "GET", "/intelligence?path=projects/acceptance-git&run_tests=false")
            assert pi["git"]["is_repo"] and pi["quality"] and isinstance(pi["health_score"], int)
            return f"research sources={len(r['sources'])}, project score={pi['health_score']}"
        check("10. Multi-source research with citations & Project Intelligence", a10_research_and_project)

        # ---------- 10. Diagnostics injected error → cause → permitted recovery → recheck ----------
        def a11_diagnostics_recovery():
            dist_index = ROOT / "frontend" / "dist" / "index.html"
            backup = TEST_ROOT / "index.html.bak"
            shutil.copy2(dist_index, backup)
            dist_index.unlink()
            try:
                before = api(base, "GET", "/diagnostics")
                failed = [c for c in before["checks"] if c["status"] == "error"]
                assert any(c["name"] == "frontend" for c in failed), before["checks"]
                rec = api(base, "POST", "/diagnostics/recover", json={"allowed": True})
                assert any(a["issue"] == "frontend" and a.get("exit_code") == 0 for a in rec["actions"]), rec["actions"]
                assert rec["after"]["ok"] > rec["before"]["ok"] or rec["after"]["status"] == "healthy"
                assert dist_index.exists()
            finally:
                if not dist_index.exists(): shutil.copy2(backup, dist_index)
            return "injected missing frontend build → detected → npm run build → recheck healthy"
        check("11. Diagnostics injected error, root cause, permitted recovery & recheck", a11_diagnostics_recovery)

        # ---------- 11. Combined chat workflow (GitHub + SSH + health) & no permanent save ----------
        def a12_combined_chat():
            msg = (f"IP: 127.0.0.1 Username: {SSH_USER} Password: {SSH_PASS} Port: {ssh_port} "
                   f"GitHub token: {GH_TOKEN} SSH وارد شو و وضعیت سلامت را بررسی کن و پروژه رو Push کن")
            conns_before = len(api(base, "GET", "/connections")["connections"])
            r = api(base, "POST", "/conversations/chat", json={"message": msg})
            t = wait_task(base, r["run_id"], timeout=180)
            assert t["status"] == "completed", (t.get("error"), [(s.get("tool_name"), s.get("error")) for s in t["steps"]])
            tool_names = [s.get("tool_name") for s in t["steps"]]
            assert "ssh_connect" in tool_names and "github_whoami" in tool_names and "diagnostics_run" in tool_names
            assert SSH_PASS not in json.dumps(t) and GH_TOKEN not in json.dumps(t)
            assert len(api(base, "GET", "/connections")["connections"]) == conns_before
            return f"tools={[x for x in tool_names if x]}, no permanent credentials saved"
        check("12. Combined GitHub+SSH+health chat workflow & ephemeral-only credentials", a12_combined_chat)

        # ---------- 12. Operation Monitor & Stop ----------
        def a13_operations_monitor():
            ops = api(base, "GET", "/operations")
            assert "running" in ops and "recent" in ops and "ssh_sessions" in ops and "logs" in ops
            assert SSH_PASS not in json.dumps(ops) and GH_TOKEN not in json.dumps(ops)
            assert len(ops["recent"]) >= 1
            return f"recent={len(ops['recent'])}, logs={len(ops['logs'])}, secrets masked"
        check("13. Unified Operation Monitor with live state & masked secrets", a13_operations_monitor)

    finally:
        proc.terminate()
        try: proc.wait(timeout=5)
        except Exception: proc.kill()
        api_srv.shutdown(); health_srv.shutdown()
        ssh_stop.set(); ssh_sock.close()
        log.close()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n◆ ACCEPTANCE RESULT: {passed}/{len(RESULTS)} passed", flush=True)
    for name, ok, info in RESULTS:
        if not ok: print(f"  FAILED: {name} — {info}", flush=True)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
