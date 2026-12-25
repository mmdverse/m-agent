"""Workspace file/project management, safe paths, previews, archives, document generation."""
from __future__ import annotations
import mimetypes, os, shutil, uuid, zipfile
from pathlib import Path
from typing import Any
from app.core import config
from app.core.events import events
from app.core.security import check_permission
from app.database.models import FileRecord, SessionLocal, Project, utcnow

SUPPORTED_EXT = {
    ".txt", ".md", ".json", ".xml", ".html", ".css", ".js", ".ts", ".jsx", ".tsx",
    ".py", ".sh", ".csv", ".xlsx", ".docx", ".pdf", ".zip", ".yaml", ".yml", ".svg",
}
TEXT_EXT = {".txt", ".md", ".json", ".xml", ".html", ".css", ".js", ".ts", ".jsx",
            ".tsx", ".py", ".sh", ".csv", ".yaml", ".yml", ".svg"}


class FileManager:
    def resolve(self, path: str, *, must_exist: bool = False) -> Path:
        """Resolve workspace-relative path, blocking traversal outside WORKSPACE_DIR."""
        p = Path(path)
        if p.is_absolute():
            candidate = p.resolve()
        else:
            candidate = (config.WORKSPACE_DIR / p).resolve()
        base = config.WORKSPACE_DIR.resolve()
        if not (candidate == base or base in candidate.parents):
            raise PermissionError("Path is outside the m-agent Workspace")
        if must_exist and not candidate.exists():
            raise FileNotFoundError(f"Path not found: {path}")
        return candidate

    def rel(self, abs_path: Path) -> str:
        return str(abs_path.resolve().relative_to(config.WORKSPACE_DIR.resolve()))

    def list_dir(self, path: str = "") -> list[dict]:
        d = self.resolve(path, must_exist=True)
        if d.is_file():
            return [self.info(d)]
        out = []
        for item in sorted(d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            if item.name.startswith(".") and item.name not in {".gitkeep"}:
                continue
            out.append(self.info(item))
        return out

    def info(self, p: Path) -> dict:
        st = p.stat()
        kind = "directory" if p.is_dir() else "file"
        return {
            "name": p.name, "path": self.rel(p), "kind": kind,
            "size": 0 if p.is_dir() else st.st_size,
            "mime_type": mimetypes.guess_type(p.name)[0] or ("directory" if p.is_dir() else "application/octet-stream"),
            "extension": p.suffix.lower(), "modified": __import__("datetime").datetime.fromtimestamp(st.st_mtime).isoformat(),
            "previewable": p.is_file() and p.suffix.lower() in TEXT_EXT,
        }

    def read(self, path: str, *, max_chars: int = 200000) -> dict:
        p = self.resolve(path, must_exist=True)
        if p.is_dir():
            raise IsADirectoryError(path)
        ext = p.suffix.lower()
        if ext in TEXT_EXT:
            text = p.read_text(encoding="utf-8", errors="replace")
            truncated = len(text) > max_chars
            return {"path": self.rel(p), "type": "text", "content": text[:max_chars], "truncated": truncated}
        if ext in {".docx", ".xlsx", ".pdf"}:
            return {"path": self.rel(p), "type": "binary", "extracted": self.extract_text(p)[:max_chars]}
        return {"path": self.rel(p), "type": "binary", "size": p.stat().st_size}

    def extract_text(self, p: Path) -> str:
        ext = p.suffix.lower()
        try:
            if ext == ".docx":
                import docx
                return "\n".join(par.text for par in docx.Document(str(p)).paragraphs)
            if ext == ".xlsx":
                import openpyxl
                wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
                return "\n".join("\t".join("" if c is None else str(c) for c in row)
                                 for ws in wb.worksheets for row in ws.iter_rows(values_only=True))
            if ext == ".pdf":
                try:
                    import pypdf
                    reader = pypdf.PdfReader(str(p))
                    return "\n".join(page.extract_text() or "" for page in reader.pages)
                except ImportError:
                    return "[PDF text extraction requires pypdf; install locally in the isolated venv]"
        except Exception as e:
            return f"[Extraction error: {e}]"
        return ""

    def write(self, path: str, content: str, *, task_id: str | None = None) -> dict:
        ok, reason = check_permission("write")
        if not ok:
            raise PermissionError(reason)
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        self._index(p)
        events.emit_threadsafe("file_created", f"Created {self.rel(p)}", run_id=task_id,
                               tool="file_write", status="completed", component="files",
                               data={"path": self.rel(p), "size": p.stat().st_size})
        return self.info(p)

    def create_dir(self, path: str) -> dict:
        ok, reason = check_permission("write")
        if not ok:
            raise PermissionError(reason)
        p = self.resolve(path)
        p.mkdir(parents=True, exist_ok=True)
        return self.info(p)

    def delete(self, path: str) -> dict:
        ok, reason = check_permission("write")
        if not ok:
            raise PermissionError(reason)
        p = self.resolve(path, must_exist=True)
        if p == config.WORKSPACE_DIR.resolve():
            raise PermissionError("Cannot delete workspace root")
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
        with SessionLocal() as db:
            db.query(FileRecord).filter(FileRecord.abs_path == str(p)).delete()
            db.commit()
        return {"deleted": self.rel(p)}

    def rename(self, source: str, destination: str) -> dict:
        return self.move(source, destination)

    def move(self, source: str, destination: str) -> dict:
        ok, reason = check_permission("write")
        if not ok:
            raise PermissionError(reason)
        src = self.resolve(source, must_exist=True)
        dst = self.resolve(destination)
        if dst.exists():
            raise FileExistsError(destination)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        self._index(dst)
        return self.info(dst)

    def copy(self, source: str, destination: str) -> dict:
        src = self.resolve(source, must_exist=True)
        dst = self.resolve(destination)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(str(src), str(dst), dirs_exist_ok=True)
        else:
            shutil.copy2(str(src), str(dst))
        self._index(dst)
        return self.info(dst)

    def upload(self, filename: str, data: bytes, subdir: str = "uploads") -> dict:
        ok, reason = check_permission("write")
        if not ok:
            raise PermissionError(reason)
        safe = Path(filename).name
        folder = self.resolve(subdir)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / safe
        if target.exists():
            target = folder / f"{uuid.uuid4().hex[:6]}_{safe}"
        if target.suffix.lower() and target.suffix.lower() not in SUPPORTED_EXT:
            raise ValueError(f"Unsupported file type: {target.suffix}")
        target.write_bytes(data)
        self._index(target)
        return self.info(target)

    def search(self, query: str, path: str = "") -> list[dict]:
        root = self.resolve(path, must_exist=True)
        q = query.lower()
        hits = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for f in filenames:
                p = Path(dirpath) / f
                rel = self.rel(p)
                if q in f.lower():
                    hits.append(self.info(p))
                    continue
                if p.suffix.lower() in TEXT_EXT and p.stat().st_size < 500_000:
                    try:
                        content = p.read_text(encoding="utf-8", errors="ignore")
                        if q in content.lower():
                            hits.append({**self.info(p), "match": True})
                    except Exception:
                        pass
        return hits[:100]

    def compress(self, source: str, archive_path: str) -> dict:
        src = self.resolve(source, must_exist=True)
        dst = self.resolve(archive_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
            if src.is_dir():
                for f in src.rglob("*"):
                    if f.is_file():
                        zf.write(f, f.relative_to(src.parent))
            else:
                zf.write(src, src.name)
        self._index(dst)
        return self.info(dst)

    def extract(self, archive_path: str, dest_dir: str) -> dict:
        zf_path = self.resolve(archive_path, must_exist=True)
        dst = self.resolve(dest_dir)
        dst.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zf_path) as zf:
            for member in zf.infolist():
                target = (dst / member.filename).resolve()
                if not (dst.resolve() == target or dst.resolve() in target.parents):
                    raise PermissionError("Archive contains path traversal entry")
            zf.extractall(dst)
        return self.info(dst)

    def generate_document(self, kind: str, filename: str, content: str, *, title: str = "") -> dict:
        """Real document generation: docx, xlsx, pdf, md, txt, zip."""
        p = self.resolve(filename)
        p.parent.mkdir(parents=True, exist_ok=True)
        ext = p.suffix.lower()
        if ext == ".docx":
            import docx
            doc = docx.Document()
            if title:
                doc.add_heading(title, level=0)
            for line in content.splitlines():
                doc.add_paragraph(line)
            doc.save(str(p))
        elif ext == ".xlsx":
            import openpyxl
            import csv, io
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = (title or "Sheet1")[:31]
            reader = csv.reader(io.StringIO(content))
            for row in reader:
                ws.append([cell.strip() for cell in row])
            wb.save(str(p))
        elif ext == ".pdf":
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas
            from reportlab.lib.utils import simpleSplit
            c = canvas.Canvas(str(p), pagesize=A4)
            y = 800
            if title:
                c.setFont("Helvetica-Bold", 16)
                c.drawString(50, y, title[:90])
                y -= 30
            c.setFont("Helvetica", 10)
            for line in content.splitlines():
                for wrapped in simpleSplit(line or " ", "Helvetica", 10, 500):
                    if y < 50:
                        c.showPage()
                        c.setFont("Helvetica", 10)
                        y = 800
                    c.drawString(50, y, wrapped[:120])
                    y -= 14
            c.save()
        elif ext == ".zip":
            tmp = config.TEMP_DIR / f"{uuid.uuid4().hex[:8]}.txt"
            tmp.write_text(content, encoding="utf-8")
            with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(tmp, Path(filename).stem + ".txt")
            tmp.unlink(missing_ok=True)
        else:
            p.write_text(content, encoding="utf-8")
        self._index(p)
        return self.info(p)

    def _index(self, p: Path) -> None:
        try:
            if not p.exists() or not p.is_file():
                return
            rel = self.rel(p)
            with SessionLocal() as db:
                rec = db.query(FileRecord).filter_by(relative_path=rel).first()
                if not rec:
                    rec = FileRecord(id=uuid.uuid4().hex[:16], name=p.name, relative_path=rel,
                                     abs_path=str(p), mime_type=mimetypes.guess_type(p.name)[0] or "application/octet-stream")
                    db.add(rec)
                rec.size = p.stat().st_size
                rec.updated_at = utcnow()
                db.commit()
        except Exception:
            pass


files = FileManager()
