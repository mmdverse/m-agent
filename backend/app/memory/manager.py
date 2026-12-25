"""Persistent memory with 5 categories, relevance retrieval, conflict detection, project association."""
from __future__ import annotations
import hashlib, re, uuid
from collections import Counter
from typing import Any
from app.database.models import Memory, SessionLocal, utcnow


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[\w\u0600-\u06FF]{2,}", (text or "").lower())
    return set(words)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


class MemoryManager:
    CATEGORIES = {"working", "conversation", "long_term", "project", "execution"}

    def add(self, category: str, content: str, *, project_id: str | None = None,
            conversation_id: str | None = None, tags: list[str] | None = None,
            importance: float = 0.5) -> dict:
        if category not in self.CATEGORIES:
            raise ValueError(f"Invalid memory category: {category}")
        content = content.strip()
        if not content:
            raise ValueError("Memory content cannot be empty")
        h = hashlib.sha256((_norm(content) + "|" + (project_id or "")).encode()).hexdigest()[:16]
        with SessionLocal() as db:
            existing = db.query(Memory).filter_by(hash_key=h).first()
            if existing:
                existing.content = content
                existing.importance = importance
                existing.tags = tags or existing.tags
                existing.updated_at = utcnow()
                db.commit()
                db.refresh(existing)
                return self.serialize(existing, conflict=False)
            m = Memory(id=uuid.uuid4().hex[:16], category=category, content=content,
                       project_id=project_id, conversation_id=conversation_id,
                       tags=tags or [], importance=max(0.0, min(1.0, importance)), hash_key=h)
            db.add(m)
            db.commit()
            db.refresh(m)
            conflict = self._detect_conflict(db, m)
            return self.serialize(m, conflict=conflict)

    def _detect_conflict(self, db, m: Memory) -> bool:
        mt = _tokens(m.content)
        if not mt:
            return False
        for other in db.query(Memory).filter(Memory.id != m.id, Memory.category == m.category).limit(200):
            ot = _tokens(other.content)
            if len(mt & ot) >= max(2, int(0.5 * min(len(mt), len(ot)))) and _norm(other.content) != _norm(m.content):
                # Potential overlapping/conflicting memory — do not delete either; flag for review
                return True
        return False

    @staticmethod
    def serialize(m: Memory, conflict: bool = False) -> dict:
        return {"id": m.id, "category": m.category, "content": m.content,
                "project_id": m.project_id, "conversation_id": m.conversation_id,
                "tags": m.tags or [], "importance": m.importance,
                "conflict": conflict, "created_at": m.created_at, "updated_at": m.updated_at}

    def list(self, *, category: str | None = None, project_id: str | None = None,
             query: str = "", limit: int = 100) -> list[dict]:
        with SessionLocal() as db:
            q = db.query(Memory)
            if category:
                q = q.filter(Memory.category == category)
            if project_id:
                q = q.filter((Memory.project_id == project_id) | (Memory.project_id.is_(None)))
            items = q.order_by(Memory.updated_at.desc()).limit(max(limit, 300)).all()
        if query:
            qt = _tokens(query)
            items.sort(key=lambda m: len(qt & _tokens(m.content)) / max(1, len(qt)), reverse=True)
        return [self.serialize(m) for m in items[:limit]]

    def retrieve(self, query: str, *, project_id: str | None = None,
                 categories: list[str] | None = None, limit: int = 6) -> list[dict]:
        """Relevant-only retrieval; never dumps entire history into context."""
        qt = _tokens(query)
        cats = categories or ["long_term", "project", "working", "conversation"]
        with SessionLocal() as db:
            q = db.query(Memory).filter(Memory.category.in_(cats))
            if project_id:
                q = q.filter((Memory.project_id == project_id) | (Memory.project_id.is_(None)))
            items = q.order_by(Memory.updated_at.desc()).limit(300).all()
        scored = []
        for m in items:
            mt = _tokens(m.content) | _tokens(" ".join(m.tags or []))
            overlap = len(qt & mt) / max(1, len(qt))
            recency = 1.0 if "2026" in (m.updated_at or "") else 0.5
            score = overlap * 0.7 + float(m.importance or 0.5) * 0.2 + recency * 0.1
            if m.category == "project" and project_id and m.project_id == project_id:
                score += 0.15
            if overlap > 0 or (m.category == "long_term" and float(m.importance or 0) >= 0.8):
                scored.append((score, m))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{**self.serialize(m), "relevance": round(s, 3)} for s, m in scored[:limit]]

    def update(self, memory_id: str, *, content: str | None = None, importance: float | None = None,
               tags: list[str] | None = None) -> dict | None:
        with SessionLocal() as db:
            m = db.get(Memory, memory_id)
            if not m:
                return None
            if content is not None:
                m.content = content.strip()
                m.hash_key = hashlib.sha256((_norm(m.content) + "|" + (m.project_id or "")).encode()).hexdigest()[:16]
            if importance is not None:
                m.importance = max(0.0, min(1.0, importance))
            if tags is not None:
                m.tags = tags
            m.updated_at = utcnow()
            db.commit()
            db.refresh(m)
            return self.serialize(m)

    def delete(self, memory_id: str) -> bool:
        with SessionLocal() as db:
            m = db.get(Memory, memory_id)
            if not m:
                return False
            db.delete(m)
            db.commit()
            return True

    def summarize(self, *, category: str | None = None, project_id: str | None = None, limit: int = 30) -> dict:
        items = self.list(category=category, project_id=project_id, limit=limit)
        terms = Counter(t for item in items for t in _tokens(item["content"]))
        return {"count": len(items), "top_terms": [w for w, _ in terms.most_common(15)],
                "items": [{"id": i["id"], "category": i["category"], "content": i["content"][:240]} for i in items]}


memory = MemoryManager()
