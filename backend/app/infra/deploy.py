"""Autonomous Deployment Engine: detect → transfer → build → service → health check → rollback."""
from __future__ import annotations
import asyncio, json, os, re, time, uuid
from pathlib import Path
from typing import Any
import httpx
from app.core import config
from app.core.events import events
from app.core.security import check_permission, redact_secrets
from app.database.models import Deployment, SessionLocal, utcnow
from app.infra.ssh import ssh

SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".cache", "dist", "build"}
SKIP_FILES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519"}


class DeployError(Exception):
    pass


class DeploymentEngine:
    @staticmethod
    def detect_project(path: str = "projects") -> dict:
        from app.files.manager import files
        root = files.resolve(path, must_exist=True)
        if root.is_file(): root = root.parent
        files_list = {p.name for p in root.iterdir()}
        framework = "unknown"
        runtime = "unknown"
        if "package.json" in files_list:
            try:
                pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
                deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
                scripts = pkg.get("scripts") or {}
                if "next" in deps: framework = "nextjs"
                elif "react" in deps or "vite" in deps: framework = "vite-react"
                elif "express" in deps: framework = "express"
                else: framework = "node"
                runtime = "node"
            except Exception:
                framework, runtime = "node", "node"
        elif "requirements.txt" in files_list or "pyproject.toml" in files_list:
            txt = ""
            req = root / "requirements.txt"
            if req.exists(): txt = req.read_text(encoding="utf-8", errors="ignore").lower()
            if "fastapi" in txt or "uvicorn" in txt: framework = "fastapi"
            elif "flask" in txt: framework = "flask"
            else: framework = "python"
            runtime = "python"
        elif "Dockerfile" in files_list: framework, runtime = "docker", "docker"
        elif "index.html" in files_list: framework, runtime = "static", "static"
        return {"root": files.rel(root), "framework": framework, "runtime": runtime,
                "has_package_json": "package.json" in files_list,
                "has_requirements": "requirements.txt" in files_list,
                "has_dockerfile": "Dockerfile" in files_list,
                "has_index_html": "index.html" in files_list,
                "entry_candidates": sorted([f for f in files_list if f.endswith((".py", ".js", ".ts", ".html"))])[:20]}

    @staticmethod
    def _collect_files(root: Path) -> list[Path]:
        out = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for f in filenames:
                if f in SKIP_FILES or SECRET_FILE_MATCH(f): continue
                p = Path(dirpath) / f
                if p.stat().st_size <= 10_000_000: out.append(p)
        return out

    async def health_check(self, url: str, timeout: int = 10) -> dict:
        if not url.startswith(("http://", "https://")):
            raise DeployError("Health check URL must be http(s)")
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as c:
                r = await c.get(url)
            ok = 200 <= r.status_code < 400
            return {"ok": ok, "url": url, "status_code": r.status_code,
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "body": r.text[:300]}
        except Exception as e:
            return {"ok": False, "url": url, "error": redact_secrets(str(e))[:300],
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

    async def deploy(self, *, task_id: str, project_path: str, ssh_session_id: str | None = None,
                     remote_base: str = "/srv/m-agent", health_url: str = "",
                     port: int = 8080, domain: str = "", setup_nginx: bool = True,
                     setup_systemd: bool = True, install_deps: bool = True,
                     run_id: str | None = None) -> dict:
        ok, reason = check_permission("execute")
        if not ok: raise PermissionError(reason)
        dep_id = "dep-" + uuid.uuid4().hex[:12]
        release = time.strftime("%Y%m%d-%H%M%S") + "-" + dep_id[-4:]
        detection = self.detect_project(project_path)
        from app.files.manager import files
        root = files.resolve(detection["root"], must_exist=True)
        logs: list[str] = []

        async def phase(name: str, msg: str):
            logs.append(f"[{name}] {msg}")
            await events.emit("deploy_phase", msg, run_id=run_id or task_id,
                              tool=f"deploy_{name}", status="running", component="deploy",
                              data={"deployment_id": dep_id, "phase": name})

        with SessionLocal() as db:
            db.add(Deployment(id=dep_id, task_id=task_id or run_id, project_path=detection["root"],
                              framework=detection["framework"], status="running"))
            db.commit()

        try:
            await phase("detect", f"Detected {detection['framework']} / {detection['runtime']}")
            current = ssh.exec(ssh_session_id, f"readlink -f {remote_base}/current 2>/dev/null || true")
            previous = os.path.basename(current["stdout"].strip()) if current["stdout"].strip() else ""
            remote_release = f"{remote_base}/releases/{release}"

            await phase("transfer", "Uploading project files via SFTP")
            uploaded = 0
            for p in self._collect_files(root):
                rel = str(p.relative_to(root))
                ssh.sftp_upload(str(p.relative_to(config.WORKSPACE_DIR)), f"{remote_release}/{rel}",
                                session_id=ssh_session_id)
                uploaded += 1
            await phase("transfer", f"Uploaded {uploaded} files to {remote_release}")

            service_name = f"m-agent-{re.sub(r'[^a-z0-9]+', '-', detection['root'].split('/')[-1].lower())[:24]}"
            start_cmd = ""
            if detection["runtime"] == "node":
                if install_deps:
                    await phase("deps", "Installing npm dependencies on server")
                    ssh.exec(ssh_session_id, f"cd {remote_release} && npm install --omit=dev", timeout=300)
                start_cmd = f"cd {remote_release} && npm start"
            elif detection["runtime"] == "python":
                if install_deps and (root / "requirements.txt").exists():
                    await phase("deps", "Installing Python dependencies on server")
                    ssh.exec(ssh_session_id, f"cd {remote_release} && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt", timeout=300)
                app_file = next((f for f in detection["entry_candidates"] if f.startswith(("app", "main")) and f.endswith(".py")), "main.py")
                start_cmd = f"cd {remote_release} && .venv/bin/python -m uvicorn {app_file[:-3]}:app --host 127.0.0.1 --port {port}"
            elif detection["runtime"] == "static":
                start_cmd = f"cd {remote_release} && python3 -m http.server {port} --bind 127.0.0.1"

            # Symlink switch enables instant rollback
            ssh.exec(ssh_session_id, f"mkdir -p {remote_base}/releases && ln -sfn {remote_release} {remote_base}/current")

            if setup_systemd and start_cmd:
                unit = ("[Unit]\nDescription=m-agent deployment\nAfter=network.target\n\n"
                        "[Service]\nType=simple\nWorkingDirectory=" + remote_release + "\n"
                        "ExecStart=/bin/bash -lc " + json.dumps(start_cmd) + "\n"
                        "Restart=always\nRestartSec=3\n\n[Install]\nWantedBy=multi-user.target\n")
                ssh.sftp_upload(_write_temp_unit(unit), f"/etc/systemd/system/{service_name}.service", session_id=ssh_session_id)
                ssh.exec(ssh_session_id, "systemctl daemon-reload && systemctl enable --now " + service_name)
                await phase("service", f"Systemd service {service_name} started")

            if setup_nginx and domain:
                site = ("server {\n    listen 80;\n    server_name " + domain + ";\n"
                        "    location / {\n        proxy_pass http://127.0.0.1:" + str(port) + ";\n"
                        "        proxy_set_header Host $host;\n        proxy_set_header X-Real-IP $remote_addr;\n"
                        "    }\n}\n")
                ssh.nginx("write_site", config_text=site, site_name=service_name, session_id=ssh_session_id)
                ssh.nginx("reload", session_id=ssh_session_id)
                await phase("nginx", f"Reverse proxy configured for {domain}")

            health = await self.health_check(health_url) if health_url else {"ok": False, "skipped": True}
            await phase("health", f"Health check {'PASSED' if health.get('ok') else 'FAILED'}: {health_url or 'no URL'}")
            status = "completed" if (not health_url or health.get("ok")) else "failed"
            with SessionLocal() as db:
                d = db.get(Deployment, dep_id)
                d.status = status
                d.remote_path = remote_release
                d.release = release
                d.previous_release = previous
                d.url = health_url or (f"http://{domain}" if domain else "")
                d.health_check = health
                d.logs = "\n".join(logs)[:config.MAX_TOOL_OUTPUT]
                d.rollback_info = {"previous_release": previous,
                                   "command": f"ln -sfn {remote_base}/releases/{previous} {remote_base}/current && systemctl restart {service_name}" if previous else "",
                                   "service": service_name if setup_systemd else "", "remote_base": remote_base}
                d.finished_at = utcnow()
                db.commit()
                db.refresh(d)
            await events.emit("deploy_done", f"Deployment {dep_id} {status}", run_id=run_id or task_id,
                              status=status, component="deploy", data={"deployment_id": dep_id})
            return {"deployment_id": dep_id, "status": status, "framework": detection["framework"],
                    "remote_path": remote_release, "url": d.url, "health_check": health,
                    "rollback": d.rollback_info, "logs": d.logs}
        except Exception as e:
            err = redact_secrets(str(e))
            with SessionLocal() as db:
                d = db.get(Deployment, dep_id)
                if d:
                    d.status, d.error, d.logs, d.finished_at = "failed", err[:2000], "\n".join(logs)[:config.MAX_TOOL_OUTPUT], utcnow()
                    db.commit()
            await events.emit("deploy_done", f"Deployment {dep_id} failed: {err[:140]}",
                              run_id=run_id or task_id, status="failed", component="deploy")
            raise DeployError(err)

    async def rollback(self, deployment_id: str, *, ssh_session_id: str | None = None,
                       health_url: str = "", run_id: str | None = None) -> dict:
        with SessionLocal() as db:
            d = db.get(Deployment, deployment_id)
            if not d: raise DeployError("Deployment not found")
            info = dict(d.rollback_info or {})
            prev = info.get("previous_release") or d.previous_release
            base = info.get("remote_base") or "/srv/m-agent"
            if not prev: raise DeployError("No previous release available for rollback")
            cmd = f"ln -sfn {base}/releases/{prev} {base}/current"
            if info.get("service"): cmd += f" && systemctl restart {info['service']}"
        res = ssh.exec(ssh_session_id, cmd)
        health = await self.health_check(health_url) if health_url else {"skipped": True}
        with SessionLocal() as db:
            d = db.get(Deployment, deployment_id)
            if d: d.status = "rolled_back"; db.commit()
        await events.emit("deploy_rollback", f"Rolled back {deployment_id} to {prev}",
                          run_id=run_id, status="completed", component="deploy")
        return {"rolled_back": True, "release": prev, "command": cmd,
                "exit_code": res["exit_code"], "health_check": health}


def SECRET_FILE_MATCH(name: str) -> bool:
    return bool(re.search(r"(?i)(\.env(\..+)?$|\.pem$|\.key$|id_rsa|id_ed25519|credentials\.json|secrets\.json)", name))


def _write_temp_unit(content: str) -> str:
    p = config.TEMP_DIR / f"unit-{uuid.uuid4().hex[:8]}.service"
    p.write_text(content, encoding="utf-8")
    return str(p.relative_to(config.WORKSPACE_DIR))


deployment = DeploymentEngine()
