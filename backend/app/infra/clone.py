"""Live filesystem/Git inspection and stale clone-record cleanup.

A database row, a memory, or an earlier chat message is not proof that a
repository exists.  The helpers in this module inspect the destination itself
and are shared by the Git tool, the terminal, and the agent prompt builder.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit


# Options which consume the following argv item in common git-clone forms.
_VALUE_OPTIONS = {
    "-b", "--branch", "-o", "--origin", "-u", "--upload-pack", "-c", "--config",
    "--depth", "--deepen", "--shallow-since", "--shallow-exclude", "--reference",
    "--reference-if-able", "--separate-git-dir", "--template", "--revision", "--filter",
}


def clean_repo_url(value: Any) -> str:
    """Remove chat punctuation without changing the repository path itself."""
    return str(value or "").strip().strip("`\"'<>").rstrip(".,؛;،!?؟")


def repository_name(repo_url: str) -> str:
    """Return a safe default directory name for HTTP, SSH, or local Git URLs."""
    value = clean_repo_url(repo_url).rstrip("/")
    value = value.split("#", 1)[0].split("?", 1)[0]
    value = re.sub(r"^[a-z][a-z0-9+.-]*://[^/@]+@", "", value, flags=re.I)
    value = re.sub(r"^[^/@\s]+@[^/:\s]+:", "", value)
    name = value.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    if name.lower().endswith(".git"):
        name = name[:-4]
    # A repository name is a path component, never arbitrary shell/path input.
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", name).strip("._")
    return name or "repository"


def normalize_repo_url(repo_url: str) -> str:
    """Compare remotes without credentials, scheme aliases, or a .git suffix."""
    value = clean_repo_url(repo_url).rstrip("/")
    value = re.sub(r"^([a-z][a-z0-9+.-]*://)[^/@]+@", r"\1", value, flags=re.I)
    value = re.sub(r"^[^/@\s]+@([^/:\s]+):", r"https://\1/", value)
    value = re.sub(r"^(?:ssh|git)://", "https://", value, flags=re.I)
    if value.startswith("file://"):
        value = unquote(urlsplit(value).path)
    value = value.rstrip("/")
    if value.lower().endswith(".git"):
        value = value[:-4]
    return value.lower()


def parse_clone_command(command: str, cwd: Path) -> dict[str, Any] | None:
    """Parse ordinary ``git clone [options] URL [directory]`` commands.

    Unsupported shapes are left to the real terminal engine; preflight must not
    rewrite or reject a command by guessing.
    """
    try:
        tokens = shlex.split(str(command or ""))
    except ValueError:
        return None
    if len(tokens) < 3 or tokens[0] != "git" or tokens[1] != "clone":
        return None
    positional: list[str] = []
    i = 2
    while i < len(tokens):
        token = tokens[i]
        if token == "--":
            positional.extend(tokens[i + 1:])
            break
        if token in _VALUE_OPTIONS:
            i += 2
            continue
        if token.startswith("-"):
            i += 1
            continue
        positional.append(token)
        i += 1
    if not positional or len(positional) > 2:
        return None
    repo_url = clean_repo_url(positional[0])
    target = positional[1] if len(positional) > 1 else repository_name(repo_url)
    if not target:
        return None
    destination = Path(target) if Path(target).is_absolute() else Path(cwd) / target
    return {"repo_url": repo_url, "target": target, "destination": destination.resolve()}


def inspect_repository(destination: Path, repo_url: str) -> dict[str, Any]:
    """Inspect one destination and compare its actual ``origin`` with repo_url."""
    destination = destination.resolve()
    state: dict[str, Any] = {"destination": destination, "exists": destination.exists()}
    if not destination.exists():
        return state
    if not destination.is_dir():
        state["not_a_repo"] = True
        return state
    if not (destination / ".git").exists():
        if any(destination.iterdir()):
            state["not_a_repo"] = True
        else:
            state["empty"] = True
        return state
    try:
        valid = subprocess.run(
            ["git", "-C", str(destination), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, timeout=8, check=False,
        )
        if valid.returncode != 0 or valid.stdout.strip() != "true":
            state["not_a_repo"] = True
            state["inspection_error"] = (valid.stderr or valid.stdout or "not a usable Git worktree").strip()[:200]
            return state
        proc = subprocess.run(
            ["git", "-C", str(destination), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=8, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        state["inspection_error"] = str(exc)[:200]
        return state
    if proc.returncode != 0:
        state["inspection_error"] = (proc.stderr or proc.stdout or "git remote inspection failed").strip()[:200]
        return state
    remote = (proc.stdout or proc.stderr).strip()
    state["remote"] = remote
    state["same_repo"] = normalize_repo_url(remote) == normalize_repo_url(repo_url)
    state["different_repo"] = not state["same_repo"]
    return state


def inspect_existing_clone(command: str, cwd: Path, workspace: Path) -> dict[str, Any] | None:
    """Return live destination state for an inspectable clone command.

    A missing destination returns None so the real Git command can perform the
    clone.  An existing empty directory also returns None because Git supports
    cloning into it.  Existing files and non-empty non-repositories are returned
    as failures instead of being overwritten.
    """
    parsed = parse_clone_command(command, cwd)
    if not parsed:
        return None
    destination: Path = parsed["destination"]
    workspace = workspace.resolve()
    if destination != workspace and workspace not in destination.parents:
        return None
    if not destination.exists():
        return None
    state = inspect_repository(destination, parsed["repo_url"])
    if state.get("empty"):
        return None
    return {**parsed, **state}


def prepare_clone_command(command: str, cwd: Path, workspace: Path) -> dict[str, Any] | None:
    """Inspect a clone command once, including state needed by job cleanup.

    ``state`` is None when Git is allowed to perform the clone (a missing or
    empty destination).  The returned destination flags let foreground and
    background execution remove only partial output created by a failed clone.
    """
    parsed = parse_clone_command(command, cwd)
    if not parsed:
        return None
    destination: Path = parsed["destination"]
    workspace = workspace.resolve()
    if destination != workspace and workspace not in destination.parents:
        return None
    existed = destination.exists()
    empty = False
    if existed and destination.is_dir():
        try:
            empty = not any(destination.iterdir())
        except OSError:
            pass
    state = inspect_existing_clone(command, cwd, workspace)
    if state is None:
        # A missing directory, and especially an emptied former repository, must
        # not leave stale Project/Memory/FileRecord/Conversation/Task claims.
        try:
            reconcile_missing_clone_records(destination, allow_existing=empty)
        except Exception:
            # Live cloning remains possible during a database outage.  The next
            # workspace reconciliation can retry the best-effort cleanup.
            pass
    return {
        **parsed,
        "destination_existed": existed,
        "destination_empty": empty,
        "state": state,
    }


def clone_decision_result(state: dict[str, Any], destination: Path,
                          workspace: Path) -> dict[str, Any] | None:
    """Return an early terminal/job result for an existing destination."""
    if not state:
        return None
    try:
        display_path = destination.relative_to(workspace.resolve())
    except ValueError:
        display_path = destination
    if state.get("same_repo"):
        return {
            "status": "completed", "exit_code": 0,
            "output": f"Repository already cloned at {display_path}; no changes made.",
            "error": "", "already_cloned": True,
            "metadata": {
                "clone_path": str(display_path), "clone_verified": True,
                "remote": normalize_repo_url(state.get("remote", "")),
            },
        }
    if state.get("inspection_error"):
        reason = f"Could not verify the existing Git repository: {state['inspection_error']}"
    else:
        reason = ("Destination already exists and is not an empty Git repository"
                  if state.get("not_a_repo") else
                  "Destination already exists and belongs to a different repository")
    return {
        "status": "failed", "exit_code": 1,
        "output": f"{reason}: {display_path}; refusing to overwrite it.",
        "error": f"{reason}: {display_path}", "already_cloned": False,
    }


def reconcile_missing_clone_records(destination: Path, *, allow_existing: bool = False) -> dict[str, int]:
    """Remove database-only project state when its destination is really absent.

    This is intentionally targeted to the clone destination.  A clone request
    must not wipe unrelated projects.  Project-scoped memories and file indexes
    are removed explicitly because SQLite's SET NULL/cascade behavior would
    otherwise leave stale claims available to later chats.
    """
    from sqlalchemy import or_
    from app.core import config
    from app.database.models import (
        Conversation, FileRecord, Memory, Project, SessionLocal, Task,
    )

    destination = destination.resolve()
    result = {"projects": 0, "memories": 0, "file_records": 0}
    if destination.exists() and not allow_existing:
        return result
    workspace = config.WORKSPACE_DIR.resolve()
    try:
        relative = destination.relative_to(workspace).as_posix()
    except ValueError:
        return result
    expected_paths = {str(destination), relative, f"projects/{destination.name}"}
    prefix = str(destination).rstrip(os.sep) + os.sep
    like_prefix = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with SessionLocal() as db:
        projects = []
        for project in db.query(Project).all():
            raw_root = str(project.root_path or "")
            root = Path(raw_root)
            if not root.is_absolute():
                root = workspace / root
            try:
                same_root = root.resolve() == destination
            except OSError:
                same_root = False
            # Match the exact root, or a same-named row whose root is already
            # missing.  Never steal a valid project with a different root.
            if same_root or raw_root in expected_paths or (project.name == destination.name and not root.exists()):
                projects.append(project)
        for project in projects:
            result["memories"] += db.query(Memory).filter(Memory.project_id == project.id).delete(
                synchronize_session=False)
            result["file_records"] += db.query(FileRecord).filter(FileRecord.project_id == project.id).delete(
                synchronize_session=False)
            db.query(Conversation).filter(Conversation.project_id == project.id).update(
                {Conversation.project_id: None}, synchronize_session=False)
            db.query(Task).filter(Task.project_id == project.id).update(
                {Task.project_id: None}, synchronize_session=False)
            db.delete(project)
            result["projects"] += 1
        # Also clean file rows with no project association, including descendants.
        result["file_records"] += db.query(FileRecord).filter(or_(
            FileRecord.abs_path == str(destination),
            FileRecord.abs_path.like(like_prefix, escape="\\"),
        )).delete(synchronize_session=False)
        db.commit()
    return result
