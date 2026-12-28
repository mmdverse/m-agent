"""Task-relevant tool catalog selection for model calls.

Sending 143 tool schemas on every turn confuses providers and encourages
hallucinated tool-shaped text. The runtime curates a focused catalog (always
including core execution tools) while the registry remains full underneath.
"""
from __future__ import annotations

import re
from typing import Any

# No blind fixed ceiling: the catalog is cut by a token budget, with a sanity cap.
MAX_TOOLS = 20
DEFAULT_TOOL_TOKENS = 2200

CORE_TOOLS = (
    "terminal_execute", "file_read", "file_write", "file_list",
    "search_web", "system_health",
    # retrieval escape hatches: the context window is a view; these reach the source
    "artifact_read", "events_read", "memory_search",
)

DOMAIN_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("price", ("market_price", "internet_search", "search_web")),
    ("terminal", ("terminal_execute", "python_execute", "node_execute", "run_script")),
    ("shell", ("terminal_execute", "python_execute", "run_script")),
    ("command", ("terminal_execute", "python_execute")),
    ("file", ("file_read", "file_write", "file_create", "file_list", "file_search", "file_edit")),
    ("document", ("document_read", "document_summarize", "document_tables", "file_read")),
    ("pdf", ("document_read", "document_summarize", "file_read")),
    ("search", ("search_web", "search_news", "internet_search", "open_url")),
    ("news", ("search_news", "search_web", "internet_search")),
    ("browser", ("browser_navigate", "browser_click", "browser_type", "open_url")),
    ("url", ("open_url", "extract_page_content", "browser_navigate")),
    ("git", ("git_status", "git_clone", "git_commit", "git_push")),
    ("project", ("project_analyze", "project_build", "project_run_tests", "project_init")),
    ("build", ("project_build", "terminal_execute", "project_install_dependencies")),
    ("test", ("project_run_tests", "terminal_execute", "pytest" )),
    ("install", ("install_local_dependency", "terminal_execute", "project_install_dependencies")),
    ("ssh", ("ssh_connect", "ssh_exec", "ssh_system_info")),
    ("memory", ("memory_add", "memory_search", "memory_list")),
    ("skill", ("skill_discover", "skill_load")),
    ("diagnostic", ("diagnostics_run", "system_health", "resource_monitor", "log_inspect")),
    ("image", ("vision_analyze", "ocr_extract", "media_ingest")),
    ("audio", ("audio_transcribe", "media_probe", "text_to_speech")),
)


# Persian (and mixed) keywords -> the same domain buckets as the English ones.
PERSIAN_HINTS: tuple[tuple[str, str], ...] = (
    ("فایل", "file"), ("پرونده", "file"), ("ذخیره", "file"), ("بخوان", "file"),
    ("اجرا", "terminal"), ("ترمینال", "terminal"), ("دستور", "command"), ("اسکریپت", "shell"),
    ("تست", "test"), ("آزمون", "test"), ("بیلد", "build"), ("ساخت پروژه", "project"),
    ("پروژه", "project"), ("مخزن", "git"), ("گیت", "git"), ("کامیت", "git"),
    ("نصب", "install"), ("پکیج", "install"), ("وابستگی", "install"),
    ("جستجو", "search"), ("سرچ", "search"), ("تحقیق", "search"), ("خبر", "news"),
    ("سایت", "url"), ("لینک", "url"), ("وب", "url"), ("مرورگر", "browser"),
    ("تصویر", "image"), ("عکس", "image"), ("صدا", "audio"), ("ویدیو", "audio"),
    ("سند", "document"), ("پی‌دی‌اف", "pdf"), ("pdf", "pdf"), ("داکیومنت", "document"),
    ("حافظه", "memory"), ("یادت", "memory"), ("قبلا", "memory"),
    ("اس‌اس‌اچ", "ssh"), ("سرور", "ssh"), ("دیپلوی", "ssh"), ("استقرار", "ssh"),
    ("مهارت", "skill"), ("سلامت", "diagnostic"), ("لاگ", "diagnostic"), ("خطا", "diagnostic"),
    ("قیمت", "price"), ("دلار", "price"), ("بیت‌کوین", "price"),
)

