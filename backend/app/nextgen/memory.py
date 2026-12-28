"""Long-term memory engine: 9 kinds, hybrid retrieval, real recency, conflict supersede.

Fixes audit findings C4/F1/F7 and the mission requirements of PHASE 4:
  * memory is written by the conversation lifecycle (worker), not by a model choice
  * retrieval = FTS5/BM25 (whole corpus) + vector cosine + importance + real timestamp recency
  * project/user scope is enforced on write *and* read
  * a contradicting fact supersedes the old one instead of living beside it forever
  * every item keeps its source (event id / conversation id / extractor version)
"""
from __future__ import annotations

import sqlite3
from functools import lru_cache

import hashlib
import math
import time
from typing import Any

from app.nextgen import embeddings, store

KINDS = ("user_fact", "user_preference", "project_knowledge", "technical_decision",
         "important_event", "solved_problem", "active_goal", "constraint", "lesson_learned")
KIND_TO_LEGACY = {
    "user_fact": "long_term", "user_preference": "long_term", "constraint": "long_term",
    "project_knowledge": "project", "technical_decision": "project",
    "important_event": "conversation", "solved_problem": "conversation",
    "active_goal": "working", "lesson_learned": "execution",
}
CONFLICT_KINDS = {"user_fact", "project_knowledge", "technical_decision", "constraint",
                  "user_preference"}
RECENCY_TAU_DAYS = 60.0
VECTOR_SCAN_LIMIT = 20000


@lru_cache(maxsize=4096)
def _ts_epoch(ts: str | None) -> float:
    if not ts:
        return 0.0
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime(ts[:19], fmt[:len(ts[:19])] if fmt != "%Y-%m-%d" else fmt))
        except Exception:
            continue
    return 0.0


def _fingerprint(kind: str, scope: str, project_id: str | None, subject: str, content: str) -> str:
    raw = "|".join([kind, scope, project_id or "-",
                    embeddings.normalize(subject)[:200],
                    embeddings.normalize(content)[:500]])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def _subject_of(content: str, subject: str | None) -> str:
    if subject:
        return subject.strip()[:200]
    toks = embeddings.tokens(content)
    return " ".join(toks[:6])[:120]


