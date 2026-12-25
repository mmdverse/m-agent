"""Persist web sources with stable citation IDs and content checksums for verification."""
from __future__ import annotations
import hashlib
import uuid
from typing import Any
from urllib.parse import urlparse

from app.core.config import redact_secrets
from app.database.models import SessionLocal, WebSource, utcnow


def citation_id_for(url: str) -> str:
    base = url.split("#")[0].rstrip("/")
    return "cite-" + hashlib.sha256(base.encode("utf-8")).hexdigest()[:10]


def checksum(content: str | bytes) -> str:
    if isinstance(content, str):
        content = content.encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def save_result(url: str, *, title: str = "", snippet: str = "", content_preview: str = "",
                content_sha256: str = "", content_type: str = "", engine: str = "",
                query: str = "", status: str = "ok", run_id: str | None = None,
                project_id: str | None = None, injection_detected: bool = False,
                final_url: str = "") -> dict[str, Any]:
    cid = citation_id_for(url)
    with SessionLocal() as db:
        row = db.query(WebSource).filter_by(citation_id=cid, url=url).first()
        if not row:
            row = WebSource(id="src-" + uuid.uuid4().hex[:12], citation_id=cid, url=url)
            db.add(row)
        row.final_url = final_url or url
        row.title = redact_secrets(str(title or ""))[:1000]
        row.snippet = redact_secrets(str(snippet or ""))[:2000]
        row.content_preview = redact_secrets(str(content_preview or ""))[:4000]
        row.content_sha256 = content_sha256 or ""
        row.content_type = content_type or ""
        row.engine = engine or ""
        row.query = redact_secrets(str(query or ""))[:1000]
        row.status = status
        row.run_id = run_id
        row.project_id = project_id
        row.injection_detected = bool(injection_detected)
        row.fetched_at = utcnow()
        db.commit()
        db.refresh(row)
    return {"id": row.id, "citation_id": row.citation_id, "url": row.url,
            "title": row.title, "content_sha256": row.content_sha256,
            "injection_detected": row.injection_detected, "fetched_at": row.fetched_at}


def list_sources(*, limit: int = 50, query: str = "", run_id: str | None = None) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        q = db.query(WebSource)
        if query:
            like = f"%{query}%"
            q = q.filter(WebSource.query.like(like) | WebSource.url.like(like) | WebSource.title.like(like))
        if run_id:
            q = q.filter(WebSource.run_id == run_id)
        rows = q.order_by(WebSource.fetched_at.desc()).limit(min(max(limit, 1), 200)).all()
        return [{"id": r.id, "citation_id": r.citation_id, "url": r.url, "final_url": r.final_url,
                 "title": r.title, "snippet": r.snippet, "content_preview": r.content_preview[:800],
                 "content_sha256": r.content_sha256, "content_type": r.content_type,
                 "engine": r.engine, "query": r.query, "status": r.status,
                 "injection_detected": r.injection_detected, "verified_at": r.verified_at,
                 "fetched_at": r.fetched_at} for r in rows]


def get_source(source_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        r = db.get(WebSource, source_id)
        if not r:
            return None
        return {"id": r.id, "citation_id": r.citation_id, "url": r.url, "final_url": r.final_url,
                "title": r.title, "snippet": r.snippet, "content_preview": r.content_preview,
                "content_sha256": r.content_sha256, "content_type": r.content_type,
                "engine": r.engine, "query": r.query, "status": r.status,
                "injection_detected": r.injection_detected, "verified_at": r.verified_at,
                "fetched_at": r.fetched_at}


def mark_verified(source_id: str, matches: bool) -> None:
    with SessionLocal() as db:
        r = db.get(WebSource, source_id)
        if r:
            r.verified_at = utcnow()
            r.status = "verified" if matches else "changed"
            db.commit()
