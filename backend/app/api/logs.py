"""Compact, redacted backend log feed for diagnostics and sharing with support."""
from __future__ import annotations

import json
import re
from collections import deque
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db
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
_ISO_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:,\d+)?)")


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
