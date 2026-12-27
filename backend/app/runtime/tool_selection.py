"""Task-relevant tool catalog selection for model calls.

Sending 143 tool schemas on every turn confuses providers and encourages
hallucinated tool-shaped text. The runtime curates a focused catalog (always
including core execution tools) while the registry remains full underneath.
"""
from __future__ import annotations

import re
from typing import Any

MAX_TOOLS = 24

CORE_TOOLS = (
    "terminal_execute", "file_read", "file_write", "file_list",
    "search_web", "market_price", "system_health",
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


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]{2,}|[\u0600-\u06ff]{3,}", str(text or "").lower()))


def select_tool_ids(
    allowed: list[str] | None,
    request: str,
    *,
    compiled: dict[str, Any] | None = None,
    max_tools: int = MAX_TOOLS,
) -> list[str]:
    """Return focused tool IDs for one model turn; '*' expands to relevant tools."""
    from app.tools.registry import registry

    all_ids = [t["id"] for t in registry.list() if t.get("enabled", True)]
    if not allowed or "*" not in allowed:
        return [i for i in (allowed or []) if i in all_ids]

    q = _tokens(request) | _tokens((compiled or {}).get("intent") or "")
    extra: dict[str, int] = {}
    for word, ids in DOMAIN_HINTS:
        if word in str(request or "").lower() or word in q:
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
    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen = [tid for _, tid in scored if _ > 0][:max_tools]
    for core in CORE_TOOLS:
        if core in all_ids and core not in chosen:
            chosen.append(core)
    return chosen[:max(max_tools, len(CORE_TOOLS))]
