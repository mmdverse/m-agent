"""Expansion REST API: Connections, SSH, GitHub, Deployment, Multimodal, Documents,
Media, Research, Project Intelligence, Diagnostics, Capability Registry, Operation Monitor.

No secret values are ever returned by these endpoints.
"""
from __future__ import annotations
import uuid
from fastapi import APIRouter
from typing import Any
from pydantic import BaseModel
from app.api.deps import api_error
from app.core.credentials import credentials
from app.core.security import check_permission, deobfuscate_key, obfuscate_key
from app.database.models import Connection, Deployment, MediaAsset, ModelConfig, SessionLocal, utcnow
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

router = APIRouter(prefix="/api", tags=["expansion"])


def _safe_conn(c: Connection) -> dict:
    return {"id": c.id, "kind": c.kind, "name": c.name, "host": c.host, "port": c.port,
            "username": c.username, "secret_kind": c.secret_kind,
            "has_secret": bool(c.secret_enc), "enabled": c.enabled,
            "created_at": c.created_at}


# ===== Credentials / Connections =====
@router.get("/credentials/status")
def chat_credentials_status(run_id: str | None = None, conversation_id: str | None = None):
    b = credentials.get(run_id, conversation_id)
    return {"summary": b.sanitized_summary() if b else {"credentials": {}}}


class IssueReq(BaseModel):
    message: str


@router.post("/credentials/issue")
def chat_credentials_issue(req: IssueReq):
    """Extract credentials from user-provided text into ephemeral backend memory;
    returns only opaque references and non-secret metadata (never raw secrets)."""
    run_id = "ephemeral-" + uuid.uuid4().hex[:12]
    clean, bundle = credentials.extract(req.message, run_id=run_id)
    return {"run_id": run_id, "sanitized_message": clean,
            "summary": bundle.sanitized_summary(),
            "refs": {k: "ref:" + v for k, v in bundle.refs.items()}}


@router.delete("/credentials")
def chat_credentials_purge(run_id: str | None = None, conversation_id: str | None = None):
    return {"purged": credentials.purge(run_id=run_id, conversation_id=conversation_id)}


class ConnectionReq(BaseModel):
    kind: str  # ssh | github
    name: str = ""
    host: str = ""
    port: int = 22
    username: str = ""
    secret_kind: str = "ssh_password"  # ssh_password | ssh_private_key | github_token
    secret: str = ""
    confirm_save: bool = False


@router.get("/connections")
def list_connections():
    with SessionLocal() as db:
        return {"connections": [_safe_conn(c) for c in db.query(Connection).all()]}


@router.post("/connections")
def create_connection(req: ConnectionReq):
    if not req.confirm_save:
        raise api_error(PermissionError("Permanent credential storage requires explicit confirm_save=true"))
    if req.kind not in ("ssh", "github") or not req.secret:
        raise api_error(ValueError("kind must be ssh/github and secret is required"))
    cid = "conn-" + uuid.uuid4().hex[:12]
    with SessionLocal() as db:
        c = Connection(id=cid, kind=req.kind, name=req.name or f"{req.kind}-{cid[-4:]}",
                       host=req.host, port=req.port, username=req.username,
                       secret_kind=req.secret_kind, secret_enc=obfuscate_key(req.secret),
                       enabled=True)
        db.add(c)
        db.commit()
        db.refresh(c)
        return _safe_conn(c)


@router.delete("/connections/{conn_id}")
def delete_connection(conn_id: str):
    with SessionLocal() as db:
        c = db.get(Connection, conn_id)
        if not c: return {"deleted": False}
        db.delete(c); db.commit()
        return {"deleted": True}


# ===== SSH / Remote Terminal =====
class SSHConnectReq(BaseModel):
    host: str
    username: str
    port: int = 22
    password_ref: str = ""
    key_ref: str = ""
    passphrase_ref: str = ""
    saved_connection_id: str | None = None
    timeout: int = 12
    retries: int = 1


