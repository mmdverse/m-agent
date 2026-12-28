"""Compact, redacted backend log feed for diagnostics and sharing with support."""
from __future__ import annotations

import json
import re
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import api_error, get_db
from app.core import config
from app.core.credentials import credentials
from app.database.models import ExecutionLog

router = APIRouter(prefix="/api", tags=["logs"])

_SECRET_PATTERNS = (
    re.compile(r"(?i)(sk-[A-Za-z0-9_\-]{12,})"),
    re.compile(r"(?i)(hms-[A-Za-z0-9._\-]{12,})"),
    re.compile(r"(?i)(Bearer\s+[A-Za-z0-9._\-]{12,})"),
    re.compile(r"(?i)(['\"]?(?:api[_-]?key|token|secret|password)['\"]?\s*[:=]\s*['\"]?)([A-Za-z0-9._\-+/=]{8,})"),
)
_LOG_FILES = (
    ("server", "server.log"),
    ("app", "m-agent.log"),
    ("searxng", "searxng.log"),
)
_SOURCE_ORDER = ("events", "server", "searxng", "policy", "app")
_ISO_TS = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}"
    r"(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)(?=\s|$)"
)


def scrub(text: str) -> str:
    """Redact credentials even in personal mode before logs leave the backend."""
    out = str(text or "")
    try:
        out = credentials.redact(out)
    except Exception:
        pass
    out = config.redact_secrets(out)
    for p in _SECRET_PATTERNS:
        out = p.sub(lambda m: (m.group(1) + "***REDACTED***")
                    if m.lastindex and m.lastindex > 1 else "***REDACTED***", out)
    return out


def _level_of(text: str) -> str:
    up = text.upper()
    if any(token in up for token in ("TRACEBACK", "ERROR", "CRITICAL", "EXCEPTION", " 500 ", " 502 ", " 503 ")):
        return "ERROR"
    if "WARNING" in up or "WARN" in up or "FAILED" in up or (" 4" in up and "HTTP" in up):
        return "WARN"
    return "INFO"


def _read_tail(path: Path, max_lines: int = 400) -> list[str]:
    try:
        if not path.is_file():
            return []
        with path.open("r", encoding="utf-8", errors="replace") as f:
            return f.readlines()[-max_lines:]
    except Exception:
        return []


def _compact(rows: list[dict[str, Any]], limit: int, balanced: bool) -> list[dict[str, Any]]:
    """Keep the newest rows, round-robin across sources when the feed is too large."""
    if len(rows) <= limit:
        return rows
    if not balanced:
        return rows[-limit:]
    pools: dict[str, deque[int]] = {}
    for i, row in enumerate(rows):
        pools.setdefault(row["source"], deque()).append(i)
    ordered = [key for key in _SOURCE_ORDER if key in pools]
    ordered += sorted(key for key in pools if key not in _SOURCE_ORDER)
    queues = {key: deque(reversed(list(pools[key]))) for key in ordered}
    selected: set[int] = set()
    while len(selected) < limit:
        progressed = False
        for key in ordered:
            if queues[key]:
                selected.add(queues[key].popleft())
                progressed = True
                if len(selected) >= limit:
                    break
        if not progressed:
            break
    return [row for i, row in enumerate(rows) if i in selected]


def collect_logs(*, limit: int = 200, level: str = "ALL", source: str = "all",
                 search: str = "", db: Session | None = None) -> dict[str, Any]:
    """Return a compact chronological feed of structured events + real log files."""
    limit = max(1, min(2000, int(limit or 200)))
    q = (search or "").strip().lower()
    rows: list[dict[str, Any]] = []

    if source in ("all", "events") and db is not None:
        events = db.query(ExecutionLog).order_by(ExecutionLog.id.desc()).limit(max(limit * 2, 400)).all()
        for e in reversed(events):
            lvl = str(e.level or "INFO").upper()
            msg = scrub(e.message or "")
            data = e.data if isinstance(e.data, dict) else {}
            detail = ""
            if data and lvl in ("ERROR", "WARN"):
                detail = scrub(json.dumps(data, ensure_ascii=False, default=str))[:600]
            rows.append({
                "id": f"ev-{e.id}", "ts": str(e.created_at or ""), "source": "events",
                "level": "ERROR" if lvl in ("ERROR", "CRITICAL", "FATAL") else ("WARN" if lvl in ("WARN", "WARNING") else "INFO"),
                "component": str(e.component or "runtime"), "run_id": e.run_id or "",
                "message": (msg + (f" | {detail}" if detail else ""))[:4000],
            })

    for key, name in _LOG_FILES:
        if source not in ("all", "files", key):
            continue
        for line in _read_tail(config.LOG_DIR / name, max_lines=250):
            text = scrub(line.rstrip("\r\n"))
            if not text.strip():
                continue
            ts_match = _ISO_TS.match(text)
            rows.append({
                "id": f"{key}-{len(rows)}", "ts": ts_match.group(1) if ts_match else "", "source": key,
                "level": _level_of(text), "component": "uvicorn" if key == "server" else key,
                "run_id": "", "message": text[:4000],
            })

    if source in ("all", "files", "policy"):
        for line in _read_tail(config.LOG_DIR / "policy.jsonl", max_lines=100):
            try:
                obj = json.loads(line)
            except Exception:
                continue
            err = obj.get("error")
            if not err:
                continue
            rows.append({
                "id": f"policy-{len(rows)}", "ts": str(obj.get("ts") or ""),
                "source": "policy", "level": "ERROR", "component": "policy-engine",
                "run_id": str(obj.get("run_id") or ""),
                "message": scrub(str(err))[:4000],
            })

    if level.upper() != "ALL":
        rows = [r for r in rows if r["level"] == level.upper()]
    if q:
        rows = [r for r in rows if q in (r["message"] + " " + r["component"] + " " + r["run_id"]).lower()]
    rows = _compact(rows, limit, balanced=source in ("all", "files"))
    return {
        "logs": rows,
        "count": len(rows),
        "errors": sum(1 for r in rows if r["level"] == "ERROR"),
        "warnings": sum(1 for r in rows if r["level"] == "WARN"),
        "sources": ["events", "server", "policy", "app", "searxng"],
    }


