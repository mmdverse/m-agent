"""Regression: natural language must never reach a remote shell as a command.

Found in the 2026-12-29 audit through the expansion e2e: for a message like
"SSH attach" (or a Persian sentence) the planner filled `ssh_exec.command` with the raw
user text, so the remote host received `/bin/bash: SSH: command not found` (exit 127)
and, worse, arbitrary prose could have been executed remotely.
"""
from __future__ import annotations

import pytest

from app.agent.planner import _ssh_command
from app.runtime.command_text import looks_like_shell_command


@pytest.mark.parametrize("text,expected", [
    ("SSH attach", "uname -a"),
    ("وضعیت سلامت را بررسی کن", "uname -a"),
    ("deploy the app please", "uname -a"),
    ("", "uname -a"),
    ("uname -a", "uname -a"),
    ("uptime", "uptime"),
    ("run systemctl status nginx", "systemctl status nginx"),
    ("execute ls -la /var/log", "ls -la /var/log"),
    ("وارد شو و `df -h` رو اجرا کن", "df -h"),
    ("`journalctl -u app --no-pager -n 50`", "journalctl -u app --no-pager -n 50"),
])
def test_ssh_command_never_derives_prose(text, expected):
    assert _ssh_command(text) == expected


@pytest.mark.parametrize("text", [
    "SSH attach", "وضعیت سلامت را بررسی کن", "deploy the app please",
    "please check the health of the server", "سلام خوبی",
])
def test_prose_is_not_a_shell_command(text):
    assert looks_like_shell_command(text) is False


@pytest.mark.parametrize("text", [
    "uname -a", "df -h", "ls /var/log", "./deploy.sh --now", "make -j4",
    "nginx -t", "python3 -m http.server 8000", "uptime",
])
def test_real_commands_are_recognised(text):
    assert looks_like_shell_command(text) is True


def test_heuristic_plan_uses_a_real_command_for_attach_message():
    """The planned ssh step for "SSH attach" must not carry the message itself."""
    from app.agent.planner import heuristic_plan
    cred = {"ssh_host": "127.0.0.1", "ssh_username": "root", "ssh_port": "22",
            "credentials": {"ssh_password": "ref:cred::run-x::ssh_password"}}
    steps = heuristic_plan("IP: 127.0.0.1 Username: root Password: hunter2 Port: 22 SSH attach",
                           "ssh_ops", {"max_steps": 8}, cred=cred)
    ssh_steps = [s for s in steps if s.get("tool_name") == "ssh_exec"]
    assert ssh_steps, [s.get("tool_name") for s in steps]
    for s in ssh_steps:
        cmd = (s.get("args") or {}).get("command", "")
        assert cmd == "uname -a", s
        assert "SSH attach" not in cmd and "hunter2" not in cmd