@router.get("/ssh/sessions")
def ssh_sessions():
    return {"sessions": ssh.list_sessions()}


@router.post("/ssh/connect")
def ssh_connect(req: SSHConnectReq):
    try:
        return ssh.connect(host=req.host, username=req.username, port=req.port,
                           password_ref=req.password_ref, key_ref=req.key_ref,
                           passphrase_ref=req.passphrase_ref,
                           saved_connection_id=req.saved_connection_id,
                           timeout=req.timeout, retries=req.retries)
    except Exception as e:
        raise api_error(e)


class SSHExecReq(BaseModel):
    session_id: str | None = None
    command: str
    timeout: int = 60
    authorized_destructive: bool = False


@router.post("/ssh/exec")
async def ssh_exec(req: SSHExecReq):
    import asyncio
    try:
        return await asyncio.to_thread(lambda: ssh.exec(
            req.session_id, req.command, timeout=req.timeout,
            authorized_destructive=req.authorized_destructive))
    except Exception as e:
        raise api_error(e)


@router.post("/ssh/disconnect")
def ssh_disconnect(session_id: str):
    return {"disconnected": ssh.disconnect(session_id)}


@router.post("/ssh/reconnect")
def ssh_reconnect(session_id: str, password_ref: str = "", key_ref: str = ""):
    try: return ssh.reconnect(session_id, password_ref=password_ref, key_ref=key_ref)
    except Exception as e: raise api_error(e)


@router.get("/ssh/system")
def ssh_system(session_id: str | None = None):
    try: return ssh.system_info(session_id)
    except Exception as e: raise api_error(e)


@router.get("/ssh/processes")
def ssh_processes(session_id: str | None = None):
    try: return {"processes": ssh.processes(session_id)}
    except Exception as e: raise api_error(e)


@router.get("/ssh/ports")
def ssh_ports(session_id: str | None = None):
    try: return {"ports": ssh.open_ports(session_id)}
    except Exception as e: raise api_error(e)


@router.get("/ssh/history")
def ssh_history(limit: int = 50):
    return {"history": ssh.history(limit)}


class SFTPReq(BaseModel):
    session_id: str | None = None
    local_path: str
    remote_path: str


@router.post("/ssh/upload")
async def ssh_upload(req: SFTPReq):
    import asyncio
    try: return await asyncio.to_thread(lambda: ssh.sftp_upload(req.local_path, req.remote_path, session_id=req.session_id))
    except Exception as e: raise api_error(e)


@router.post("/ssh/download")
async def ssh_download(req: SFTPReq):
    import asyncio
    try: return await asyncio.to_thread(lambda: ssh.sftp_download(req.remote_path, req.local_path, session_id=req.session_id))
    except Exception as e: raise api_error(e)


# ===== GitHub =====
class GitHubReq(BaseModel):
    token_ref: str = ""
    saved_connection_id: str | None = None
    name: str = ""
    private: bool = False
    repo: str = ""
    title: str = ""
    head: str = ""
    base: str = "main"
    cwd: str = "projects"
    message: str = "m-agent update"
    remote: str = "origin"
    branch: str = ""
    repo_url: str = ""
    target: str = "projects/cloned"


@router.post("/github/whoami")
async def github_whoami(req: GitHubReq):
    try: return await git.whoami(req.token_ref, req.saved_connection_id)
    except Exception as e: raise api_error(e)


@router.get("/github/repos")
async def github_repos(token_ref: str = "", saved_connection_id: str | None = None):
    try: return {"repos": await git.list_repos(token_ref, saved_connection_id)}
    except Exception as e: raise api_error(e)


@router.post("/github/repos")
async def github_create_repo(req: GitHubReq):
    try: return await git.create_repo(req.name, private=req.private, token_ref=req.token_ref,
                                      saved_connection_id=req.saved_connection_id)
    except Exception as e: raise api_error(e)