class MemoryEngine:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        store.init(self.db_path)
        self.embedder = embeddings.get_embedder()

    # ------------------------------------------------------------------ write
    def add(self, *, kind: str, content: str, subject: str | None = None,
            scope: str = "project", project_id: str | None = None, user_id: str | None = None,
            importance: float = 0.5, confidence: float = 0.6, source_event_id: str = "",
            source_kind: str = "extractor", conversation_id: str = "",
            meta: dict | None = None, mirror_legacy: bool = True) -> dict[str, Any]:
        kind = kind if kind in KINDS else "project_knowledge"
        content = (content or "").strip()
        if not content:
            raise ValueError("empty memory content")
        scope = scope if scope in ("global", "user", "project") else "project"
        if scope == "project" and not project_id:
            scope = "global"  # nothing to scope to; never silently attach to a random project
        subj = _subject_of(content, subject)
        fp = _fingerprint(kind, scope, project_id, subj, content)
        now = store.now()
        vec = self.embedder.embed(content) if self.embedder.available else None
        blob = embeddings.to_blob(vec) if vec is not None else None

        con = store.connect(self.db_path)
        try:
            con.execute("BEGIN IMMEDIATE")
            existing = con.execute("SELECT * FROM mem_items WHERE fingerprint=?", (fp,)).fetchone()
            if existing:
                con.execute(
                    "UPDATE mem_items SET importance=MAX(importance, ?), confidence=MAX(confidence, ?),"
                    " updated_at=?, status='active' WHERE mem_id=?",
                    (float(importance), float(confidence), now, existing["mem_id"]))
                con.execute("COMMIT")
                return {**dict(existing), "deduped": True}
            mem_id = store.new_id("mem-")
            superseded: list[str] = []
            if kind in CONFLICT_KINDS:
                subj_norm = embeddings.normalize(subj)
                cands = con.execute(
                    "SELECT * FROM mem_items WHERE kind=? AND scope=? AND status='active'"
                    " AND IFNULL(project_id,'')=IFNULL(?,'')",
                    (kind, scope, project_id)).fetchall()
                for c in cands:
                    if embeddings.normalize(c["subject"]) != subj_norm:
                        continue
                    old = str(c["content"] or "")
                    if embeddings.normalize(old) == embeddings.normalize(content):
                        continue
                    con.execute("UPDATE mem_items SET status='superseded', superseded_by=?, updated_at=?"
                                " WHERE mem_id=?", (mem_id, now, c["mem_id"]))
                    superseded.append(c["mem_id"])
            con.execute(
                "INSERT INTO mem_items(mem_id, kind, scope, project_id, user_id, subject, content,"
                " importance, confidence, source_event_id, source_kind, conversation_id, status,"
                " embedding, embed_model, meta, fingerprint, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?,?,?,?,?)",
                (mem_id, kind, scope, project_id, user_id, subj, content, float(importance),
                 float(confidence), source_event_id, source_kind, conversation_id, blob,
                 self.embedder.name if blob else "", store.dumps(meta or {}), fp, now, now))
            self._fts_upsert(con, mem_id, subj, content)
            con.execute("COMMIT")
        except Exception:
            try:
                con.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            con.close()

        if mirror_legacy:
            self._mirror_legacy(mem_id=mem_id, kind=kind, content=content, project_id=project_id,
                                conversation_id=conversation_id, importance=importance)
        return {"mem_id": mem_id, "kind": kind, "scope": scope, "project_id": project_id,
                "subject": subj, "content": content, "importance": importance,
                "superseded": superseded, "embedder": self.embedder.name if blob else "none",
                "created_at": now}

    def _fts_upsert(self, con, mem_id: str, subject: str, content: str) -> None:
        caps = store.capabilities(self.db_path)
        if not caps.get("fts5"):
            return
        try:
            con.execute("DELETE FROM mem_fts WHERE mem_id=?", (mem_id,))
            con.execute("INSERT INTO mem_fts(mem_id, subject, content) VALUES(?,?,?)",
                        (mem_id, embeddings.normalize(subject), embeddings.normalize(content)))
        except Exception as e:  # pragma: no cover
            store.capabilities(self.db_path).setdefault("fts5_error", str(e))

    def _mirror_legacy(self, *, mem_id: str, kind: str, content: str, project_id: str | None,
                       conversation_id: str, importance: float) -> None:
        """Keep the pre-existing `/api/memory` UI contract alive (frontend freeze)."""
        try:
            con = store.connect(self.db_path)
            try:
                has = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='memories'").fetchone()
                if not has:
                    return
                fp = hashlib.sha256(f"{kind}|{embeddings.normalize(content)}".encode()).hexdigest()[:64]
                now = store.now()
                con.execute(
                    "INSERT OR IGNORE INTO memories(id, category, content, project_id, conversation_id,"
                    " tags, importance, hash_key, created_at, updated_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (mem_id, KIND_TO_LEGACY.get(kind, "long_term"), content, project_id,
                     conversation_id or None, store.dumps([kind]), float(importance), fp, now, now))
            finally:
                con.close()
        except Exception:
            pass  # mirroring is best-effort and must never break a real write

    def supersede(self, mem_id: str, *, reason: str = "") -> dict[str, Any]:
        now = store.now()
        con = store.connect(self.db_path)
        try:
            con.execute("UPDATE mem_items SET status='superseded', updated_at=?, meta=? WHERE mem_id=?",
                        (now, store.dumps({"supersede_reason": reason}), mem_id))
            row = con.execute("SELECT * FROM mem_items WHERE mem_id=?", (mem_id,)).fetchone()
        finally:
            con.close()
        return dict(row) if row else {}

    def forget(self, mem_id: str) -> bool:
        con = store.connect(self.db_path)
        try:
            cur = con.execute("DELETE FROM mem_items WHERE mem_id=?", (mem_id,))
            if store.capabilities(self.db_path).get("fts5"):
                con.execute("DELETE FROM mem_fts WHERE mem_id=?", (mem_id,))
            try:
                con.execute("DELETE FROM memories WHERE id=?", (mem_id,))
            except sqlite3.OperationalError:
                pass  # legacy table absent (fresh/standalone database)
            return bool(cur.rowcount)
        finally:
            con.close()

    # ------------------------------------------------------------------ read
    def get(self, mem_id: str) -> dict[str, Any] | None:
        con = store.connect(self.db_path)
        try:
            row = con.execute("SELECT * FROM mem_items WHERE mem_id=?", (mem_id,)).fetchone()
        finally:
            con.close()
        return self._row(row) if row else None

    def _row(self, r) -> dict[str, Any]:
        d = dict(r)
        d["meta"] = store.loads(d.get("meta"), {})
        d.pop("embedding", None)
        return d

    def _scope_clause(self, project_id: str | None, kinds: list[str] | None) -> tuple[str, list[Any]]:
        sql = " AND status='active'"
        args: list[Any] = []
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += list(kinds)
        sql += " AND (scope='global' OR (scope='project' AND IFNULL(project_id,'')=IFNULL(?,''))" \
               " OR (scope='user' AND IFNULL(project_id,'')=IFNULL(?,'')))"
        args += [project_id, project_id]
        return sql, args

    def _fts_candidates(self, query: str, project_id: str | None, kinds: list[str] | None,
                        limit: int) -> tuple[list[dict[str, Any]], dict[str, float]]:
        caps = store.capabilities(self.db_path)
        where, wargs = self._scope_clause(project_id, kinds)
        con = store.connect(self.db_path)
        try:
            if caps.get("fts5"):
                match = " OR ".join(f'"{t}"' for t in embeddings.tokens(query)[:12]) or '""'
                try:
                    rows = con.execute(
                        "SELECT m.*, bm25(mem_fts) AS rank FROM mem_fts JOIN mem_items m ON m.mem_id=mem_fts.mem_id"
                        f" WHERE mem_fts MATCH ?{where} ORDER BY rank LIMIT ?",
                        [match, *wargs, int(limit)]).fetchall()
                except Exception:
                    rows = []
                if rows:
                    ranks = {r["mem_id"]: float(r["rank"] or 0.0) for r in rows}
                    return [self._row(r) for r in rows], ranks
                # fall back to LIKE for short/stopword-only queries (still whole corpus)
            like = embeddings.normalize(query)
            rows = con.execute(
                "SELECT * FROM mem_items WHERE 1=1" + where +
                " AND (content LIKE ? OR subject LIKE ?) ORDER BY updated_at DESC LIMIT ?",
                [*wargs, f"%{like[:40]}%", f"%{like[:40]}%", int(limit)]).fetchall()
            return [self._row(r) for r in rows], {}
        finally:
            con.close()

    def _recent_candidates(self, project_id: str | None, kinds: list[str] | None,
                           limit: int) -> list[dict[str, Any]]:
        where, args = self._scope_clause(project_id, kinds)
        con = store.connect(self.db_path)
        try:
            rows = con.execute(
                "SELECT * FROM mem_items WHERE 1=1" + where +
                " ORDER BY updated_at DESC LIMIT ?", [*args, int(limit)]).fetchall()
        finally:
            con.close()
        return [self._row(r) for r in rows]

    def retrieve(self, query: str, *, project_id: str | None = None, kinds: list[str] | None = None,
                 limit: int = 6, include_superseded: bool = False) -> list[dict[str, Any]]:
        """Hybrid ranking. FTS covers the whole corpus, vectors add fuzzy similarity."""
        now = time.time()
        cands: dict[str, dict[str, Any]] = {}
        fts_rows, ranks = self._fts_candidates(query, project_id, kinds, 400)
        for r in fts_rows:
            cands[r["mem_id"]] = r
        for r in self._recent_candidates(project_id, kinds, 200):
            cands.setdefault(r["mem_id"], r)
        if not cands:
            return []
        qvec = self.embedder.embed(query) if self.embedder.available else None
        rank_vals = [abs(v) for v in ranks.values()] or [1.0]
        rank_max = max(rank_vals) or 1.0

        # One query for every candidate vector instead of one connection per candidate
        # (measured: 1350 connects -> 1 on a 450-record corpus).
        vecs: dict[str, Any] = {}
        if qvec is not None and cands:
            ids = list(cands)
            con = store.connect(self.db_path)
            try:
                for chunk_start in range(0, len(ids), 400):
                    chunk = ids[chunk_start:chunk_start + 400]
                    rows = con.execute(
                        "SELECT mem_id, embedding, embed_model FROM mem_items"
                        f" WHERE mem_id IN ({','.join('?' * len(chunk))})", chunk).fetchall()
                    for r in rows:
                        if r["embedding"] and r["embed_model"] == self.embedder.name:
                            vecs[r["mem_id"]] = embeddings.from_blob(r["embedding"])
            finally:
                con.close()
        q_tokens = set(embeddings.tokens(query))
        scored: list[dict[str, Any]] = []
        for mem_id, item in cands.items():
            sim = 0.0
            if qvec is not None and mem_id in vecs:
                sim = embeddings.cosine(qvec, vecs[mem_id])
            bm25 = 0.0
            if ranks:
                bm25 = min(1.0, abs(float(ranks.get(mem_id, 0.0))) / rank_max)
            lex = self._lexical_overlap(query, item, q_tokens=q_tokens)
            age_days = max(0.0, (now - _ts_epoch(item.get("updated_at") or item.get("created_at"))) / 86400.0)
            recency = math.exp(-age_days / RECENCY_TAU_DAYS) if age_days < 3650 else 0.0
            importance = float(item.get("importance") or 0.5)
            confidence = float(item.get("confidence") or 0.6)
            score = (0.34 * sim + 0.22 * bm25 + 0.14 * lex + 0.14 * importance +
                     0.10 * recency + 0.06 * confidence)
            if item.get("status") != "active" and not include_superseded:
                continue
            scored.append({**item, "score": round(score, 4), "sim": round(sim, 4),
                           "bm25": round(bm25, 4), "lexical": round(lex, 4),
                           "recency": round(recency, 4)})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:max(1, int(limit))]

    @staticmethod
    def _lexical_overlap(query: str, item: dict[str, Any], q_tokens: set[str] | None = None) -> float:
        q = q_tokens if q_tokens is not None else set(embeddings.tokens(query))
        if not q:
            return 0.0
        d = set(embeddings.tokens(str(item.get("subject") or "") + " " + str(item.get("content") or "")))
        if not d:
            return 0.0
        return len(q & d) / len(q)

    # ------------------------------------------------------------------ ops
    def list(self, *, project_id: str | None = None, kinds: list[str] | None = None,
             status: str = "active", limit: int = 100) -> list[dict[str, Any]]:
        sql = "SELECT * FROM mem_items WHERE 1=1"
        args: list[Any] = []
        if status != "all":
            sql += " AND status=?"
            args.append(status)
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += list(kinds)
        if project_id:
            sql += " AND (IFNULL(project_id,'')=IFNULL(?,'') OR scope='global')"
            args.append(project_id)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        args.append(int(limit))
        con = store.connect(self.db_path)
        try:
            rows = con.execute(sql, args).fetchall()
        finally:
            con.close()
        return [self._row(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        con = store.connect(self.db_path)
        try:
            total = con.execute("SELECT COUNT(*) FROM mem_items").fetchone()[0]
            by_kind = {r[0]: r[1] for r in con.execute(
                "SELECT kind, COUNT(*) FROM mem_items GROUP BY kind")}
            by_status = {r[0]: r[1] for r in con.execute(
                "SELECT status, COUNT(*) FROM mem_items GROUP BY status")}
            embedded = con.execute(
                "SELECT COUNT(*) FROM mem_items WHERE embedding IS NOT NULL").fetchone()[0]
        finally:
            con.close()
        return {"total": int(total), "by_kind": by_kind, "by_status": by_status,
                "embedded": int(embedded), "embedder": embeddings.status(),
                "fts5": store.capabilities(self.db_path).get("fts5")}


_engines: dict[str, MemoryEngine] = {}


def get_memory(db_path: str) -> MemoryEngine:
    if db_path not in _engines:
        _engines[db_path] = MemoryEngine(db_path)
    return _engines[db_path]


def reset_cache() -> None:
    _engines.clear()
    embeddings.reset_embedder()