@router.get("/logs")
def backend_logs(limit: int = 200, level: str = "ALL", source: str = "all",
                 search: str = "", db: Session = Depends(get_db)):
    """Compact redacted backend logs, ready to copy and send for troubleshooting."""
    return collect_logs(limit=limit, level=level, source=source, search=search, db=db)


def _timestamp(value: Any) -> datetime | None:
    """Parse timestamps used by the app, uvicorn and SearXNG without guessing dates.

    Both a complete ISO value and a timestamp prefix followed by log text are
    accepted.  Naive values are treated as UTC, matching the rest of the app.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        if isinstance(value, (int, float)) or (isinstance(value, str) and re.fullmatch(r"\d{10}|\d{13}", value.strip())):
            try:
                seconds = float(value) / (1000 if len(str(value).strip()) == 13 else 1)
                return datetime.fromtimestamp(seconds, tz=timezone.utc)
            except (ValueError, TypeError, OSError, OverflowError):
                return None
        text = str(value).strip()
        if not text:
            return None
        candidates = [text]
        match = _ISO_TS.match(text)
        if match and match.group(1) != text:
            candidates.append(match.group(1))
        parsed = None
        for candidate in candidates:
            # Log prefixes commonly use a comma for fractional seconds.
            candidate = re.sub(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}),(\d+)", r"\1.\2", candidate)
            if candidate.endswith("Z"):
                candidate = candidate[:-1] + "+00:00"
            try:
                parsed = datetime.fromisoformat(candidate)
                break
            except ValueError:
                continue
        if parsed is None:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _line_timestamp(line: str) -> datetime | None:
    try:
        obj = json.loads(line)
        if isinstance(obj, dict):
            for key in ("timestamp", "created_at", "ts", "time"):
                parsed = _timestamp(obj.get(key))
                if parsed:
                    return parsed
    except (ValueError, TypeError):
        pass
    return _timestamp(line[:80])


def delete_old_logs(*, older_than_days: int = 30, before: str | None = None,
                    source: str = "all", db: Session) -> dict[str, Any]:
    """Delete old structured events and timestamped file lines in one operation.

    Undated lines are deliberately retained: deleting them would make it impossible
    to know whether they are old.  File replacement is atomic, so a reader never
    sees a partially written log.
    """
    valid_sources = {"all", "events", "files", "server", "app", "searxng", "policy"}
    if source not in valid_sources:
        raise ValueError(f"Unknown log source: {source}")
    if before:
        cutoff = _timestamp(before)
        if not cutoff:
            raise ValueError("before must be an ISO date or datetime")
    else:
        days = max(1, min(3650, int(older_than_days or 30)))
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    result: dict[str, Any] = {
        "cutoff": cutoff.isoformat(), "database": 0, "files": {},
        "deleted": 0, "retained_undated": 0,
    }
    if source in ("all", "events"):
        # SQLite compares ISO strings lexicographically, which is wrong when
        # rows use different timezone offsets.  Parse first, then delete in
        # bounded bulk chunks; undated database rows are retained as well.
        rows = db.query(ExecutionLog.id, ExecutionLog.created_at).all()
        old_ids = [
            row.id for row in rows
            if (stamp := _timestamp(row.created_at)) is not None and stamp < cutoff
        ]
        deleted = 0
        for start in range(0, len(old_ids), 500):
            deleted += db.query(ExecutionLog).filter(
                ExecutionLog.id.in_(old_ids[start:start + 500])
            ).delete(synchronize_session=False)
        result["database"] = deleted
        db.commit()
    names = [name for key, name in _LOG_FILES] + ["policy.jsonl"]
    if source not in ("all", "files"):
        names = [name for key, name in _LOG_FILES if key == source]
        if source == "policy":
            names = ["policy.jsonl"]
    for name in names:
        path = config.LOG_DIR / name
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        except OSError:
            continue
        kept: list[str] = []
        removed = 0
        for line in lines:
            stamp = _line_timestamp(line)
            if stamp and stamp < cutoff:
                removed += 1
            else:
                kept.append(line)
                if not stamp and line.strip():
                    result["retained_undated"] += 1
        if removed:
            tmp = path.with_name(path.name + ".delete-tmp")
            tmp.write_text("".join(kept), encoding="utf-8")
            tmp.replace(path)
        result["files"][name] = removed
    result["deleted"] = int(result["database"]) + sum(int(v) for v in result["files"].values())
    return result


@router.delete("/logs")
def delete_backend_logs(older_than_days: int = 30, before: str | None = None,
                        source: str = "all", db: Session = Depends(get_db)):
    """Bulk-delete old logs; the Logs page asks for confirmation before calling this."""
    try:
        return delete_old_logs(older_than_days=older_than_days, before=before,
                               source=source, db=db)
    except (ValueError, TypeError) as exc:
        raise api_error(exc)
