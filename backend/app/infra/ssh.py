"""Real SSH/SFTP engine built on Paramiko (pure Python, Termux ARM64 compatible)."""
from __future__ import annotations
import asyncio, io, os, re, time, uuid
from typing import Any
try:
    import paramiko
except ImportError:  # cryptography/paramiko optional on restricted Android builds
    paramiko = None
from app.core import config
from app.core.credentials import credentials
from app.core.events import events
from app.core.security import check_permission, is_destructive_command
from app.database.models import Connection, SessionLocal, utcnow

ACTIVE_SECRETS: set[str] = set()


class SSHError(Exception):
    pass


def _require_paramiko():
    if paramiko is None:
        raise SSHError("Paramiko/cryptography is unavailable on this device; SSH tools cannot run. Install paramiko with Rust/cryptography support or use HTTP/GitHub tools.")


class SSHSession:
    def __init__(self, sid: str, client: Any, host: str, port: int, username: str):
        self.id = sid
        self.client = client
        self.host = host
        self.port = port
        self.username = username
        self.created_at = utcnow()
        self.last_used = time.time()

    def info(self) -> dict:
        return {"session_id": self.id, "host": self.host, "port": self.port,
                "username": self.username, "connected": self.client.get_transport() is not None and self.client.get_transport().is_active(),
                "created_at": self.created_at}


