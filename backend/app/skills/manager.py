"""Skills engine: skill.md + metadata.json + scripts/references/tools; validated, dynamic loading."""
from __future__ import annotations
import ast, json, re, shutil, uuid, zipfile
from pathlib import Path
from typing import Any
import yaml
from app.core import config
from app.core.events import events
from app.core.security import redact_secrets
from app.database.models import Skill, SessionLocal, utcnow


def _frontmatter(text: str) -> tuple[dict, str]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.S)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m.group(1)) or {}
        if not isinstance(meta, dict):
            meta = {}
    except Exception as e:
        from app.monitoring.swallowed import note as _note
        _note("skills.frontmatter", e)
        meta = {}
    return meta, text[m.end():]


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[\w\u0600-\u06FF]{2,}", (text or "").lower()))


class SkillManager:
    def __init__(self) -> None:
        self.sync_registry()

    def sync_registry(self) -> list[dict]:
        """Discover skill folders on disk and register them without overwriting user metadata."""
        if not config.SKILLS_DIR.exists():
            return []
        with SessionLocal() as db:
            found = []
            for folder in sorted(config.SKILLS_DIR.iterdir()):
                if not folder.is_dir() or folder.name.startswith("."):
                    continue
                skill_md = folder / "skill.md"
                meta_file = folder / "metadata.json"
                if not skill_md.exists():
                    continue
                fm, body = _frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
                meta = {}
                if meta_file.exists():
                    try:
                        meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    except Exception as e:
                        from app.monitoring.swallowed import note as _note
                        _note(f"skills.meta:{folder.name}", e)
                        meta = {}
                merged = {**fm, **meta}
                sid = folder.name
                rec = db.query(Skill).filter_by(id=sid).first()
                if not rec:
                    rec = Skill(id=sid, name=merged.get("name", sid),
                                description=merged.get("description", ""),
                                path=str(folder), meta_json=merged,
                                validated=self.validate_folder(folder)["valid"],
                                status="installed")
                    db.add(rec)
                else:
                    rec.name = merged.get("name", rec.name)
                    rec.description = merged.get("description", rec.description)
                    rec.meta_json = merged
                found.append(rec.id)
            db.commit()
        return found

    def list(self) -> list[dict]:
        self.sync_registry()
        with SessionLocal() as db:
            return [self.serialize(s) for s in db.query(Skill).order_by(Skill.created_at).all()]

    @staticmethod
    def serialize(s: Skill) -> dict:
        return {"id": s.id, "name": s.name, "description": s.description, "path": s.path,
                "metadata": s.meta_json or {}, "enabled": s.enabled, "validated": s.validated,
                "status": s.status, "created_at": s.created_at, "updated_at": s.updated_at,
                "files": sorted(str(p.relative_to(s.path)) for p in Path(s.path).rglob("*") if p.is_file())[:50]}

    def validate_folder(self, folder: Path) -> dict:
        errors = []
        skill_md = folder / "skill.md"
        if not skill_md.is_file():
            errors.append("skill.md is missing")
            return {"valid": False, "errors": errors}
        fm, body = _frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
        if not body.strip():
            errors.append("skill.md has no instructions")
        if not (fm.get("name") or (folder / "metadata.json").exists() or body.strip()):
            errors.append("No metadata or name found")
        meta_file = folder / "metadata.json"
        if meta_file.exists():
            try:
                json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception as e:
                errors.append(f"Invalid metadata.json: {e}")
        # Inspect scripts safely: syntax check only; never execute automatically on install
        scripts_dir = folder / "scripts"
        if scripts_dir.is_dir():
            for sp in scripts_dir.iterdir():
                if not sp.is_file():
                    continue
                if sp.suffix == ".py":
                    try:
                        ast.parse(sp.read_text(encoding="utf-8", errors="replace"))
                    except SyntaxError as e:
                        errors.append(f"Python syntax error in {sp.name}: {e}")
                elif sp.suffix == ".sh":
                    try:
                        import subprocess
                        subprocess.run(["/bin/bash", "-n", str(sp)], capture_output=True, timeout=5, check=True)
                    except Exception as e:
                        errors.append(f"Shell syntax error in {sp.name}: {e}")
        return {"valid": not errors, "errors": errors}

    def create(self, name: str, description: str, instructions: str,
               scripts: dict[str, str] | None = None) -> dict:
        sid = re.sub(r"[^a-z0-9_\-]+", "-", name.lower()).strip("-") or f"skill-{uuid.uuid4().hex[:6]}"
        folder = config.SKILLS_DIR / sid
        if folder.exists():
            raise ValueError(f"Skill '{sid}' already exists")
        folder.mkdir(parents=True)
        fm = {"name": name, "description": description, "version": "1.0.0"}
        (folder / "skill.md").write_text(
            "---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n\n" + (instructions or f"# {name}\n"),
            encoding="utf-8")
        (folder / "metadata.json").write_text(json.dumps(fm, indent=2), encoding="utf-8")
        for sub in ("scripts", "references", "tools"):
            (folder / sub).mkdir(exist_ok=True)
        for fname, content in (scripts or {}).items():
            safe = Path(fname).name
            sp = folder / "scripts" / safe
            sp.write_text(content, encoding="utf-8")
            if safe.endswith(".py") or safe.endswith(".sh"):
                sp.chmod(0o755)
        val = self.validate_folder(folder)
        with SessionLocal() as db:
            rec = Skill(id=sid, name=name, description=description, path=str(folder),
                        meta_json=fm, validated=val["valid"], status="installed" if val["valid"] else "invalid")
            db.add(rec)
            db.commit()
            db.refresh(rec)
            return self.serialize(rec)

    def install(self, source: str) -> dict:
        """Install skill from a local directory or ZIP inside workspace, with validation."""
        from app.files.manager import files
        p = files.resolve(source, must_exist=True)
        if p.is_file() and p.suffix.lower() == ".zip":
            dest = config.SKILLS_DIR / p.stem.replace(" ", "-")
            if dest.exists():
                raise ValueError("Skill with this name is already installed")
            dest.mkdir(parents=True)
            with zipfile.ZipFile(p) as zf:
                for member in zf.infolist():
                    target = (dest / member.filename).resolve()
                    if not (dest.resolve() == target or dest.resolve() in target.parents):
                        raise PermissionError("ZIP path traversal rejected")
                zf.extractall(dest)
            p = dest
        if not p.is_dir():
            raise ValueError("Source must be a skill directory or ZIP archive")
        val = self.validate_folder(p)
        if not val["valid"]:
            raise ValueError("Skill validation failed: " + "; ".join(val["errors"]))
        target = config.SKILLS_DIR / p.name
        if p.resolve() != target.resolve():
            if target.exists():
                raise ValueError("Skill already installed")
            shutil.copytree(p, target)
        self.sync_registry()
        with SessionLocal() as db:
            rec = db.query(Skill).filter_by(id=target.name).first()
            if rec:
                rec.validated = True
                rec.status = "installed"
                db.commit()
                db.refresh(rec)
                return self.serialize(rec)
        raise RuntimeError("Skill installation could not be registered")

    def update(self, skill_id: str, *, instructions: str | None = None,
               description: str | None = None, enabled: bool | None = None) -> dict:
        with SessionLocal() as db:
            rec = db.get(Skill, skill_id)
            if not rec:
                raise KeyError("Skill not found")
            folder = Path(rec.path)
            if instructions is not None:
                fm, _ = _frontmatter((folder / "skill.md").read_text(encoding="utf-8"))
                (folder / "skill.md").write_text(
                    "---\n" + yaml.safe_dump(fm or {"name": rec.name}, sort_keys=False) + "---\n\n" + instructions,
                    encoding="utf-8")
            if description is not None:
                rec.description = description
            if enabled is not None:
                rec.enabled = enabled
            val = self.validate_folder(folder)
            rec.validated = val["valid"]
            rec.updated_at = utcnow()
            db.commit()
            db.refresh(rec)
            return self.serialize(rec)

    def delete(self, skill_id: str) -> bool:
        with SessionLocal() as db:
            rec = db.get(Skill, skill_id)
            if not rec:
                return False
            folder = Path(rec.path)
            if folder.exists() and config.SKILLS_DIR.resolve() in folder.resolve().parents:
                shutil.rmtree(folder)
            db.delete(rec)
            db.commit()
            return True

    def discover(self, query: str, limit: int = 3) -> list[dict]:
        """Metadata-only discovery; full instructions loaded only when selected."""
        qt = _tokens(query)
        out = []
        for s in self.list():
            if not s["enabled"] or not s["validated"]:
                continue
            meta_text = " ".join([s["name"], s["description"],
                                  " ".join(map(str, s["metadata"].get("tags", [])))])
            score = len(qt & _tokens(meta_text)) / max(1, len(qt))
            if score > 0:
                out.append((score, {"id": s["id"], "name": s["name"],
                                    "description": s["description"], "score": round(score, 3)}))
        out.sort(key=lambda x: x[0], reverse=True)
        return [x[1] for x in out[:limit]]

    def load(self, skill_id: str) -> dict:
        with SessionLocal() as db:
            rec = db.get(Skill, skill_id)
            if not rec:
                raise KeyError("Skill not found")
            p = Path(rec.path) / "skill.md"
            text = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
            fm, body = _frontmatter(text)
            return {"id": rec.id, "name": rec.name, "metadata": fm, "instructions": body.strip(),
                    "path": rec.path}

    def test(self, skill_id: str, *, input_text: str = "") -> dict:
        val = self.validate_folder(Path(self._path(skill_id)))
        loaded = self.load(skill_id)
        return {"valid": val["valid"], "errors": val["errors"],
                "instructions_length": len(loaded["instructions"]),
                "input_echo": redact_secrets(input_text)[:200],
                "ready_to_execute": val["valid"] and bool(loaded["instructions"])}

    def _path(self, skill_id: str) -> str:
        with SessionLocal() as db:
            rec = db.get(Skill, skill_id)
            if not rec:
                raise KeyError("Skill not found")
            return rec.path

    async def execute(self, skill_id: str, *, input_text: str = "", script: str = "",
                      task_id: str | None = None, agent_id: str | None = None) -> dict:
        loaded = self.load(skill_id)
        val = self.validate_folder(Path(loaded["path"]))
        if not val["valid"]:
            raise ValueError("Skill failed validation: " + "; ".join(val["errors"]))
        await events.emit("skill_running", f"Running skill '{loaded['name']}'",
                          run_id=task_id, agent=agent_id, tool="skill_execute", status="running",
                          component="skills", data={"skill_id": skill_id})
        script_result = None
        if script:
            sp = (Path(loaded["path"]) / "scripts" / Path(script).name).resolve()
            if not sp.exists() or sp.parent.resolve() != (Path(loaded["path"]) / "scripts").resolve():
                raise PermissionError("Requested script does not belong to this skill")
            from app.terminal.executor import terminal
            cmd = (f"python3 '{sp}' {input_text}" if sp.suffix == ".py" else f"bash '{sp}' {input_text}")
            script_result = await terminal.execute(cmd, cwd=".", timeout=60, task_id=task_id, agent_id=agent_id)
        await events.emit("skill_done", f"Skill '{loaded['name']}' prepared",
                          run_id=task_id, agent=agent_id, tool="skill_execute", status="completed",
                          component="skills", data={"skill_id": skill_id})
        return {"skill_id": skill_id, "name": loaded["name"], "instructions": loaded["instructions"],
                "script_result": script_result, "input": input_text}


skills = SkillManager()