# When nothing matches lexically (e.g. a Persian request against English descriptions),
# fall back to the capability family that the artifact type needs.
CATEGORY_BY_ARTIFACT: dict[str, tuple[str, ...]] = {
    "code": ("files", "terminal", "project", "git"),
    "script": ("files", "terminal"),
    "refactor": ("files", "terminal", "project", "git"),
    "doc": ("files", "document"),
    "analysis": ("terminal", "files", "web", "diagnostics"),
    "payload": ("files",),
    "config": ("files", "terminal"),
    "deploy": ("ssh", "project", "terminal"),
    "answer": ("web", "files"),
    "greeting": (),
}


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]{2,}|[\u0600-\u06ff]{3,}", str(text or "").lower()))


def select_tool_ids(
    allowed: list[str] | None,
    request: str,
    *,
    compiled: dict[str, Any] | None = None,
    max_tools: int = MAX_TOOLS,
    max_tokens: int | None = None,
) -> list[str]:
    """Return focused tool IDs for one model turn; '*' expands to relevant tools."""
    from app.tools.registry import registry

    all_ids = [t["id"] for t in registry.list() if t.get("enabled", True)]
    if not allowed or "*" not in allowed:
        return [i for i in (allowed or []) if i in all_ids]

    q = _tokens(request) | _tokens((compiled or {}).get("intent") or "")
    low = str(request or "").lower()
    extra: dict[str, int] = {}
    for word, ids in DOMAIN_HINTS:
        if word in low or word in q:
            for tid in ids:
                extra[tid] = extra.get(tid, 0) + 3
    for word, domain_key in PERSIAN_HINTS:
        if word in low:
            for hint_word, ids in DOMAIN_HINTS:
                if hint_word == domain_key:
                    for tid in ids:
                        extra[tid] = extra.get(tid, 0) + 3
    # If the plan already selected concrete tools, boost them.
    for tid in (compiled or {}).get("tool_ids") or []:
        extra[tid] = extra.get(tid, 0) + 6

    scored: list[tuple[int, str]] = []
    for row in registry.list():
        if not row.get("enabled", True):
            continue
        tid = row["id"]
        hay = _tokens(tid + " " + row.get("description", "") + " " + row.get("category", ""))
        overlap = len(q & hay)
        score = overlap * 2 + extra.get(tid, 0)
        if score > 0 or tid in CORE_TOOLS:
            scored.append((score, tid))
    # Capability fallback: keep the catalog useful even when no keyword matched.
    if len([1 for _, tid in scored if tid not in CORE_TOOLS]) < 3:
        families = CATEGORY_BY_ARTIFACT.get(str((compiled or {}).get("artifact_type") or "answer"), ())
        for row in registry.list():
            if not row.get("enabled", True):
                continue
            if row.get("category") in families:
                extra[row["id"]] = extra.get(row["id"], 0) + 2
        scored = []
        for row in registry.list():
            if not row.get("enabled", True):
                continue
            tid = row["id"]
            hay = _tokens(tid + " " + row.get("description", "") + " " + row.get("category", ""))
            score = len(q & hay) * 2 + extra.get(tid, 0)
            if score > 0 or tid in CORE_TOOLS:
                scored.append((score, tid))

    scored.sort(key=lambda x: (-x[0], x[1]))
    rows = {t["id"]: t for t in registry.list() if t.get("enabled", True)}
    # 1) core retrieval/execution tools are always in - their schemas are tiny
    chosen: list[str] = [c for c in CORE_TOOLS if c in all_ids]
    # 2) then the most relevant tools, budgeted by real schema size
    budget = int(max_tokens or DEFAULT_TOOL_TOKENS)
    used = sum(_schema_tokens(rows.get(c)) for c in chosen)
    for score, tid in scored:
        if len(chosen) >= max_tools:
            break
        if tid in chosen:
            continue
        cost = _schema_tokens(rows.get(tid))
        if used + cost > budget:
            continue
        chosen.append(tid)
        used += cost
    return chosen


def _schema_tokens(row: dict[str, Any] | None) -> int:
    if not row:
        return 0
    try:
        import json
        blob = json.dumps({"id": row.get("id"), "description": row.get("description"),
                           "parameters": (row.get("input_schema") or {}).get("properties") or {}},
                          ensure_ascii=False)
    except Exception:
        return 60
    return max(20, int(len(blob) / 3.4))