class SSHEngine:
    def __init__(self) -> None:
        self._sessions: dict[str, SSHSession] = {}
        self._closed_sessions: dict[str, dict] = {}
        self._history: list[dict] = []

    def list_sessions(self) -> list[dict]:
        return [s.info() for s in self._sessions.values()]

    def _resolve_auth(self, password_ref: str = "", key_ref: str = "",
                      passphrase_ref: str = "", saved_connection_id: str | None = None) -> tuple[str, str, str]:
        pwd, key, phrase = "", "", ""
        if saved_connection_id:
            with SessionLocal() as db:
                c = db.get(Connection, saved_connection_id)
                if c and c.kind == "ssh":
                    from app.core.security import deobfuscate_key
                    if c.secret_kind == "ssh_private_key": key = deobfuscate_key(c.secret_enc)
                    else: pwd = deobfuscate_key(c.secret_enc)
                    phrase = (c.metadata_json or {}).get("passphrase", "")
        if password_ref: pwd = credentials.resolve(password_ref)
        if key_ref: key = credentials.resolve(key_ref)
        if passphrase_ref: phrase = credentials.resolve(passphrase_ref)
        return pwd, key, phrase

    def connect(self, *, host: str, username: str, port: int = 22,
                password_ref: str = "", key_ref: str = "", passphrase_ref: str = "",
                timeout: int = 12, retries: int = 1,
                saved_connection_id: str | None = None, run_id: str | None = None) -> dict:
        pwd, key_text, phrase = self._resolve_auth(password_ref, key_ref, passphrase_ref, saved_connection_id)
        if not (pwd or key_text):
            raise SSHError("SSH authentication requires a password or private key")
        errors = []
        for attempt in range(max(1, retries + 1)):
            _require_paramiko()
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                pkey = None
                if key_text:
                    for loader in (paramiko.RSAKey, paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.DSSKey):
                        try:
                            pkey = loader.from_private_key(io.StringIO(key_text), password=phrase or None)
                            break
                        except Exception:
                            continue
                    if pkey is None:
                        raise SSHError("Invalid SSH private key or passphrase")
                kwargs: dict[str, Any] = {"hostname": host, "port": int(port), "username": username,
                                          "timeout": timeout, "allow_agent": False, "look_for_keys": False}
                if pkey: kwargs["pkey"] = pkey
                if pwd: kwargs["password"] = pwd
                client.connect(**kwargs)
                sid = "ssh-" + uuid.uuid4().hex[:12]
                sess = SSHSession(sid, client, host, int(port), username)
                self._sessions[sid] = sess
                self._closed_sessions.pop(sid, None)
                for s in (pwd, key_text, phrase):
                    if s: ACTIVE_SECRETS.add(s)
                out = {**sess.info(), "status": "connected"}
                asyncio.create_task(events.emit("ssh_connected", f"SSH connected to {username}@{host}:{port}",
                                                run_id=run_id, tool="ssh_connect", status="completed",
                                                component="ssh", data=sess.info())) if self._loop() else None
                return out
            except Exception as e:
                errors.append(str(e))
                client.close()
                if attempt < retries:
                    time.sleep(0.5)
        raise SSHError("SSH connection failed: " + "; ".join(errors)[:400])

    @staticmethod
    def _loop():
        import asyncio
        try: return asyncio.get_running_loop()
        except RuntimeError: return None

    def disconnect(self, session_id: str) -> bool:
        s = self._sessions.pop(session_id, None)
        if s:
            self._closed_sessions[session_id] = s.info()
            s.client.close()
            return True
        return False

    def get_session(self, session_id: str | None = None) -> SSHSession:
        if session_id and session_id in self._sessions:
            s = self._sessions[session_id]; s.last_used = time.time(); return s
        active = [s for s in self._sessions.values() if s.info()["connected"]]
        if active:
            s = max(active, key=lambda x: x.last_used); s.last_used = time.time(); return s
        raise SSHError("No active SSH session; connect first")

    def reconnect(self, session_id: str, *, password_ref: str = "", key_ref: str = "") -> dict:
        s = self._sessions.get(session_id)
        if s:
            info = s.info()
            self.disconnect(session_id)
        else:
            info = self._closed_sessions.get(session_id)
            if not info: raise SSHError("SSH session not found")
        return self.connect(host=info["host"], port=info["port"], username=info["username"],
                            password_ref=password_ref, key_ref=key_ref)

    def _redact(self, text: str) -> str:
        out = text or ""
        with credentials._lock:
            for s in sorted(ACTIVE_SECRETS | credentials._active_secrets, key=len, reverse=True):
                if s and s in out: out = out.replace(s, "***REDACTED***")
        return credentials.redact(out)

    def exec(self, session_id: str | None, command: str, *, timeout: int = 60,
             run_id: str | None = None, authorized_destructive: bool = False) -> dict:
        if is_destructive_command(command):
            ok, reason = check_permission("destructive", authorized_destructive=authorized_destructive)
            if not ok: raise PermissionError(reason)
        s = self.get_session(session_id)
        started = time.time()
        _, stdout, stderr = s.client.exec_command(command, timeout=timeout)
        out = self._redact(stdout.read().decode("utf-8", errors="replace"))
        err = self._redact(stderr.read().decode("utf-8", errors="replace"))
        exit_code = stdout.channel.recv_exit_status()
        rec = {"session_id": s.id, "host": s.host, "command": self._redact(command),
               "stdout": out[:config.MAX_TOOL_OUTPUT], "stderr": err[:config.MAX_TOOL_OUTPUT],
               "exit_code": exit_code, "status": "completed" if exit_code == 0 else "failed",
               "duration_ms": round((time.time() - started) * 1000, 1)}
        self._history.append(rec)
        self._history = self._history[-200:]
        return rec

    def _sftp(self, session_id: str | None):
        s = self.get_session(session_id)
        return s.client.open_sftp(), s

    def sftp_upload(self, local_path: str, remote_path: str, *, session_id: str | None = None,
                    authorized_destructive: bool = False) -> dict:
        if authorized_destructive: pass
        from app.files.manager import files
        local = files.resolve(local_path, must_exist=True)
        sftp, s = self._sftp(session_id)
        try:
            self._remote_mkdirs(sftp, os.path.dirname(remote_path))
            sftp.put(str(local), remote_path)
            st = sftp.stat(remote_path)
            return {"session_id": s.id, "local": local_path, "remote": remote_path, "size": st.st_size, "status": "completed"}
        finally: sftp.close()

    def sftp_download(self, remote_path: str, local_path: str, *, session_id: str | None = None) -> dict:
        from app.files.manager import files
        local = files.resolve(local_path)
        local.parent.mkdir(parents=True, exist_ok=True)
        sftp, s = self._sftp(session_id)
        try:
            sftp.get(remote_path, str(local))
            return {"session_id": s.id, "remote": remote_path, "local": files.rel(local),
                    "size": local.stat().st_size, "status": "completed"}
        finally: sftp.close()

    def _remote_mkdirs(self, sftp, path: str) -> None:
        if not path or path == "/": return
        parts = [p for p in path.split("/") if p]
        cur = "/" if path.startswith("/") else ""
        for part in parts:
            cur = cur + part + "/"
            try: sftp.stat(cur.rstrip("/"))
            except IOError:
                try: sftp.mkdir(cur.rstrip("/"))
                except IOError: pass

    def sftp_list(self, remote_path: str, *, session_id: str | None = None) -> list[dict]:
        sftp, _ = self._sftp(session_id)
        try:
            return [{"name": a.filename, "size": a.st_size, "mode": oct(a.st_mode)}
                    for a in sftp.listdir_attr(remote_path)]
        finally: sftp.close()

    def system_info(self, session_id: str | None = None) -> dict:
        s = self.get_session(session_id)
        commands = {
            "uname": "uname -a",
            "cpu": "nproc; cat /proc/loadavg",
            "ram": "free -m 2>/dev/null || cat /proc/meminfo | head -5",
            "disk": "df -h 2>/dev/null",
            "network": "ip -brief addr 2>/dev/null || cat /proc/net/dev | head -6",
            "uptime": "uptime",
        }
        out = {"host": s.host, "port": s.port, "username": s.username}
        for k, cmd in commands.items():
            out[k] = self.exec(s.id, cmd, timeout=15).get("stdout", "").strip()[:2000]
        return out

    def processes(self, session_id: str | None = None) -> list[dict]:
        r = self.exec(session_id, "ps -eo pid,ppid,pcpu,pmem,stat,comm --sort=-pcpu | head -30", timeout=15)
        lines = r.get("stdout", "").splitlines()[1:]
        return [{"pid": p[0], "ppid": p[1], "cpu": p[2], "mem": p[3], "stat": p[4], "comm": p[5]}
                for line in lines if len((p := line.split())) >= 6]

    def open_ports(self, session_id: str | None = None) -> str:
        return self.exec(session_id, "ss -tulpn 2>/dev/null || netstat -tulpn 2>/dev/null || true", timeout=15).get("stdout", "")

    def logs(self, path: str, *, lines: int = 100, session_id: str | None = None) -> str:
        return self.exec(session_id, f"tail -n {max(1, min(1000, lines))} {__import__('shlex').quote(path)}", timeout=20).get("stdout", "")

    def service(self, name: str, action: str = "status", *, session_id: str | None = None) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_@.-]+", name):
            raise ValueError("Invalid service name")
        if action not in ("status", "start", "stop", "restart", "enable", "disable"):
            raise ValueError("Unsupported service action")
        return self.exec(session_id, f"systemctl {action} {name} --no-pager 2>&1 || true", timeout=30)

    def nginx(self, action: str = "test", *, config_text: str = "", site_name: str = "m-agent",
              session_id: str | None = None) -> dict:
        if action == "test": return self.exec(session_id, "nginx -t 2>&1 || true", timeout=20)
        if action == "reload": return self.exec(session_id, "nginx -s reload 2>&1 || systemctl reload nginx 2>&1 || true", timeout=20)
        if action == "write_site":
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", site_name): raise ValueError("Invalid site name")
            remote = f"/etc/nginx/sites-available/{site_name}.conf"
            sftp, s = self._sftp(session_id)
            try:
                self._remote_mkdirs(sftp, os.path.dirname(remote))
                with sftp.open(remote, "w") as f: f.write(config_text)
                return {"status": "written", "remote": remote, "session_id": s.id}
            finally: sftp.close()
        raise ValueError("Unsupported nginx action")

    def history(self, limit: int = 50) -> list[dict]:
        return self._history[-limit:]


ssh = SSHEngine()
