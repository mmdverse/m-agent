"""Multimodal Engine: image resize/tiling, Vision analysis, OCR, media routing."""
from __future__ import annotations
import base64, io, os, shutil, uuid
from typing import Any
try:
    from PIL import Image, ImageOps
except ImportError:
    Image = ImageOps = None


from app.core.events import events
from app.files.manager import files
from app.multimodal.documents import documents
from app.multimodal.media import media

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
DOC_EXT = {".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".md", ".json", ".xml", ".html"}
AUDIO_EXT = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".opus", ".aac"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
TESSERACT = shutil.which("tesseract")


def _require_pil():
    if Image is None:
        raise RuntimeError("Pillow is not installed on this device; image processing is unavailable (install Pillow or use a provider Vision model)")


class NoVisionModelError(RuntimeError):
    pass


class MultimodalEngine:
    @staticmethod
    def classify(path: str) -> str:
        ext = os.path.splitext(path)[1].lower()
        if ext in IMAGE_EXT: return "image"
        if ext in DOC_EXT: return "document"
        if ext in AUDIO_EXT: return "audio"
        if ext in VIDEO_EXT: return "video"
        return "text"

    @staticmethod
    def ingest(path: str) -> dict:
        """Register uploaded/generated media in DB and return safe metadata."""
        p = files.resolve(path, must_exist=True)
        kind = MultimodalEngine.classify(p.name)
        meta = media.probe(path) if kind in ("audio", "video") else {"size": p.stat().st_size}
        if p.suffix.lower() in IMAGE_EXT:
            _require_pil()
            with Image.open(p) as im:
                meta.update({"width": im.width, "height": im.height, "format": im.format, "mode": im.mode})
        from app.database.models import MediaAsset, SessionLocal, utcnow
        import mimetypes
        rel = files.rel(p)
        with SessionLocal() as db:
            rec = db.query(MediaAsset).filter_by(path=rel).first()
            if not rec:
                rec = MediaAsset(id=uuid.uuid4().hex[:16], path=rel, media_type=kind,
                                 mime_type=mimetypes.guess_type(p.name)[0] or "",
                                 size=p.stat().st_size)
                db.add(rec)
            rec.metadata_json = meta
            db.commit()
            db.refresh(rec)
            return {"id": rec.id, "path": rel, "media_type": kind, "metadata": meta}

    @staticmethod
    def image_data_urls(path: str, *, max_dim: int = 1280, quality: int = 82,
                        tile: bool = False) -> list[str]:
        """Resize/compress real images; optionally tile large images for Vision APIs."""
        p = files.resolve(path, must_exist=True)
        _require_pil()
        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            urls: list[str] = []
            if not tile:
                im.thumbnail((max_dim, max_dim))
                buf = io.BytesIO(); im.save(buf, format="JPEG", quality=quality, optimize=True)
                return ["data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")]
            w, h = im.size
            step = max(512, min(max_dim, w, h))
            for y in range(0, h, step):
                for x in range(0, w, step):
                    crop = im.crop((x, y, min(x + step, w), min(y + step, h)))
                    crop.thumbnail((max_dim, max_dim))
                    buf = io.BytesIO(); crop.save(buf, format="JPEG", quality=quality, optimize=True)
                    urls.append("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii"))
            return urls[:12]

    @staticmethod
    async def analyze_image(path: str, *, prompt: str = "Describe this image in detail: layout, text, colors, typography, spacing, components and visual hierarchy.",
                            model_id: str | None = None, tile: bool = False,
                            run_id: str | None = None) -> dict:
        from app.database.models import SessionLocal
        from app.providers.manager import get_client
        from app.router.model_router import select_model
        with SessionLocal() as db:
            sel = select_model(db, explicit_model=model_id, require_image_input=True)
            if not sel.model:
                raise NoVisionModelError("No enabled model with verified/declared image_input capability. Add a vision-capable OpenAI-compatible model and run capability probe.")
            urls = MultimodalEngine.image_data_urls(path, tile=tile)
            parts: list[dict] = [{"type": "text", "text": prompt}]
            parts.extend({"type": "image_url", "image_url": {"url": u}} for u in urls)
            client = get_client(db, sel.provider)
            await events.emit("vision_analyzing", f"Vision analysis via {sel.model.display_name} ({len(urls)} image part(s))",
                              run_id=run_id, agent="vision", tool="vision_analyze", status="running", component="multimodal")
            try:
                reply = await client.chat(sel.model.model_id, [{"role": "user", "content": parts}], max_tokens=2000)
            except Exception as e:
                await events.emit("vision_error", f"Vision model failed: {str(e)[:160]}",
                                  run_id=run_id, agent="vision", tool="vision_analyze", status="failed", component="multimodal")
                raise
        text = reply.get("content", "")
        if not text: raise NoVisionModelError("Vision model returned an empty analysis")
        await events.emit("vision_done", f"Vision analysis complete ({len(text)} chars)",
                          run_id=run_id, agent="vision", tool="vision_analyze", status="completed", component="multimodal")
        return {"method": "vision_model", "model": sel.model.display_name, "model_id": sel.model.id,
                "analysis": text, "image_parts": len(urls), "path": files.rel(files.resolve(path))}

    @staticmethod
    async def ocr(path: str, *, language: str = "fas+eng", model_id: str | None = None,
                  run_id: str | None = None) -> dict:
        """Real OCR: local Tesseract if installed, else Vision model; never fake text."""
        p = files.resolve(path, must_exist=True)
        ext = p.suffix.lower()
        if ext in (".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".md"):
            d = documents.read(path)
            return {"method": "native_text_extraction", "text": d["text"], "path": files.rel(p),
                    "pages": d.get("page_count"), "note": "Extracted embedded text; scanned pages require OCR"}
        if TESSERACT and ext in IMAGE_EXT:
            import pytesseract
            _require_pil()
            with Image.open(p) as im:
                text = pytesseract.image_to_string(im, lang=language if "+" in language else "eng")
            return {"method": "tesseract", "language": language, "text": text.strip(), "path": files.rel(p)}
        # Vision model OCR fallback
        res = await MultimodalEngine.analyze_image(
            path, prompt="Perform accurate OCR. Transcribe every visible word in reading order, preserving lines, tables and Persian/English scripts. Output text only.",
            model_id=model_id, run_id=run_id)
        return {"method": "vision_ocr", "language": language, "text": res["analysis"],
                "model": res["model"], "path": res["path"]}

    @staticmethod
    async def understand(path: str, *, prompt: str = "", model_id: str | None = None,
                         run_id: str | None = None) -> dict:
        asset = MultimodalEngine.ingest(path)
        kind = asset["media_type"]
        if kind == "image":
            return {"asset": asset, **(await MultimodalEngine.analyze_image(path, prompt=prompt, model_id=model_id, run_id=run_id))}
        if kind == "document":
            return {"asset": asset, "document": documents.read(path)}
        if kind == "audio":
            return {"asset": asset, "transcription": await media.transcribe(path, model_id=model_id)}
        if kind == "video":
            return {"asset": asset, "metadata": media.probe(path), "subtitles": media.extract_subtitles(path)}
        return {"asset": asset, "text": files.read(path)["content"]}

    @staticmethod
    def capability_report() -> dict:
        return {"tesseract": bool(TESSERACT), "ocr_fallback": "vision_model",
                "image_processing": "Pillow (resize, compress, tiling)",
                "audio_video": media.capabilities()}


multimodal = MultimodalEngine()
