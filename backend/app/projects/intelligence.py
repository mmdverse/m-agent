"""Project Intelligence: structure, framework, deps, git context, tests, quality & security scan."""
from __future__ import annotations
import re, time
from pathlib import Path
from app.core import config
from app.core.events import events
from app.files.manager import files
from app.infra.deploy import deployment
from app.infra.git import git


class ProjectIntelligence:
    @staticmethod
    def analyze(path: str, *, project_id: str | None = None, run_tests: bool = True,
                run_id: str | None = None) -> dict:
        root = files.resolve(path, must_exist=True)
        if not root.is_dir(): raise ValueError("Project path must be a directory")
        rel = files.rel(root)
        detection = deployment.detect_project(rel)
        all_files = [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]
        sizes = sorted([(p.stat().st_size, str(p.relative_to(root))) for p in all_files], reverse=True)
        # Quality heuristics
        large_files = [{"path": f, "bytes": s} for s, f in sizes if s > 200_000][:10]
        todos, long_lines = [], []
        for p in all_files:
            if p.suffix in {".py", ".js", ".ts", ".tsx", ".jsx", ".md", ".sh"} and p.stat().st_size < 500_000:
                try:
                    for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                        if re.search(r"\b(TODO|FIXME|XXX|HACK)\b", line):
                            todos.append({"path": str(p.relative_to(root)), "line": i, "text": line.strip()[:140]})
                        if len(line) > 300:
                            long_lines.append(str(p.relative_to(root)))
                except Exception:
                    pass
        secret_scan = git.scan_secrets(rel)
        # Dependencies
        deps = []
        for name in ("package.json", "requirements.txt", "pyproject.toml"):
            fp = root / name
            if fp.exists(): deps.append({"file": name, "size": fp.stat().st_size,
                                         "preview": fp.read_text(encoding="utf-8", errors="ignore")[:800]})
        # Git context (read-only)
        git_ctx: dict = {"is_repo": (root / ".git").exists()}
        if git_ctx["is_repo"]:
            try:
                import asyncio
                async def _git_info():
                    return {"status": await git.status(cwd=rel), "branch": await git.branches(cwd=rel),
                            "commits": await git.log(cwd=rel, limit=5)}
                # Safe sync call from event loop or thread
                try: git_ctx.update(asyncio.run(_git_info()))
                except RuntimeError:
                    from app.core.events import events as _ev
                    loop = _ev._loop
                    if loop and loop.is_running():
                        import concurrent.futures
                        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                            git_ctx.update(ex.submit(lambda: asyncio.run(_git_info())).result())
            except Exception as e:
                git_ctx["error"] = str(e)[:150]
        # Tests
        test_result = None
        if run_tests:
            import subprocess
            cmd = "pytest -q" if (root / "pytest.ini").exists() or (root / "tests").exists() else (
                  "npm test -- --watch=false" if (root / "package.json").exists() else "")
            if cmd:
                try:
                    r = subprocess.run(["/bin/bash", "-lc", cmd], cwd=str(root), capture_output=True,
                                       text=True, timeout=120)
                    test_result = {"command": cmd, "exit_code": r.returncode,
                                   "output": (r.stdout + r.stderr)[:2000],
                                   "passed": r.returncode == 0}
                except Exception as e:
                    test_result = {"command": cmd, "error": str(e)[:200]}
        issues = []
        if not secret_scan["safe"]: issues.append("Sensitive files or potential secrets detected")
        if large_files: issues.append(f"{len(large_files)} very large files")
        if todos: issues.append(f"{len(todos)} TODO/FIXME markers")
        if test_result and not test_result.get("passed"): issues.append("Tests failed or errored")
        if detection["framework"] == "unknown": issues.append("Framework could not be detected")
        score = max(0, 100 - len(issues) * 12 - min(20, len(todos)))
        report = {"project": rel, "framework": detection["framework"], "runtime": detection["runtime"],
                  "file_count": len(all_files), "total_bytes": sum(s for s, _ in sizes),
                  "largest_files": large_files[:5], "dependencies": deps, "git": git_ctx,
                  "quality": {"todos": todos[:30], "long_lines": len(long_lines)},
                  "security": secret_scan, "tests": test_result,
                  "issues": issues, "health_score": score, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        return report

    @staticmethod
    def cross_project(*, run_tests: bool = False, run_id: str | None = None) -> list[dict]:
        root = config.PROJECTS_DIR
        out = []
        if root.exists():
            for d in sorted(root.iterdir()):
                if d.is_dir() and not d.name.startswith("."):
                    try:
                        out.append(ProjectIntelligence.analyze(f"projects/{d.name}",
                                                               run_tests=run_tests, run_id=run_id))
                    except Exception as e:
                        out.append({"project": f"projects/{d.name}", "error": str(e)[:200]})
        return out


intelligence = ProjectIntelligence()
