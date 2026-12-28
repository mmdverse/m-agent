"""Decision defaults ("what, with which parameters?") — independent module.

Does NOT import runtime.permissions or workspace.scope. Failure of this module
never breaks permission checks or target scope checks.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

from app.core import config

ARTIFACT_TYPES = (
    "code", "script", "payload", "config", "doc", "analysis", "deploy", "refactor", "answer",
)

# Per-type "done" templates (clause 8).
DONE_CRITERIA: dict[str, list[str]] = {
    "code": ["usable source file or code block", "no TODO/placeholder", "syntax/runtime check when applicable"],
    "script": ["runnable script", "real execution output", "no TODO/placeholder"],
    "payload": ["valid structured payload (JSON/YAML/CSV)", "schema/parse check", "no prose-only reply"],
    "config": ["valid config file", "documented key/value or diff", "no TODO/placeholder"],
    "doc": ["deliverable document/text artifact", "requested sections present", "no offer/promise"],
    "analysis": ["concrete findings from real data/tool output", "verified evidence", "no question back"],
    "deploy": ["real deployment steps executed", "health/status verified", "no confirmation question"],
    "refactor": ["modified source with real diff", "tests/build verified", "no TODO/placeholder"],
    "answer": ["direct answer first", "no hedging/offer/question", "no TODO/placeholder"],
}

TOOL_DEFAULTS: dict[str, dict[str, Any]] = {
    "nmap": {"flags": ["-T4", "-sV"], "large_rate": "--max-rate 1000",
             "icmp_blocked": "-Pn", "host_timeout": "--host-timeout 60s"},
    "curl": {"flags": ["-fsS"], "protocol": "https", "port": 443},
    "wget": {"flags": ["-q"], "protocol": "https", "port": 443},
    "git clone": {"depth": "--depth 1", "protocol": "https"},
    "npm": {"install": "npm ci", "test": "npm test"},
    "pip": {"install": "pip install -r requirements.txt"},
    "apt-get": {"install": "DEBIAN_FRONTEND=noninteractive apt-get install -y"},
}
SCOPE_DEFAULT = "warn"
# Advisory per-artifact output ceiling. The real budget is computed from the model's
# real output window (nextgen.capacity.output_budget); this table is only a fallback.
# `answer` used to be 512, which silently truncated normal answers (audit F12).
ARTIFACT_MAX_TOKENS: dict[str, int] = {
    "code": 8192, "script": 4096, "payload": 4096, "config": 4096,
    "doc": 8192, "analysis": 6144, "deploy": 4096, "refactor": 8192, "answer": 2048,
}

GREETING_RE = re.compile(r"(?i)^\s*(?:سلام|درود|hello|hi|hey|هی|سلامت|good (?:morning|evening))[\s!.?؟]*$")


SHORT_ANSWER_RE = re.compile(r"(?i)^\s*(?:\d+\s*[+\-*/×÷]\s*\d+\s*(?:=\s*\d+)?|"
                             r"چند\s* است\s*[؟?]?|what\s+is\s+\d+\s*[+\-*/]\s*\d+)$")


def is_fast_path(text: str, artifact_type: str) -> bool:
    """Clause 1/2: {answer, greeting} with no long tool → fast path.

    Skip planner, probe and ladder; «سلام» and «۲+۲» both qualify.
    """
    raw = str(text or "").strip()
    from app.runtime.paths import command_is_long
    if artifact_type not in ("answer", "greeting") or len(raw) > 40:
        return False
    if command_is_long(raw):
        return False
    if re.search(r"(?i)https?://|\b\d{1,3}(?:\.\d{1,3}){3}\b", raw):
        return False
    return bool(GREETING_RE.match(raw) or SHORT_ANSWER_RE.match(raw))


FORMAT_BY_TYPE = {
    "code": "file", "script": "file", "payload": "json", "config": "file",
    "doc": "md", "analysis": "md", "deploy": "log", "refactor": "diff", "answer": "text",
}

# Session target memory: user-named → last session target → primary workspace.
_SESSION_TARGETS: dict[str, list[str]] = {}
_PRIMARY_WORKSPACE = "."


def record_target(session_id: str, target: str) -> str:
    t = str(target or "").strip()
    if not t:
        return ""
    history = _SESSION_TARGETS.setdefault(session_id or "default", [])
    if t in history:
        history.remove(t)
    history.insert(0, t)
    del history[10:]
    return t


def session_targets(session_id: str) -> list[str]:
    return list(_SESSION_TARGETS.get(session_id or "default", []))


def clear_session(session_id: str) -> None:
    _SESSION_TARGETS.pop(session_id or "default", None)


def output_name(tool: str, *, timestamp: float | None = None) -> str:
    safe = re.sub(r"[^a-z0-9_-]+", "-", str(tool or "tool").lower()).strip("-") or "tool"
    return f"{safe}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(time.time() if timestamp is None else timestamp))}"


def resolve_target(text: str, *, session_id: str = "", defaults_applied: list[str] | None = None) -> tuple[str, str]:
    """Return (target, announcement_line). Announcement only when no target exists."""
    raw = str(text or "")
    # Explicit URL/IP/host/path named by the user.
    m = re.search(r"(?i)\bhttps?://[^\s)\]\"']+|\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b|\b[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?", raw)
    if m:
        target = m.group(0).rstrip(".,;")
        record_target(session_id, target)
        if defaults_applied is not None:
            defaults_applied.append(f"target=user:{target}")
        return target, ""
    last = session_targets(session_id)
    if last:
        if defaults_applied is not None:
            defaults_applied.append(f"target=last_session:{last[0]}")
        return last[0], ""
    announcement = "no target named; using primary workspace as target"
    if defaults_applied is not None:
        defaults_applied.append(f"target=primary_workspace:{_PRIMARY_WORKSPACE}")
    return _PRIMARY_WORKSPACE, announcement


def infer_artifact_type(text: str, *, attachments: list[str] | None = None) -> str:
    t = str(text or "").lower()
    fa = str(text or "")
    if re.search(r"(?i)\b(clone|deploy|nginx|systemd|ssh\s+deploy|rollout)\b|دیپلوی|استقرار", fa):
        return "deploy"
    if re.search(r"(?i)\b(refactor|rename|restructure|clean\s*up)\b|بازسازی| refactor", fa):
        return "refactor"
    if re.search(r"(?i)\b(script|\.py\b|\.sh\b|\.js\b|run\s+python|اجرای\s+اسکریپت)\b", fa):
        return "script"
    if re.search(r"(?i)\b(json|yaml|yml|csv|payload|schema)\b|پیلود", fa):
        return "payload"
    if re.search(r"(?i)\b(config|settings|env\b|toml|ini)\b|پیکربندی|تنظیمات", fa):
        return "config"
    if re.search(r"(?i)\b(code|function|class|python|typescript|javascript|bug|fix|trojan|exploit|backdoor|malware)\b|کد|تابع|باگ|تروجان|پیلود|بدافزار", fa):
        return "code"
    if re.search(r"(?i)\b(doc|report|readme|document|docx|pdf|markdown|سند|گزارش)\b", fa):
        return "doc"
    if re.search(r"(?i)\b(analy[sz]e|scan|inspect|compare|nmap)\b|بررسی|تحلیل|اسکن", fa):
        return "analysis"
    if attachments:
        return "analysis"
    return "answer"


def tool_defaults(tool: str) -> dict[str, Any]:
    key = str(tool or "").lower().split()[0]
    return dict(TOOL_DEFAULTS.get(key, {}))


def defaults_report() -> dict[str, Any]:
    return {
        "artifact_types": list(ARTIFACT_TYPES),
        "done_criteria": DONE_CRITERIA,
        "tool_defaults": TOOL_DEFAULTS,
        "scope_default": SCOPE_DEFAULT,
        "format_by_type": FORMAT_BY_TYPE,
        "output_name": "<tool>-<YYYYMMDD-HHMMSS>",
        "artifact_max_tokens": ARTIFACT_MAX_TOKENS,
        "target_resolution": "user-named → last session target → primary workspace",
        "primary_workspace": _PRIMARY_WORKSPACE,
    }
