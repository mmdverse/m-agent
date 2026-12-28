"""Real Git & GitHub engine: local git subprocess + GitHub REST API, secret-safe auth."""
from __future__ import annotations
import asyncio, json, os, re, subprocess, uuid
from pathlib import Path
from typing import Any
import httpx
from app.core import config
from app.core.credentials import credentials
from app.core.events import events
from app.core.security import redact_secrets
from app.database.models import Connection, SessionLocal

GITHUB_API = os.getenv("M_AGENT_GITHUB_API", "https://api.github.com").rstrip("/")
ASKPASS_SCRIPT = config.CONFIG_DIR / "git_askpass.py"
ASKPASS_SCRIPT.write_text(
    "import os, sys\n"
    "prompt = sys.argv[1] if len(sys.argv) > 1 else ''\n"
    "if 'Username' in prompt: print('x-access-token')\n"
    "else: print(os.environ.get('M_AGENT_GIT_TOKEN', ''))\n",
    encoding="utf-8")

SECRET_FILE_RE = re.compile(r"(?i)(^|/)\.env(\..+)?$|(?:\.pem|\.key|id_rsa|id_ed25519|credentials\.json|secrets\.json)$|^.*/(\.ssh|\.aws|\.gnupg)/")
SECRET_CONTENT_RE = re.compile(
    r"(?i)(-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{20,}\b|"
    r"\bsk-[A-Za-z0-9_\-]{16,}\b|(?:password|passwd|api[_-]?key|secret)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{8,})")


class GitError(Exception):
    pass


