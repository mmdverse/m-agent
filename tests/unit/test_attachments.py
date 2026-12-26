"""Universal upload format support and chat-attachment context/t routing."""
import io
import pytest
from PIL import Image

from app.files.manager import files, categorize
from app.agent.planner import heuristic_plan


@pytest.fixture
def clean_upload(monkeypatch, tmp_path):
    from app.core import config
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path)
    return files


@pytest.mark.parametrize("filename,category", [
    ("photo.JPG", "image"),
    ("photo.jpeg", "image"),
    ("pic.webp", "image"),
    ("anim.gif", "image"),
    ("scan.tiff", "image"),
    ("photo.heic", "image"),
    ("sheet.xlsx", "document"),
    ("legacy.xls", "document"),
    ("slides.pptx", "document"),
    ("notes.odt", "document"),
    ("clip.mp3", "audio"),
    ("movie.mkv", "video"),
    ("bundle.tar.gz", "archive"),
    ("data.jsonl", "document"),
])
def test_upload_accepts_common_and_uncommon_formats(clean_upload, filename, category):
    r = clean_upload.upload(filename, b"sample-bytes", "uploads")
    assert r["name"] == filename
    assert r["category"] == category
    assert r["path"].startswith("uploads/")
    assert (clean_upload.resolve(r["path"])).read_bytes() == b"sample-bytes"


def test_upload_blocks_executables(clean_upload):
    with pytest.raises(ValueError, match="Blocked"):
        clean_upload.upload("payload.exe", b"MZ...", "uploads")


def test_image_data_urls_normalizes_jpeg_and_unusual_formats(clean_upload):
    from app.multimodal.engine import MultimodalEngine
    for ext, fmt in (("jpg", "JPEG"), ("webp", "WEBP"), ("gif", "GIF"), ("bmp", "BMP"), ("tiff", "TIFF")):
        buf = io.BytesIO()
        Image.new("RGB", (12, 8), (70, 120, 200)).save(buf, format=fmt)
        info = clean_upload.upload(f"img.{ext}", buf.getvalue(), "uploads")
        assert MultimodalEngine.classify(info["path"]) == "image"
        urls = MultimodalEngine.image_data_urls(info["path"])
        assert len(urls) == 1 and urls[0].startswith("data:image/jpeg;base64,")
    # Unknown extension with real JPEG magic bytes is still detected as an image.
    info = clean_upload.upload("mystery.bin", b"\xff\xd8\xff\xe0" + b"\x00" * 40, "uploads")
    assert MultimodalEngine.classify(info["path"]) == "image"


@pytest.mark.parametrize("path,expected_tool", [
    ("uploads/photo.jpg", "vision_analyze"),
    ("uploads/report.xlsx", "document_read"),
    ("uploads/archive.zip", "multimodal_understand"),
    ("uploads/song.mp3", "multimodal_understand"),
])
def test_attached_file_is_auto_analyzed_without_path_in_message(path, expected_tool):
    plan = heuristic_plan("اینو بررسی کن", "general", {"max_steps": 14}, attachments=[path])
    tools = [s.get("tool_name") for s in plan]
    assert expected_tool in tools
    assert any(s.get("args", {}).get("path") == path or s.get("args", {}).get("reference") == path
               for s in plan)


def test_excel_attachment_also_extracts_tables():
    plan = heuristic_plan("اینو بررسی کن", "general", {"max_steps": 14},
                          attachments=["uploads/sales.xlsx"])
    tools = [s.get("tool_name") for s in plan]
    assert "document_read" in tools and "document_tables" in tools