@router.post("/github/pr")
async def github_pr(req: GitHubReq):
    try: return await git.create_pr(req.repo, req.title, req.head, req.base,
                                    token_ref=req.token_ref, saved_connection_id=req.saved_connection_id)
    except Exception as e: raise api_error(e)


@router.get("/github/actions")
async def github_actions(repo: str, token_ref: str = "", saved_connection_id: str | None = None):
    try: return {"runs": await git.actions(repo, token_ref=token_ref, saved_connection_id=saved_connection_id)}
    except Exception as e: raise api_error(e)


@router.get("/git/status")
async def git_status(cwd: str = "projects"):
    try: return await git.status(cwd)
    except Exception as e: raise api_error(e)


@router.get("/git/scan-secrets")
def git_scan_secrets(cwd: str = "projects"):
    return git.scan_secrets(cwd)


@router.post("/git/commit")
async def git_commit(req: GitHubReq):
    try: return await git.commit_all(req.message, cwd=req.cwd)
    except Exception as e: raise api_error(e)


@router.post("/git/push")
async def git_push(req: GitHubReq):
    try: return await git.push(cwd=req.cwd, remote=req.remote, branch=req.branch,
                               token_ref=req.token_ref, saved_connection_id=req.saved_connection_id)
    except Exception as e: raise api_error(e)


@router.post("/git/clone")
async def git_clone(req: GitHubReq):
    try: return await git.clone(req.repo_url, target=req.target, token_ref=req.token_ref,
                                saved_connection_id=req.saved_connection_id)
    except Exception as e: raise api_error(e)


@router.post("/git/pull")
async def git_pull(req: GitHubReq):
    try: return await git.pull(req.cwd, req.token_ref, req.saved_connection_id)
    except Exception as e: raise api_error(e)


# ===== Deployment =====
@router.get("/deploy/detect")
def deploy_detect(path: str = "projects"):
    try: return deployment.detect_project(path)
    except Exception as e: raise api_error(e)


class DeployReq(BaseModel):
    project_path: str
    ssh_session_id: str | None = None
    remote_base: str = "/srv/m-agent"
    health_url: str = ""
    port: int = 8080
    domain: str = ""
    setup_nginx: bool = True
    setup_systemd: bool = True
    install_deps: bool = True


@router.post("/deploy")
async def deploy_start(req: DeployReq):
    try:
        return await deployment.deploy(
            task_id="api-" + uuid.uuid4().hex[:8], project_path=req.project_path,
            ssh_session_id=req.ssh_session_id, remote_base=req.remote_base,
            health_url=req.health_url, port=req.port, domain=req.domain,
            setup_nginx=req.setup_nginx, setup_systemd=req.setup_systemd,
            install_deps=req.install_deps)
    except Exception as e: raise api_error(e)


class RollbackReq(BaseModel):
    ssh_session_id: str | None = None
    health_url: str = ""


@router.post("/deploy/{deployment_id}/rollback")
async def deploy_rollback(deployment_id: str, req: RollbackReq | None = None):
    req = req or RollbackReq()
    try: return await deployment.rollback(deployment_id, ssh_session_id=req.ssh_session_id, health_url=req.health_url)
    except Exception as e: raise api_error(e)


@router.get("/deploy")
def deploy_history(limit: int = 30):
    with SessionLocal() as db:
        rows = db.query(Deployment).order_by(Deployment.created_at.desc()).limit(limit).all()
        return {"deployments": [{"id": d.id, "status": d.status, "framework": d.framework,
                                 "project_path": d.project_path, "remote_path": d.remote_path,
                                 "release": d.release, "previous_release": d.previous_release,
                                 "url": d.url, "health_check": d.health_check, "error": d.error,
                                 "logs": d.logs, "rollback_info": d.rollback_info,
                                 "created_at": d.created_at, "finished_at": d.finished_at} for d in rows]}


@router.get("/deploy/health")
async def deploy_health(url: str):
    try: return await deployment.health_check(url)
    except Exception as e: raise api_error(e)


