"""Decide whether a piece of text is a shell command or natural-language prose.

Why (audit 2026-12-29): the planner passed the *user's message* to `ssh_exec` as the
remote command whenever it could not find a backticked command — `"SSH attach"` ran
`/bin/bash: SSH: command not found` on the remote host, and a Persian sentence
(«وضعیت سلامت را بررسی کن») was shipped to a remote shell verbatim. That is both a
correctness bug and a safety bug: natural language must never become a remote command.
"""
from __future__ import annotations

import re

# Non-Latin scripts used by our users for prose. A real command rarely starts with them.
_PROSE_SCRIPT = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u4e00-\u9fff\u3040-\u30ff]")

# Shell syntax that only appears in real commands.
_SHELL_SYNTAX = re.compile(r"[|&;<>$`]|\s-{1,2}[A-Za-z]|\w/\w|^[.~/]")

# Commands we are willing to recognise on sight (first token).
_KNOWN_BINARIES = {
    "uname", "uptime", "whoami", "id", "hostname", "date", "pwd", "ls", "cat", "head",
    "tail", "grep", "find", "df", "du", "free", "ps", "top", "env", "echo", "systemctl",
    "service", "journalctl", "nginx", "docker", "podman", "git", "curl", "wget", "ssh",
    "scp", "rsync", "python", "python3", "pip", "npm", "node", "make", "bash", "sh",
    "apt", "apt-get", "dnf", "yum", "apk", "pm2", "supervisorctl", "netstat", "ss",
    "ip", "ping", "nvidia-smi", "lscpu", "uname", "journalctl", "crontab", "stat",
}

# Prose that happens to be a single latin word mostly is not a command; short whitelist
# handles the common "attach"-style imperatives by falling back to a safe probe.
_MAX_LEN = 400


def looks_like_shell_command(text: str) -> bool:
    """True only when `text` plausibly is a command line, never for prose."""
    cmd = (text or "").strip()
    if not cmd or len(cmd) > _MAX_LEN or "\n" in cmd.strip():
        return False
    if _PROSE_SCRIPT.search(cmd):
        return False
    first = cmd.split()[0]
    if not first.isascii():
        return False
    base = first.rsplit("/", 1)[-1]
    if base in _KNOWN_BINARIES:
        return True
    # "nginx -t", "./deploy.sh --now", "ls /var/log", "make -j4"
    if _SHELL_SYNTAX.search(cmd):
        return True
    # a bare ascii word with no spaces is more likely a command than prose
    return len(cmd.split()) == 1 and re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", cmd) is not None