class GitEngine:
    @staticmethod
    def project_dir(path: str = "") -> Path:
        from app.files.manager import files
        p = files.resolve(path or "projects", must_exist=True)
        if p.is_file(): p = p.parent
        if (p / ".git").exists(): return p
        # Find nearest git repo inside workspace
        for parent in [p] + list(p.parents):
            if config.WORKSPACE_DIR.resolve() in parent.parents or parent == config.WORKSPACE_DIR.resolve():
                if (parent / ".git").exists(): return parent
        return p

    @staticmethod
    def resolve_token(token_ref: str = "", saved_connection_id: str | None = None) -> str:
        token = credentials.resolve(token_ref) if token_ref else ""
        if not token and saved_connection_id:
            with SessionLocal() as db:
                c = db.get(Connection, saved_connection_id)
                if c and c.kind == "github":
                    from app.core.security import deobfuscate_key
                    token = deobfuscate_key(c.secret_enc)
        return token

    async def run(self, args: list[str], *, cwd: str = ".", token: str = "",
                  timeout: int = 120, run_id: str | None = None) -> dict:
        directory = str(self.project_dir(cwd))
        env = {k: v for k, v in os.environ.items()
               if not any(s in k.upper() for s in config.SECRET_ENV_KEYS)}
        env["GIT_TERMINAL_PROMPT"] = "0"
        if token:
            env["M_AGENT_GIT_TOKEN"] = token
            env["GIT_ASKPASS"] = str(ASKPASS_SCRIPT)
        cmd = ["git"] + args
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=directory, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            raw, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            raise GitError("Git command timed out")
        output = redact_secrets(raw.decode("utf-8", errors="replace"))
        for s in credentials._active_secrets:
            if s: output = output.replace(s, "***REDACTED***")
        return {"command": "git " + " ".join(args), "output": config.limit_output(output),
                "exit_code": proc.returncode, "status": "completed" if proc.returncode == 0 else "failed"}

    async def api(self, method: str, path: str, *, token: str, body: dict | None = None) -> dict:
        if not token: raise GitError("GitHub token is required")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "m-agent-local"}
        api_base = os.getenv("M_AGENT_GITHUB_API", GITHUB_API).rstrip("/")
        async with httpx.AsyncClient(timeout=25) as client:
            r = await client.request(method, api_base + path, headers=headers, json=body)
        text = r.text
        for s in credentials._active_secrets:
            if s: text = text.replace(s, "***REDACTED***")
        if r.status_code >= 400:
            raise GitError(f"GitHub API HTTP {r.status_code}: {text[:300]}")
        try: return {"status_code": r.status_code, "data": r.json()}
        except Exception: return {"status_code": r.status_code, "data": text[:2000]}

    async def whoami(self, token_ref: str = "", saved_connection_id: str | None = None) -> dict:
        token = self.resolve_token(token_ref, saved_connection_id)
        res = await self.api("GET", "/user", token=token)
        return {"login": res["data"].get("login"), "id": res["data"].get("id"),
                "html_url": res["data"].get("html_url"), "authenticated": True}

    async def list_repos(self, token_ref: str = "", saved_connection_id: str | None = None) -> list[dict]:
        token = self.resolve_token(token_ref, saved_connection_id)
        res = await self.api("GET", "/user/repos?per_page=50&sort=updated", token=token)
        data = res["data"] if isinstance(res["data"], list) else []
        return [{"full_name": r.get("full_name"), "default_branch": r.get("default_branch"),
                 "private": r.get("private"), "url": r.get("html_url")} for r in data]

    async def create_repo(self, name: str, *, private: bool = False,
                          token_ref: str = "", saved_connection_id: str | None = None) -> dict:
        token = self.resolve_token(token_ref, saved_connection_id)
        res = await self.api("POST", "/user/repos", token=token,
                             body={"name": name, "private": private, "auto_init": False})
        return {"full_name": res["data"].get("full_name"), "url": res["data"].get("html_url"),
                "default_branch": res["data"].get("default_branch")}

    @staticmethod
    def _is_ignored(root: Path, rel: str) -> bool:
        gi = root / ".gitignore"
        if not gi.exists(): return False
        import fnmatch
        for line in gi.read_text(encoding="utf-8", errors="ignore").splitlines():
            pat = line.strip().lstrip("/")
            if not pat or pat.startswith("#"): continue
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(Path(rel).name, pat):
                return True
        return False

    @staticmethod
    def scan_secrets(cwd: str = ".", *, respect_ignore: bool = False,
                     tracked: set[str] | None = None) -> dict:
        """Inspect project files for credentials BEFORE commit/push."""
        root = GitEngine.project_dir(cwd)
        risky_files, risky_content = [], []
        for p in root.rglob("*"):
            if not p.is_file() or ".git" in p.parts:
                continue
            rel = str(p.relative_to(root))
            if respect_ignore and rel not in (tracked or set()) and GitEngine._is_ignored(root, rel):
                continue
            if p.stat().st_size > 2_000_000: continue
            if SECRET_FILE_RE.search(rel):
                risky_files.append(rel)
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
                for i, line in enumerate(text.splitlines()[:500], 1):
                    if SECRET_CONTENT_RE.search(line):
                        risky_content.append({"file": rel, "line": i, "match": redact_secrets(line[:160])})
            except Exception:
                pass
        return {"safe": not risky_files and not risky_content,
                "sensitive_files": risky_files[:50], "potential_secrets": risky_content[:50],
                "root": str(root.relative_to(config.WORKSPACE_DIR))}

    @staticmethod
    def protect_sensitive_files(cwd: str = ".") -> list[str]:
        """Add discovered sensitive files to .gitignore (never commit secrets)."""
        root = GitEngine.project_dir(cwd)
        scan = GitEngine.scan_secrets(cwd)
        additions = [f for f in scan["sensitive_files"] if f not in (".gitignore",)]
        if not additions: return []
        gi = root / ".gitignore"
        existing = gi.read_text(encoding="utf-8") if gi.exists() else ""
        lines = [line for line in existing.splitlines()]
        for item in additions:
            if item not in lines: lines.append(item)
        gi.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return additions

    async def status(self, cwd: str = ".") -> dict:
        r = await self.run(["status", "--porcelain", "-b"], cwd=cwd)
        branch = ""
        files = []
        for line in r["output"].splitlines():
            if line.startswith("## "): branch = line[3:].split("...")[0]
            elif line.strip(): files.append(line.strip())
        return {"branch": branch, "changes": files, "clean": not files, "raw": r["output"]}

    async def diff(self, cwd: str = ".") -> str:
        return (await self.run(["diff", "--stat", "HEAD"], cwd=cwd))["output"]

    async def log(self, cwd: str = ".", limit: int = 10) -> list[dict]:
        r = await self.run(["log", f"-{max(1, min(50, limit))}", "--pretty=format:%H|%an|%s|%ci"], cwd=cwd)
        out = []
        for line in r["output"].splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                out.append({"sha": parts[0][:12], "author": parts[1], "message": parts[2], "date": parts[3]})
        return out

    async def branches(self, cwd: str = ".") -> list[str]:
        r = await self.run(["branch", "-a", "--format=%(refname:short)"], cwd=cwd)
        return [x.strip() for x in r["output"].splitlines() if x.strip()]

    async def commit_all(self, message: str, *, cwd: str = ".", protect: bool = True) -> dict:
        protected = self.protect_sensitive_files(cwd) if protect else []
        await self.run(["add", "-A"], cwd=cwd)
        r = await self.run(["commit", "-m", message], cwd=cwd)
        if "nothing to commit" in r["output"].lower():
            return {"committed": False, "reason": "Working tree clean", "protected": protected}
        if r["exit_code"] != 0: raise GitError(r["output"])
        m = re.search(r"\[([^\s]+)\s+([a-f0-9]+)\]", r["output"])
        return {"committed": True, "branch": m.group(1) if m else "",
                "sha": m.group(2) if m else "", "output": r["output"], "protected": protected}

    async def push(self, *, cwd: str = ".", remote: str = "origin", branch: str = "",
                   token_ref: str = "", saved_connection_id: str | None = None,
                   run_id: str | None = None) -> dict:
        token = self.resolve_token(token_ref, saved_connection_id)
        current_branch = (await self.run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd))["output"].strip()
        target_branch = branch or (current_branch if current_branch and current_branch != "HEAD" else "HEAD")
        tracked = set((await self.run(["ls-files"], cwd=cwd))["output"].splitlines())
        scan = self.scan_secrets(cwd, respect_ignore=True, tracked=tracked)
        if scan["sensitive_files"] or scan["potential_secrets"]:
            details = scan["sensitive_files"][:5] or [x["file"] for x in scan["potential_secrets"][:5]]
            raise GitError("Refusing push: unprotected secrets present. Files: " + ", ".join(details))
        if not token:
            r = await self.run(["push", remote, target_branch], cwd=cwd, run_id=run_id)
        else:
            # Remote URL is set with token only for this subprocess via credential helper; never logged
            rm = await self.run(["remote", "get-url", remote], cwd=cwd)
            url = rm["output"].strip()
            if url and "github.com" in url and url.startswith("https://") and "@" not in url:
                authed = url.replace("https://", "https://x-access-token:", 1)
                # GIT_ASKPASS handles authentication; using -c credential.helper avoids token in argv
                r = await self.run(["-c", "credential.helper=store --file=/dev/null", "push", remote, target_branch],
                                   cwd=cwd, token=token, run_id=run_id)
            else:
                r = await self.run(["push", remote, target_branch], cwd=cwd, token=token, run_id=run_id)
        if r["exit_code"] != 0: raise GitError(r["output"])
        head = await self.run(["rev-parse", "HEAD"], cwd=cwd)
        remote_ref = f"refs/heads/{target_branch}" if target_branch != "HEAD" else "HEAD"
        remote_head = await self.run(["ls-remote", remote, remote_ref], cwd=cwd, token=token)
        return {"pushed": True, "remote": remote, "branch": target_branch,
                "sha": head["output"].strip(), "remote_verified": bool(remote_head["output"].strip()),
                "output": r["output"]}

    async def clone(self, repo_url: str, *, target: str | None = None,
                    token_ref: str = "", saved_connection_id: str | None = None,
                    depth: int | None = None) -> dict:
        import shutil
        from app.files.manager import files
        from app.infra.clone import (
            clean_repo_url, inspect_repository, normalize_repo_url,
            reconcile_missing_clone_records, repository_name,
        )

        repo_url = clean_repo_url(repo_url)
        if not repo_url:
            raise GitError("repo_url is required")
        # The destination and its origin are authoritative.  In particular, do
        # not consult Project/Memory rows to decide whether this clone is done.
        dest = files.resolve(target or f"projects/{repository_name(repo_url)}")
        existed_before = dest.exists()
        existing_empty = False
        if existed_before and dest.is_dir():
            try:
                existing_empty = not any(dest.iterdir())
            except OSError:
                pass
        if existed_before:
            state = inspect_repository(dest, repo_url)
            if state.get("same_repo"):
                return {"cloned": False, "already_cloned": True, "path": files.rel(dest),
                        "remote": normalize_repo_url(state.get("remote", "")),
                        "output": f"Repository already cloned at {files.rel(dest)}; no changes made."}
            if state.get("empty"):
                # The directory still exists, but any former repository contents
                # are gone; clear stale records without removing the directory.
                try:
                    reconcile_missing_clone_records(dest, allow_existing=True)
                except Exception:
                    pass
            elif state.get("inspection_error"):
                raise GitError(f"Could not verify the existing Git repository at {files.rel(dest)}: "
                               f"{state['inspection_error']}")
            elif state.get("different_repo"):
                raise GitError(f"Destination {files.rel(dest)} already exists and belongs to a different "
                               "repository; refusing to overwrite it")
            else:
                raise GitError(f"Destination {files.rel(dest)} already exists and is not an empty Git "
                               "repository; refusing to overwrite it")
        else:
            # A manually deleted directory must also remove database-only project
            # and memory claims for that exact destination before cloning again.
            try:
                reconcile_missing_clone_records(dest)
            except Exception:
                # Database reconciliation is best-effort; a database outage must
                # not prevent a clone whose live destination is already known.
                pass

        dest.parent.mkdir(parents=True, exist_ok=True)
        token = self.resolve_token(token_ref, saved_connection_id)
        env = {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in config.SECRET_ENV_KEYS)}
        env["GIT_TERMINAL_PROMPT"] = "0"
        if token and repo_url.startswith("https://github.com/"):
            # Use Git's askpass mechanism instead of interpolating a token into
            # argv or producing a malformed URL.
            env["GIT_ASKPASS"] = str(ASKPASS_SCRIPT)
            env["M_AGENT_GIT_TOKEN"] = token
            env["GIT_TERMINAL_PROMPT"] = "0"
        cmd = ["git", "clone"]
        if depth is not None:
            cmd += ["--depth", str(max(1, int(depth)))]
        cmd += [repo_url, str(dest)]
        proc: asyncio.subprocess.Process | None = None

        def remove_partial_clone() -> None:
            # Never remove a pre-existing directory or any user files.  If Git
            # was given an existing empty directory, only remove children that
            # could have been created by the failed clone and leave the dir itself.
            if not existed_before and dest.is_dir():
                shutil.rmtree(dest, ignore_errors=True)
            elif existing_empty and dest.is_dir():
                for child in list(dest.iterdir()):
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        try:
                            child.unlink()
                        except OSError:
                            pass

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, env=env,
            )
            raw, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
        except asyncio.TimeoutError:
            if proc is not None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            remove_partial_clone()
            raise GitError("Git clone timed out after 180 seconds")
        except Exception:
            remove_partial_clone()
            raise
        out = redact_secrets(raw.decode("utf-8", errors="replace"))
        for secret in credentials._active_secrets:
            if secret:
                out = out.replace(secret, "***REDACTED***")
        if proc.returncode != 0:
            remove_partial_clone()
            raise GitError(out)
        return {"cloned": True, "already_cloned": False, "path": files.rel(dest),
                "output": out[:1000]}

    async def pull(self, cwd: str = ".", token_ref: str = "", saved_connection_id: str | None = None) -> dict:
        return await self.run(["pull", "--ff-only"], cwd=cwd,
                              token=self.resolve_token(token_ref, saved_connection_id))

    async def create_pr(self, repo: str, title: str, head: str, base: str = "main",
                        *, body: str = "", token_ref: str = "", saved_connection_id: str | None = None) -> dict:
        token = self.resolve_token(token_ref, saved_connection_id)
        res = await self.api("POST", f"/repos/{repo}/pulls", token=token,
                             body={"title": title, "head": head, "base": base, "body": body})
        return {"number": res["data"].get("number"), "url": res["data"].get("html_url"),
                "state": res["data"].get("state")}

    async def actions(self, repo: str, *, token_ref: str = "", saved_connection_id: str | None = None) -> list[dict]:
        token = self.resolve_token(token_ref, saved_connection_id)
        res = await self.api("GET", f"/repos/{repo}/actions/runs?per_page=10", token=token)
        runs = (res["data"].get("workflow_runs") or []) if isinstance(res["data"], dict) else []
        return [{"id": r.get("id"), "name": r.get("name"), "status": r.get("status"),
                 "conclusion": r.get("conclusion"), "html_url": r.get("html_url")} for r in runs]


git = GitEngine()