# ===== Multimodal / Vision / OCR / Documents / Media =====
@router.get("/multimodal/media")
def list_media(limit: int = 50):
    with SessionLocal() as db:
        return {"media": [{"id": m.id, "path": m.path, "media_type": m.media_type,
                           "mime_type": m.mime_type, "size": m.size, "metadata": m.metadata_json}
                          for m in db.query(MediaAsset).order_by(MediaAsset.created_at.desc()).limit(limit).all()]}


@router.get("/multimodal/capabilities")
def multimodal_capabilities():
    return multimodal.capability_report()


class MediaActionReq(BaseModel):
    path: str = ""
    reference: str = ""
    prompt: str = ""
    model_id: str | None = None
    language: str = "fas+eng"
    tile: bool = False
    project_name: str = "ui-rebuild"
    max_iterations: int = 2
    count: int = 6
    text: str = ""
    dest: str = ""


@router.post("/multimodal/ingest")
def media_ingest(req: MediaActionReq):
    try: return multimodal.ingest(req.path)
    except Exception as e: raise api_error(e)


@router.post("/multimodal/vision")
async def vision_analyze(req: MediaActionReq):
    try: return await multimodal.analyze_image(req.path, prompt=req.prompt, model_id=req.model_id, tile=req.tile)
    except Exception as e: raise api_error(e)


@router.post("/multimodal/ocr")
async def ocr(req: MediaActionReq):
    try: return await multimodal.ocr(req.path, language=req.language, model_id=req.model_id)
    except Exception as e: raise api_error(e)


@router.post("/multimodal/ui-reconstruct")
async def ui_reconstruct_api(req: MediaActionReq):
    try: return await ui_reconstruct.run_loop(req.reference or req.path, project_name=req.project_name,
                                               model_id=req.model_id, max_iterations=req.max_iterations)
    except Exception as e: raise api_error(e)


@router.post("/multimodal/image-compare")
def image_compare(reference: str, screenshot: str):
    try: return ui_reconstruct.compare_images(reference, screenshot)
    except Exception as e: raise api_error(e)


@router.get("/documents/read")
def document_read(path: str):
    try: return documents.read(path)
    except Exception as e: raise api_error(e)


@router.get("/documents/tables")
def document_tables(path: str):
    try: return {"tables": documents.extract_tables(path)}
    except Exception as e: raise api_error(e)


class DocSearchReq(BaseModel):
    paths: list[str]
    query: str


class ResearchReq(BaseModel):
    query: str
    depth: int = 2
    backend: str = "auto"


@router.post("/documents/search")
def document_search(req: DocSearchReq):
    try: return {"hits": documents.search(req.paths, req.query)}
    except Exception as e: raise api_error(e)


class DocEditReq(BaseModel):
    path: str
    old_text: str = ""
    new_text: str = ""
    cell: str = ""
    value: str = ""
    sheet: str | None = None
    rows: list[list[Any]] = []
    model_id: str | None = None
    patterns: dict[str, str] = {}


@router.post("/documents/edit-docx")
def document_edit_docx(req: DocEditReq):
    try: return documents.edit_docx(req.path, req.old_text, req.new_text)
    except Exception as e: raise api_error(e)


@router.post("/documents/edit-xlsx")
def document_edit_xlsx(req: DocEditReq):
    try: return documents.edit_xlsx(req.path, req.cell, req.value, sheet=req.sheet)
    except Exception as e: raise api_error(e)


@router.post("/documents/write-xlsx")
def document_write_xlsx(req: DocEditReq):
    try: return documents.write_xlsx(req.path, req.rows, sheet=req.sheet or "Sheet1")
    except Exception as e: raise api_error(e)


@router.post("/documents/facts")
def document_facts(req: DocEditReq):
    try: return documents.extract_facts(req.path, req.patterns)
    except Exception as e: raise api_error(e)


@router.post("/documents/summarize")
async def document_summarize(req: DocEditReq):
    try: return await documents.summarize(req.path, model_id=req.model_id)
    except Exception as e: raise api_error(e)


