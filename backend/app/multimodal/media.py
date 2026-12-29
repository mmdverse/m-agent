"""Audio & Video Intelligence with genuine capability detection (no fabricated features)."""
from __future__ import annotations

import asyncio
import base64, json, os, shutil, subprocess, uuid
from pathlib import Path
from typing import Any
from app.core.events import events
from app.files.manager import files

FFPROBE = shutil.which("ffprobe")
FFMPEG = shutil.which("ffmpeg")
ESPEAK = shutil.which("espeak") or shutil.which("espeak-ng")


class MediaError(Exception):
    pass


class MediaEngine:
    @staticmethod
    def capabilities() -> dict:
        return {
            "ffprobe": bool(FFPROBE), "ffmpeg": bool(FFMPEG), "local_tts": bool(ESPEAK),
            "frame_extraction": bool(FFMPEG), "audio_transcode": bool(FFMPEG),
            "provider_audio_understanding": "Via OpenAI-compatible model with verified audio_input capability",
        }

    @staticmethod
    def probe(path: str) -> dict:
        p = files.resolve(path, must_exist=True)
        info: dict[str, Any] = {"path": files.rel(p), "size": p.stat().st_size,
                                "extension": p.suffix.lower(), "mime_type": __import__("mimetypes").guess_type(p.name)[0]}
        if FFPROBE and p.suffix.lower() in {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".mp4", ".mov", ".webm", ".mkv", ".avi"}:
            r = subprocess.run([FFPROBE, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(p)],
                               capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                data = json.loads(r.stdout)
                fmt = data.get("format") or {}
                streams = data.get("streams") or []
                info.update({"duration": float(fmt.get("duration") or 0), "bit_rate": fmt.get("bit_rate"),
                             "format": fmt.get("format_name"),
                             "streams": [{"type": s.get("codec_type"), "codec": s.get("codec_name"),
                                          "width": s.get("width"), "height": s.get("height"),
                                          "sample_rate": s.get("sample_rate"), "channels": s.get("channels"),
                                          "language": (s.get("tags") or {}).get("language")} for s in streams]})
        else:
            info["limitation"] = "ffprobe unavailable: duration/codec metadata cannot be read"
        return info

    @staticmethod
    def extract_frames(path: str, *, count: int = 6, dest: str = "outputs/frames") -> dict:
        if not FFMPEG:
            raise MediaError("ffmpeg is not available; real frame extraction is not possible in this environment")
        p = files.resolve(path, must_exist=True)
        out_dir = files.resolve(dest)
        out_dir.mkdir(parents=True, exist_ok=True)
        probe = MediaEngine.probe(path)
        duration = float(probe.get("duration") or 0)
        n = max(1, min(24, count))
        frames = []
        for i in range(n):
            ts = (duration * (i + 0.5) / n) if duration > 0 else i
            target = out_dir / f"frame-{i+1:02d}.jpg"
            r = subprocess.run([FFMPEG, "-y", "-ss", str(round(ts, 2)), "-i", str(p),
                                "-frames:v", "1", "-q:v", "3", str(target)],
                               capture_output=True, text=True, timeout=40)
            if r.returncode == 0 and target.exists():
                frames.append({"index": i + 1, "timestamp": round(ts, 2), "path": files.rel(target)})
        return {"frames": frames, "count": len(frames), "duration": duration}

    @staticmethod
    def extract_subtitles(path: str) -> dict:
        if not FFMPEG: raise MediaError("ffmpeg unavailable; subtitle extraction not possible")
        p = files.resolve(path, must_exist=True)
        probe = MediaEngine.probe(path)
        sub_streams = [s for s in probe.get("streams", []) if s["type"] == "subtitle"]
        if not sub_streams: return {"subtitles": "", "streams": 0, "note": "No embedded subtitle stream"}
        out = config_TEMP() / f"subs-{uuid.uuid4().hex[:8]}.srt"
        r = subprocess.run([FFMPEG, "-y", "-i", str(p), "-map", "0:s:0", str(out)],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0 or not out.exists(): return {"subtitles": "", "error": r.stderr[-300:]}
        text = out.read_text(encoding="utf-8", errors="replace")
        out.unlink(missing_ok=True)
        return {"subtitles": text[:50000], "streams": len(sub_streams)}

    @staticmethod
    async def transcribe(path: str, *, model_id: str | None = None, language: str = "auto") -> dict:
        """Real transcription via OpenAI-compatible audio-capable model; honest failure otherwise."""
        p = files.resolve(path, must_exist=True)
        from app.database.models import SessionLocal
        from app.providers.manager import get_client
        from app.providers.capabilities import merge_caps
        from app.router.model_router import select_model
        with SessionLocal() as db:
            sel = select_model(db, explicit_model=model_id, require_audio_input=True)
            if not sel.model:
                raise MediaError("No provider model with verified audio_input capability. Configure a compatible model and run capability probe.")
            client = get_client(db, sel.provider)
            mime = __import__("mimetypes").guess_type(p.name)[0] or "audio/wav"
            data_url = "data:" + mime + ";base64," + base64.b64encode(p.read_bytes()).decode("ascii")
            body = {"file": data_url}
            if language and language != "auto": body["language"] = language
            try:
                resp = await client.chat(sel.model.model_id, [
                    {"role": "user", "content": [
                        {"type": "text", "text": "Transcribe this audio exactly. Output only the transcript."},
                        {"type": "input_audio", "input_audio": {"data": data_url.split(",", 1)[1], "format": p.suffix.lstrip(".")}}]}],
                    max_tokens=2000)
                text = resp.get("content", "")
                if not text: raise MediaError("Audio model returned an empty transcript")
                return {"method": "provider_audio", "model": sel.model.display_name,
                        "language": language, "text": text}
            except Exception as e:
                raise MediaError("Provider audio transcription failed: " + str(e)[:250])

    @staticmethod
    async def text_to_speech(text: str, *, dest: str = "outputs/speech.wav", model_id: str | None = None) -> dict:
        if ESPEAK and not model_id:
            p = files.resolve(dest)
            p.parent.mkdir(parents=True, exist_ok=True)
            r = await asyncio.to_thread(subprocess.run, [ESPEAK, "-w", str(p), text[:5000]],
                                        capture_output=True, text=True, timeout=60)
            if r.returncode == 0 and p.exists():
                return {"method": "local_espeak", "path": files.rel(p), "size": p.stat().st_size}
        # Provider audio/speech endpoint (OpenAI-compatible /audio/speech)
        if model_id:
            from app.database.models import SessionLocal
            from app.providers.manager import get_client
            with SessionLocal() as db:
                sel = select_model(db, explicit_model=model_id)
                if sel.provider:
                    import httpx
                    client = get_client(db, sel.provider)
                    p = files.resolve(dest); p.parent.mkdir(parents=True, exist_ok=True)
                    async with httpx.AsyncClient(timeout=60) as hc:
                        r = await hc.post(client.base_url + "/audio/speech", headers=client.headers,
                                          json={"model": model_id, "input": text[:5000], "voice": "alloy"})
                    if r.status_code == 200:
                        p.write_bytes(r.content)
                        return {"method": "provider_tts", "path": files.rel(p), "size": len(r.content)}
        raise MediaError("No working TTS backend (espeak or provider /audio/speech with verified model)")


def config_TEMP():
    from app.core import config
    return config.TEMP_DIR


media = MediaEngine()
