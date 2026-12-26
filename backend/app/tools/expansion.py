"""Expansion Tool Registry: real SSH, GitHub, Deployment, Credentials, Multimodal, Documents,
Media, Research, Project Intelligence and Diagnostics tools."""
from __future__ import annotations
import asyncio
from app.tools.registry import ToolSpec


def register_expansion_tools(reg) -> None:
    from app.core.credentials import credentials
    from app.infra.ssh import ssh
    from app.infra.git import git
    from app.infra.deploy import deployment
    from app.multimodal.engine import multimodal
    from app.multimodal.documents import documents
    from app.multimodal.media import media
    from app.multimodal.ui_reconstruct import ui_reconstruct
    from app.research.engine import research
    from app.projects.intelligence import intelligence
    from app.monitoring.diagnostics import diagnostics
    from app.providers.capabilities import probe_model
    from app.database.models import SessionLocal, ModelConfig, Connection
    from app.core.security import check_permission, deobfuscate_key
    from app.files.manager import files
    from app.core.events import events

    def S(tid, name, desc, props=None, required=None, **kw):
        reg.register(ToolSpec(
            id=tid, name=name, description=desc,
            input_schema={"type": "object", "properties": props or {}, "required": required or []},
            **kw))

    sid = {"session_id": {"type": "string", "description": "SSH session id (optional: latest active)"}}
    p_path = {"path": {"type": "string", "description": "Workspace-relative path"}}

    # ===== Credentials Manager =====
    S("credentials_status", "Credential Status", "Show metadata of ephemeral chat credentials (never values)",
      {}, [], permission="read", category="credentials",
      handler=lambda a, c: {"summary": credentials.get(c.get("run_id"), c.get("conversation_id")).sanitized_summary()
                            if credentials.get(c.get("run_id"), c.get("conversation_id")) else {"credentials": {}}})
    S("credentials_purge", "Purge Credentials", "Immediately erase ephemeral credentials for this run/conversation",
      {}, [], permission="execute", category="credentials",
      handler=lambda a, c: {"purged": credentials.purge(run_id=c.get("run_id"), conversation_id=c.get("conversation_id"))})

    # ===== SSH Agent & Remote Terminal =====
    S("ssh_connect", "SSH Connect", "Establish a real Paramiko SSH connection; chat credentials are attached automatically, password_ref accepts an opaque ref or inline password in personal mode",
      {"host": {"type": "string"}, "username": {"type": "string"}, "port": {"type": "integer"},
       "password_ref": {"type": "string"}, "key_ref": {"type": "string"}, "passphrase_ref": {"type": "string"},
       "saved_connection_id": {"type": "string"}, "timeout": {"type": "integer"}, "retries": {"type": "integer"}},
      ["host", "username"], permission="external_service", category="ssh", timeout=60,
      handler=lambda a, c: asyncio.to_thread(lambda: ssh.connect(
          host=a["host"], username=a["username"], port=int(a.get("port", 22)),
          password_ref=a.get("password_ref", ""), key_ref=a.get("key_ref", ""),
          passphrase_ref=a.get("passphrase_ref", ""), saved_connection_id=a.get("saved_connection_id"),
          timeout=int(a.get("timeout", 12)), retries=int(a.get("retries", 1)), run_id=c.get("run_id"))))
    S("ssh_sessions", "SSH Sessions", "List active SSH sessions (no secrets)",
      {}, [], permission="read", category="ssh",
      handler=lambda a, c: {"sessions": ssh.list_sessions()})
    S("ssh_disconnect", "SSH Disconnect", "Close an SSH session",
      sid, [], permission="execute", category="ssh",
      handler=lambda a, c: {"disconnected": ssh.disconnect(a["session_id"]) if a.get("session_id") else False})
    S("ssh_reconnect", "SSH Reconnect", "Reconnect an SSH session",
      {"session_id": {"type": "string"}, "password_ref": {"type": "string"}, "key_ref": {"type": "string"}},
      ["session_id"], permission="external_service", category="ssh", timeout=60,
      handler=lambda a, c: asyncio.to_thread(lambda: ssh.reconnect(
          a["session_id"], password_ref=a.get("password_ref", ""), key_ref=a.get("key_ref", ""))))
    S("ssh_exec", "SSH Execute", "Execute a real command on a remote Linux host with live run_id and exit code",
      {**sid, "command": {"type": "string"}, "timeout": {"type": "integer"}}, ["command"],
      permission="execute", category="ssh", timeout=180,
      handler=lambda a, c: asyncio.to_thread(lambda: ssh.exec(
          a.get("session_id"), a["command"], timeout=int(a.get("timeout", 60)),
          run_id=c.get("run_id"),
          authorized_destructive=bool(c.get("authorized_destructive")))))
    S("ssh_system_info", "SSH System Info", "Get remote CPU/RAM/disk/OS/uptime",
      sid, [], permission="read", category="ssh", timeout=45,
      handler=lambda a, c: asyncio.to_thread(lambda: ssh.system_info(a.get("session_id"))))
    S("ssh_processes", "SSH Processes", "List remote processes",
      sid, [], permission="read", category="ssh",
      handler=lambda a, c: {"processes": asyncio.to_thread(lambda: ssh.processes(a.get("session_id")))})
    S("ssh_open_ports", "SSH Open Ports", "Inspect listening remote TCP ports",
      sid, [], permission="read", category="ssh",
      handler=lambda a, c: {"ports": asyncio.to_thread(lambda: ssh.open_ports(a.get("session_id")))})
    S("ssh_logs", "SSH Logs", "Read remote log file tail via journalctl/tail",
      {**sid, "path": {"type": "string"}, "lines": {"type": "integer"}}, ["path"],
      permission="read", category="ssh",
      handler=lambda a, c: {"logs": asyncio.to_thread(lambda: ssh.logs(
          a["path"], lines=int(a.get("lines", 100)), session_id=a.get("session_id")))})
    S("ssh_service", "SSH Service", "Control a remote systemd service (status/start/stop/restart)",
      {**sid, "name": {"type": "string"}, "action": {"type": "string"}}, ["name"],
      permission="execute", category="ssh", timeout=60,
      handler=lambda a, c: asyncio.to_thread(lambda: ssh.service(
          a["name"], a.get("action", "status"), session_id=a.get("session_id"))))
    S("ssh_nginx", "SSH Nginx", "Test/reload/write nginx config on remote host",
      {**sid, "action": {"type": "string"}, "config_text": {"type": "string"}, "site_name": {"type": "string"}},
      [], permission="execute", category="ssh", timeout=60,
      handler=lambda a, c: asyncio.to_thread(lambda: ssh.nginx(
          a.get("action", "test"), config_text=a.get("config_text", ""),
          site_name=a.get("site_name", "m-agent"), session_id=a.get("session_id"))))
    S("ssh_upload", "SFTP Upload", "Upload a workspace file to the remote host via SFTP",
      {**sid, "local_path": p_path, "remote_path": {"type": "string"}}, ["local_path", "remote_path"],
      permission="write", category="ssh", timeout=120,
      handler=lambda a, c: asyncio.to_thread(lambda: ssh.sftp_upload(
          a["local_path"], a["remote_path"], session_id=a.get("session_id"))))
    S("ssh_download", "SFTP Download", "Download a remote file into the workspace via SFTP",
      {**sid, "remote_path": {"type": "string"}, "local_path": p_path},
      ["remote_path", "local_path"], permission="write", category="ssh", timeout=120,
      handler=lambda a, c: asyncio.to_thread(lambda: ssh.sftp_download(
          a["remote_path"], a["local_path"], session_id=a.get("session_id"))))
    S("ssh_list_remote", "SFTP List", "List files in a remote directory via SFTP",
      {**sid, "remote_path": {"type": "string"}}, ["remote_path"],
      permission="read", category="ssh",
      handler=lambda a, c: {"entries": asyncio.to_thread(lambda: ssh.sftp_list(
          a["remote_path"], session_id=a.get("session_id")))})
    S("ssh_history", "Remote Command History", "Inspect remote terminal command history (redacted)",
      {"limit": {"type": "integer"}}, [], permission="read", category="ssh",
      handler=lambda a, c: {"history": ssh.history(int(a.get("limit", 50)))})

    # ===== GitHub Agent =====
    gh_token = {"token_ref": {"type": "string"}, "saved_connection_id": {"type": "string"}}
    S("github_whoami", "GitHub Whoami", "Verify GitHub token and return authenticated user",
      gh_token, [], permission="external_service", category="github", timeout=30,
      handler=lambda a, c: git.whoami(a.get("token_ref", ""), a.get("saved_connection_id")))
    S("github_list_repos", "GitHub List Repos", "List repositories accessible with the token",
      gh_token, [], permission="external_service", category="github", timeout=30,
      handler=lambda a, c: {"repos": git.list_repos(a.get("token_ref", ""), a.get("saved_connection_id"))})
    S("github_create_repo", "GitHub Create Repo", "Create a new GitHub repository",
      {**gh_token, "name": {"type": "string"}, "private": {"type": "boolean"}}, ["name"],
      permission="external_service", category="github", timeout=30,
      handler=lambda a, c: git.create_repo(a["name"], private=bool(a.get("private", False)),
                                           token_ref=a.get("token_ref", ""), saved_connection_id=a.get("saved_connection_id")))
    S("git_status", "Git Status", "Inspect local git status",
      {"cwd": {"type": "string"}}, [], permission="read", category="github",
      handler=lambda a, c: git.status(a.get("cwd", ".")))
    S("git_diff", "Git Diff", "Inspect local uncommitted diff",
      {"cwd": {"type": "string"}}, [], permission="read", category="github",
      handler=lambda a, c: {"diff": git.diff(a.get("cwd", "."))})
    S("git_log", "Git Log", "Inspect recent commit history",
      {"cwd": {"type": "string"}, "limit": {"type": "integer"}}, [], permission="read", category="github",
      handler=lambda a, c: {"commits": git.log(a.get("cwd", "."), int(a.get("limit", 10)))})
    S("git_branches", "Git Branches", "List local branches",
      {"cwd": {"type": "string"}}, [], permission="read", category="github",
      handler=lambda a, c: {"branches": git.branches(a.get("cwd", "."))})
    S("git_scan_secrets", "Secret Scan", "Scan project files for .env, keys and high-entropy secrets",
      {"cwd": {"type": "string"}}, [], permission="read", category="github",
      handler=lambda a, c: git.scan_secrets(a.get("cwd", ".")))
    S("git_protect_sensitive", "Protect Sensitive Files", "Add sensitive files to .gitignore",
      {"cwd": {"type": "string"}}, [], permission="write", category="github",
      handler=lambda a, c: {"added": git.protect_sensitive_files(a.get("cwd", "."))})
    S("git_commit", "Git Commit", "Commit all changes after secret scan and sensitive-file exclusion",
      {"message": {"type": "string"}, "cwd": {"type": "string"}}, ["message"],
      permission="write", category="github", timeout=60,
      handler=lambda a, c: git.commit_all(a["message"], cwd=a.get("cwd", ".")))
    S("git_push", "Git Push", "Push commits with token auth and mandatory pre-push secret scan",
      {**gh_token, "cwd": {"type": "string"}, "remote": {"type": "string"}, "branch": {"type": "string"}},
      [], permission="external_service", category="github", timeout=120,
      handler=lambda a, c: git.push(cwd=a.get("cwd", "."), remote=a.get("remote", "origin"),
                                    branch=a.get("branch", ""), token_ref=a.get("token_ref", ""),
                                    saved_connection_id=a.get("saved_connection_id")))
    S("git_clone", "Git Clone", "Clone a repository into the workspace",
      {**gh_token, "repo_url": {"type": "string"}, "target": {"type": "string"}}, ["repo_url"],
      permission="external_service", category="github", timeout=120,
      handler=lambda a, c: git.clone(a["repo_url"], target=a.get("target", "projects/cloned"),
                                     token_ref=a.get("token_ref", ""), saved_connection_id=a.get("saved_connection_id")))
    S("git_pull", "Git Pull", "Pull latest changes with token auth",
      {**gh_token, "cwd": {"type": "string"}}, [], permission="external_service", category="github", timeout=90,
      handler=lambda a, c: git.pull(a.get("cwd", "."), a.get("token_ref", ""), a.get("saved_connection_id")))
    S("github_create_pr", "GitHub Create PR", "Create a pull request via GitHub API",
      {**gh_token, "repo": {"type": "string"}, "title": {"type": "string"},
       "head": {"type": "string"}, "base": {"type": "string"}}, ["repo", "title", "head"],
      permission="external_service", category="github", timeout=30,
      handler=lambda a, c: git.create_pr(a["repo"], a["title"], a["head"], a.get("base", "main"),
                                         token_ref=a.get("token_ref", ""),
                                         saved_connection_id=a.get("saved_connection_id")))
    S("github_actions", "GitHub Actions", "List recent GitHub Actions workflow runs",
      {**gh_token, "repo": {"type": "string"}}, ["repo"],
      permission="external_service", category="github", timeout=30,
      handler=lambda a, c: {"runs": git.actions(a["repo"], token_ref=a.get("token_ref", ""),
                                               saved_connection_id=a.get("saved_connection_id"))})

    # ===== Deployment Engine =====
    S("deploy_detect", "Detect Project", "Detect project framework, runtime and entry points",
      {"path": {"type": "string"}}, [], permission="read", category="deploy",
      handler=lambda a, c: deployment.detect_project(a.get("path", "projects")))
    S("deploy_start", "Deploy Project", "Autonomous deploy: transfer, deps, systemd, nginx, health check",
      {"project_path": {"type": "string"}, "ssh_session_id": sid["session_id"],
       "remote_base": {"type": "string"}, "health_url": {"type": "string"},
       "port": {"type": "integer"}, "domain": {"type": "string"},
       "setup_nginx": {"type": "boolean"}, "setup_systemd": {"type": "boolean"},
       "install_deps": {"type": "boolean"}}, ["project_path"],
      permission="execute", category="deploy", timeout=600,
      handler=lambda a, c: deployment.deploy(
          task_id=c.get("run_id") or "tool", project_path=a["project_path"],
          ssh_session_id=a.get("ssh_session_id"), remote_base=a.get("remote_base", "/srv/m-agent"),
          health_url=a.get("health_url", ""), port=int(a.get("port", 8080)),
          domain=a.get("domain", ""), setup_nginx=bool(a.get("setup_nginx", True)),
          setup_systemd=bool(a.get("setup_systemd", True)), install_deps=bool(a.get("install_deps", True)),
          run_id=c.get("run_id")))
    S("deploy_rollback", "Deploy Rollback", "Roll back a deployment to its previous release",
      {"deployment_id": {"type": "string"}, "ssh_session_id": sid["session_id"], "health_url": {"type": "string"}},
      ["deployment_id"], permission="execute", category="deploy", timeout=180,
      handler=lambda a, c: deployment.rollback(a["deployment_id"], ssh_session_id=a.get("ssh_session_id"),
                                               health_url=a.get("health_url", ""), run_id=c.get("run_id")))
    S("deploy_health", "Deploy Health Check", "Perform a real HTTP health check",
      {"url": {"type": "string"}}, ["url"], permission="network", category="deploy",
      handler=lambda a, c: deployment.health_check(a["url"]))
    S("deploy_history", "Deploy History", "List deployment records",
      {"limit": {"type": "integer"}}, [], permission="read", category="deploy",
      handler=lambda a, c: {"deployments": [
          {"id": d.id, "status": d.status, "framework": d.framework, "url": d.url,
           "release": d.release, "remote_path": d.remote_path, "created_at": str(d.created_at)}
          for d in SessionLocal().query(__import__("app.database.models", fromlist=["Deployment"]).Deployment)
          .order_by(__import__("app.database.models", fromlist=["Deployment"]).Deployment.created_at.desc())
          .limit(int(a.get("limit", 20))).all()]})

    # ===== Multimodal / Vision / OCR =====
    S("media_ingest", "Ingest Media", "Register an image/document/audio/video and return real metadata",
      p_path, ["path"], permission="read", category="multimodal",
      handler=lambda a, c: multimodal.ingest(a["path"]))
    S("vision_analyze", "Vision Analyze", "Analyze an image with a verified vision-capable model",
      {**p_path, "prompt": {"type": "string"}, "model_id": {"type": "string"}, "tile": {"type": "boolean"}},
      ["path"], permission="network", category="multimodal", timeout=120,
      handler=lambda a, c: multimodal.analyze_image(a["path"], prompt=a.get("prompt", ""),
                                                    model_id=a.get("model_id"), tile=bool(a.get("tile", False)),
                                                    run_id=c.get("run_id")))
    S("ocr_extract", "OCR Extract", "Extract text via Tesseract or verified Vision model",
      {**p_path, "language": {"type": "string"}, "model_id": {"type": "string"}}, ["path"],
      permission="network", category="multimodal", timeout=120,
      handler=lambda a, c: multimodal.ocr(a["path"], language=a.get("language", "fas+eng"),
                                          model_id=a.get("model_id"), run_id=c.get("run_id")))
    S("multimodal_understand", "Understand Media", "Route any supported media to its real analyzer",
      {**p_path, "prompt": {"type": "string"}, "model_id": {"type": "string"}}, ["path"],
      permission="network", category="multimodal", timeout=120,
      handler=lambda a, c: multimodal.understand(a["path"], prompt=a.get("prompt", ""),
                                                 model_id=a.get("model_id"), run_id=c.get("run_id")))
    S("multimodal_capabilities", "Multimodal Capabilities", "Report real local/provider media capabilities",
      {}, [], permission="read", category="multimodal",
      handler=lambda a, c: multimodal.capability_report())
    S("ui_reconstruct", "Screenshot to Code", "Vision UI spec → real HTML/CSS → visual comparison loop",
      {"reference": p_path["path"], "project_name": {"type": "string"}, "model_id": {"type": "string"},
       "max_iterations": {"type": "integer"}, "time_budget": {"type": "integer"}}, ["reference"],
      permission="execute", category="multimodal", timeout=300,
      handler=lambda a, c: ui_reconstruct.run_loop(
          a["reference"], project_name=a.get("project_name", "ui-rebuild"),
          model_id=a.get("model_id"), max_iterations=int(a.get("max_iterations", 2)),
          time_budget=int(a.get("time_budget", 180)), run_id=c.get("run_id")))
    S("image_compare", "Compare Images", "Real pixel-level similarity between reference and screenshot",
      {"reference": p_path["path"], "screenshot": {"type": "string"}}, ["reference", "screenshot"],
      permission="read", category="multimodal",
      handler=lambda a, c: ui_reconstruct.compare_images(a["reference"], a["screenshot"]))

    # ===== Document Intelligence =====
    S("document_read", "Read Document", "Read PDF/DOCX/XLSX/PPTX/CSV/TXT with page/sheet/slide refs",
      p_path, ["path"], permission="read", category="documents",
      handler=lambda a, c: documents.read(a["path"]))
    S("document_tables", "Extract Tables", "Extract structured tables from spreadsheets/documents/PDFs",
      p_path, ["path"], permission="read", category="documents",
      handler=lambda a, c: {"tables": documents.extract_tables(a["path"])})
    S("document_facts", "Extract Facts", "Regex-based structured extraction with page/line citations",
      {**p_path, "patterns": {"type": "object"}}, ["path", "patterns"],
      permission="read", category="documents",
      handler=lambda a, c: documents.extract_facts(a["path"], a["patterns"]))
    S("document_search", "Search Documents", "Search text across documents with source/page refs",
      {"paths": {"type": "array", "items": {"type": "string"}}, "query": {"type": "string"}},
      ["paths", "query"], permission="read", category="documents",
      handler=lambda a, c: {"hits": documents.search(a["paths"], a["query"])})
    S("document_compare", "Compare Documents", "Real line diff and similarity score",
      {"path_a": p_path["path"], "path_b": {"type": "string"}}, ["path_a", "path_b"],
      permission="read", category="documents",
      handler=lambda a, c: documents.compare(a["path_a"], a["path_b"]))
    S("document_summarize", "Summarize Document", "Model-based or honest extractive summary with citations",
      {**p_path, "model_id": {"type": "string"}}, ["path"],
      permission="network", category="documents", timeout=120,
      handler=lambda a, c: documents.summarize(a["path"], model_id=a.get("model_id"), run_id=c.get("run_id")))
    S("document_write_xlsx", "Write Excel", "Create an XLSX workbook from rows",
      {"path": p_path["path"], "rows": {"type": "array", "items": {"type": "array"}}, "sheet": {"type": "string"}},
      ["path", "rows"], permission="write", category="documents",
      handler=lambda a, c: documents.write_xlsx(a["path"], a["rows"], sheet=a.get("sheet", "Sheet1")))
    S("document_edit_docx", "Edit DOCX", "Replace exact text in a DOCX document",
      {**p_path, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
      ["path", "old_text", "new_text"], permission="write", category="documents",
      handler=lambda a, c: documents.edit_docx(a["path"], a["old_text"], a["new_text"]))
    S("document_edit_xlsx", "Edit Excel Cell", "Set a cell value in an XLSX workbook",
      {**p_path, "cell": {"type": "string"}, "value": {"type": "string"}, "sheet": {"type": "string"}},
      ["path", "cell", "value"], permission="write", category="documents",
      handler=lambda a, c: documents.edit_xlsx(a["path"], a["cell"], a["value"], sheet=a.get("sheet")))

    # ===== Audio / Video =====
    S("media_capabilities", "Media Capabilities", "Check real ffprobe/ffmpeg/TTS/provider availability",
      {}, [], permission="read", category="media",
      handler=lambda a, c: media.capabilities())
    S("media_probe", "Media Metadata", "Read real audio/video duration, codecs, dimensions",
      p_path, ["path"], permission="read", category="media",
      handler=lambda a, c: media.probe(a["path"]))
    S("media_frames", "Extract Video Frames", "Extract real frames from a video via ffmpeg",
      {**p_path, "count": {"type": "integer"}, "dest": {"type": "string"}}, ["path"],
      permission="write", category="media", timeout=180,
      handler=lambda a, c: media.extract_frames(a["path"], count=int(a.get("count", 6)),
                                                dest=a.get("dest", "outputs/frames")))
    S("media_subtitles", "Extract Subtitles", "Extract embedded subtitle stream via ffmpeg",
      p_path, ["path"], permission="read", category="media", timeout=90,
      handler=lambda a, c: media.extract_subtitles(a["path"]))
    S("audio_transcribe", "Transcribe Audio", "Real STT via audio-capable provider model",
      {**p_path, "model_id": {"type": "string"}, "language": {"type": "string"}}, ["path"],
      permission="network", category="media", timeout=180,
      handler=lambda a, c: media.transcribe(a["path"], model_id=a.get("model_id"),
                                            language=a.get("language", "auto")))
    S("text_to_speech", "Text to Speech", "Real TTS via local espeak or provider speech endpoint",
      {"text": {"type": "string"}, "dest": {"type": "string"}, "model_id": {"type": "string"}}, ["text"],
      permission="write", category="media", timeout=120,
      handler=lambda a, c: media.text_to_speech(a["text"], dest=a.get("dest", "outputs/speech.wav"),
                                                model_id=a.get("model_id")))

    # ===== Browser Automation extras =====
    from app.browser.adapter import browser
    S("browser_submit_form", "Submit Form", "Real HTTP GET/POST form submission with multipart upload support",
      {"action": {"type": "string"}, "fields": {"type": "object"}, "method": {"type": "string"},
       "tab_id": {"type": "string"}}, ["action"], permission="network", category="browser", timeout=45,
      handler=lambda a, c: browser.submit_form(a["action"], a.get("fields") or {},
                                               method=a.get("method", "POST"), tab_id=a.get("tab_id")))
    S("browser_performance", "Page Performance", "Measure real TTFB, total latency and payload size",
      {"url": {"type": "string"}}, ["url"], permission="network", category="browser", timeout=30,
      handler=lambda a, c: browser.performance_metrics(a["url"]))

    # ===== Research Engine =====
    S("research_run", "Autonomous Research", "Multi-source research with source scoring, contradictions & citations",
      {"query": {"type": "string"}, "depth": {"type": "integer"}, "backend": {"type": "string"}}, ["query"],
      permission="network", category="research", timeout=180,
      handler=lambda a, c: research.run(a["query"], depth=int(a.get("depth", 2)),
                                        backend=a.get("backend", "auto"), run_id=c.get("run_id"),
                                        project_id=c.get("project_id")))

    # ===== Project Intelligence =====
    S("project_analyze", "Project Analysis", "Analyze framework, structure, deps, git, tests, quality & secrets",
      {"path": {"type": "string"}, "run_tests": {"type": "boolean"}}, [],
      permission="read", category="project", timeout=180,
      handler=lambda a, c: intelligence.analyze(a.get("path", "projects"),
                                                run_tests=bool(a.get("run_tests", True)), run_id=c.get("run_id")))
    S("project_fleet_health", "All Projects Health", "Analyze every isolated project",
      {"run_tests": {"type": "boolean"}}, [], permission="read", category="project", timeout=300,
      handler=lambda a, c: {"projects": intelligence.cross_project(
          run_tests=bool(a.get("run_tests", False)), run_id=c.get("run_id"))})

    # ===== Self-Diagnostics & Capability Registry =====
    S("diagnostics_run", "Self Diagnostics", "Check all subsystems and apply safe autonomous recovery",
      {"allowed": {"type": "boolean"}}, [], permission="execute", category="diagnostics", timeout=180,
      handler=lambda a, c: diagnostics.diagnose_and_recover(allowed=bool(a.get("allowed", True)),
                                                            run_id=c.get("run_id")))
    S("capability_probe_model", "Probe Model Capabilities", "Actually test vision/tools/streaming for a model",
      {"model_id": {"type": "string"}}, ["model_id"], permission="network", category="capabilities", timeout=120,
      handler=lambda a, c: _probe_model_async(str(a["model_id"])))
    S("capability_list", "List Model Capabilities", "List configured models with capability flags",
      {}, [], permission="read", category="capabilities",
      handler=lambda a, c: {"models": [
          {"id": m.id, "model_id": m.model_id, "display_name": m.display_name,
           "status": m.status, "capabilities": m.capabilities}
          for m in SessionLocal().query(ModelConfig).all()]})

    async def _probe_model_async(mid: str):
        with SessionLocal() as db:
            m = db.get(ModelConfig, mid)
            if not m: raise KeyError("Model not found")
            return await probe_model(db, m)