@router.get("/documents/compare")
def document_compare(path_a: str, path_b: str):
    try: return documents.compare(path_a, path_b)
    except Exception as e: raise api_error(e)


@router.get("/media/capabilities")
def media_capabilities():
    return media.capabilities()


@router.get("/media/probe")
def media_probe(path: str):
    try: return media.probe(path)
    except Exception as e: raise api_error(e)


@router.post("/media/frames")
def media_frames(req: MediaActionReq):
    try: return media.extract_frames(req.path, count=req.count, dest=req.dest or "outputs/frames")
    except Exception as e: raise api_error(e)


@router.post("/media/transcribe")
async def media_transcribe(req: MediaActionReq):
    try: return await media.transcribe(req.path, model_id=req.model_id, language=req.language)
    except Exception as e: raise api_error(e)


@router.post("/media/tts")
async def media_tts(req: MediaActionReq):
    try: return await media.text_to_speech(req.text, dest=req.dest or "outputs/speech.wav", model_id=req.model_id)
    except Exception as e: raise api_error(e)


# ===== Research / Projects / Diagnostics / Capabilities =====
@router.post("/research")
async def research_run(req: ResearchReq):
    try: return await research.run(req.query, depth=req.depth, backend=req.backend)
    except Exception as e: raise api_error(e)


@router.get("/intelligence")
def project_intelligence(path: str = "projects", run_tests: bool = True):
    try: return intelligence.analyze(path, run_tests=run_tests)
    except Exception as e: raise api_error(e)


@router.get("/intelligence/all")
def projects_intelligence_all(run_tests: bool = False):
    return {"projects": intelligence.cross_project(run_tests=run_tests)}


@router.get("/diagnostics")
async def diagnostics_check():
    return await diagnostics.full_check()


@router.post("/diagnostics/recover")
async def diagnostics_recover(allowed: bool = True):
    return await diagnostics.diagnose_and_recover(allowed=allowed)


@router.get("/capabilities")
def capabilities_list():
    from app.database.models import ModelConfig
    with SessionLocal() as db:
        return {"models": [{"id": m.id, "model_id": m.model_id, "display_name": m.display_name,
                            "status": m.status, "capabilities": m.capabilities}
                           for m in db.query(ModelConfig).all()],
                "multimodal": multimodal.capability_report(),
                "media": media.capabilities()}


@router.post("/capabilities/probe/{model_id}")
async def capabilities_probe(model_id: str):
    try:
        with SessionLocal() as db:
            m = db.get(ModelConfig, model_id)
            if not m: raise KeyError("Model not found")
            return await probe_model(db, m)
    except Exception as e: raise api_error(e)


# ===== Unified Operation Monitor =====
@router.get("/operations")
def operations(limit: int = 40):
    from app.database.models import Task, ExecutionLog
    with SessionLocal() as db:
        tasks = db.query(Task).order_by(Task.created_at.desc()).limit(limit).all()
        return {
            "running": [{"id": t.id, "status": t.status, "request": t.request[:200],
                         "created_at": t.created_at} for t in tasks if t.status in ("queued", "planning", "running")],
            "recent": [{"id": t.id, "status": t.status, "request": t.request[:200],
                        "error": t.error[:200], "created_at": t.created_at,
                        "finished_at": t.finished_at} for t in tasks],
            "ssh_sessions": ssh.list_sessions(),
            "deployments": db.query(Deployment).count(),
            "credentials": credentials.get(None).sanitized_summary() if credentials.get(None) else {"credentials": {}},
            "logs": [{"id": l.id, "message": l.message, "component": l.component,
                      "level": l.level, "created_at": l.created_at}
                     for l in db.query(ExecutionLog).order_by(ExecutionLog.id.desc()).limit(25).all()],
        }


@router.post("/operations/{run_id}/stop")
def operations_stop(run_id: str):
    from app.agent.orchestrator import orchestrator
    return {"stopped": orchestrator.stop(run_id)}
