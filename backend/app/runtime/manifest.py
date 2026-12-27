"""Universal Execution Runtime: capability manifest and agent access policy.

One canonical catalog over the existing tool registry — never a parallel tool system.
"""
from __future__ import annotations
import shutil
from typing import Any

# Canonical domains of the universal runtime, mapped to real tools already in ToolRegistry.
RUNTIME_DOMAINS: dict[str, dict[str, Any]] = {
    "terminal_shell": {
        "label": "Terminal & Shell",
        "tools": ["terminal_execute", "python_execute", "node_execute", "run_script",
                  "install_local_dependency", "process_inspect", "process_stop", "process_status"],
        "clis": ["bash", "python3", "node", "git", "gh", "zip", "unzip", "tar",
                 "curl", "wget", "nmap", "jq", "ffmpeg"],
    },
    "filesystem": {
        "label": "File System & Uploads",
        "tools": ["file_read", "file_write", "file_edit", "file_create", "file_rename",
                  "file_copy", "file_move", "file_delete", "file_list", "file_search",
                  "file_compress", "file_extract", "file_generate"],
        "clis": ["zip", "unzip", "tar"],
    },
    "development": {
        "label": "Development Environment",
        "tools": ["git_clone", "git_pull", "git_status", "git_diff", "git_log", "git_branches",
                  "git_scan_secrets", "git_protect_sensitive", "git_commit", "git_push",
                  "github_clone", "project_init", "project_analyze", "project_generate_files",
                  "project_run_tests", "project_build", "terminal_execute", "python_execute",
                  "node_execute", "run_script", "install_local_dependency"],
        "clis": ["git", "gh", "python3", "node", "npm", "pip3"],
    },
    "browser": {
        "label": "Browser Automation",
        "tools": ["browser_navigate", "browser_back", "browser_forward", "browser_click",
                  "browser_type", "browser_scroll", "browser_screenshot", "browser_fill_form",
                  "browser_submit_form", "browser_download", "browser_manage_tabs",
                  "browser_inspect", "browser_performance"],
        "clis": [],
    },
    "ssh_remote": {
        "label": "SSH & Remote Execution",
        "tools": ["ssh_connect", "ssh_sessions", "ssh_disconnect", "ssh_reconnect",
                  "ssh_exec", "ssh_system_info", "ssh_processes", "ssh_open_ports",
                  "ssh_logs", "ssh_service", "ssh_nginx", "ssh_upload", "ssh_download",
                  "ssh_list_remote", "deploy_detect", "deploy_start", "deploy_health",
                  "deploy_rollback", "deploy_history"],
        "clis": ["ssh", "scp"],
    },
    "multimodal": {
        "label": "Multimodal & Documents",
        "tools": ["media_ingest", "vision_analyze", "ocr_extract", "multimodal_understand",
                  "document_read", "document_tables", "document_summarize", "media_probe",
                  "media_frames", "audio_transcribe"],
        "clis": ["ffmpeg", "ffprobe", "tesseract"],
    },
}

# Core tools granted to EVERY agent (subject to permission tier) so no agent is
# disabled merely because the selected model has no native tool calling.
UNIVERSAL_CORE_TOOLS = [
    "terminal_execute", "python_execute", "node_execute", "run_script",
    "install_local_dependency", "process_inspect", "process_stop",
    "file_read", "file_write", "file_edit", "file_create", "file_rename",
    "file_copy", "file_move", "file_list", "file_search", "file_compress",
    "file_extract", "file_generate",
    "browser_navigate", "browser_click", "browser_type", "browser_fill_form",
    "browser_submit_form", "browser_download", "browser_manage_tabs", "browser_inspect",
    "git_clone", "git_status", "git_diff", "git_commit",
    "ssh_connect", "ssh_exec", "ssh_upload", "ssh_download",
]

READ_ONLY_AGENTS = {"security", "memory", "verifier", "credentials_agent"}
READ_ONLY_TOOLS = [
    "terminal_execute", "python_execute", "node_execute", "process_inspect",
    "file_read", "file_list", "file_search", "browser_navigate", "browser_inspect",
    "browser_manage_tabs", "git_status", "git_diff", "ssh_exec",
]


def access_tools(agent_id: str | None, *, available: set[str] | None = None) -> list[str]:
    """Return runtime tools this agent may use in addition to its declared tools."""
    base = READ_ONLY_TOOLS if agent_id in READ_ONLY_AGENTS else UNIVERSAL_CORE_TOOLS
    return [t for t in base if available is None or t in available]


def cli_capabilities() -> dict[str, bool]:
    clis = sorted({c for d in RUNTIME_DOMAINS.values() for c in d["clis"]} | {
        "docker", "podman", "pkg", "apt-get", "apk", "dnf", "pacman",
        # Clause 5 preinstalled toolchain — only real detected binaries are reported True.
        "nc", "dig", "nslookup", "host", "rg", "gcc", "make", "ip", "ss", "ssh", "scp",
    })
    return {c: bool(shutil.which(c)) for c in clis}


def runtime_manifest(*, available_tools: set[str] | None = None) -> dict[str, Any]:
    from app.terminal.executor import terminal
    domains = {}
    for key, dom in RUNTIME_DOMAINS.items():
        tools = [t for t in dom["tools"] if available_tools is None or t in available_tools]
        domains[key] = {"label": dom["label"], "tools": tools,
                        "clis": {c: bool(shutil.which(c)) for c in dom["clis"]}}
    return {
        "name": "Universal Execution Runtime",
        "version": 1,
        "model_independent": True,
        "domains": domains,
        "clis": cli_capabilities(),
        "isolation": terminal.isolation_report(),
        "policy": __import__("app.runtime.metrics", fromlist=["metrics"]).metrics.policy_stats(),
        "paths": __import__("app.runtime.paths", fromlist=["path_report"]).path_report(),
        "reluctance": __import__("app.runtime.reluctance", fromlist=["report"]).report(),
        "concurrency": __import__("app.runtime.concurrency", fromlist=["gate"]).gate.stats(),
        "budgets": __import__("app.runtime.budgets", fromlist=["JobBudgets"]).JobBudgets().report(),
        "no_time_limits": True,
        "uploads": "uploads",
    }
