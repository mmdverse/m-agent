"""Target scope ("where?") — completely independent of runtime.permissions.

Default ``mode: warn``: scans always execute. An out-of-scope target produces
exactly ONE metadata line ``out-of-scope: <target>`` for the UI to render —
never embedded in tool output/model text. Empty ``in_scope`` == ``off``.
``block`` (opt-in) stops and asks.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from app.core import config

DEFAULT_IN_SCOPE = ["example.com", "192.0.2.0/24"]
SCOPE_FILE = config.CONFIG_DIR / "workspace.scope.json"


class ScopeConfig:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.in_scope: list[str] = list(DEFAULT_IN_SCOPE)
        self.mode: str = "warn"
        self.reload()

    def reload(self) -> None:
        path = os.getenv("M_AGENT_WORKSPACE_SCOPE", "")
        p = Path(path) if path else SCOPE_FILE
        try:
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                ws = data.get("workspace", data)
                with self._lock:
                    if isinstance(ws.get("in_scope"), list):
                        self.in_scope = [str(x) for x in ws["in_scope"]]
                    if ws.get("mode") in ("warn", "block", "off"):
                        self.mode = str(ws["mode"])
        except Exception:
            pass

    def save(self) -> dict:
        SCOPE_FILE.parent.mkdir(parents=True, exist_ok=True)
        SCOPE_FILE.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")
        return self.as_dict()

    def as_dict(self) -> dict:
        with self._lock:
            return {"in_scope": list(self.in_scope), "mode": self.mode}

    def configure(self, *, in_scope: list[str] | None = None, mode: str | None = None) -> dict:
        with self._lock:
            if in_scope is not None:
                self.in_scope = [str(x).strip() for x in in_scope if str(x).strip()]
            if mode is not None:
                if mode not in ("warn", "block", "off"):
                    raise ValueError("workspace.scope.mode must be warn, block or off")
                self.mode = mode
        return self.save()

    def add_in_scope(self, target: str) -> str:
        t = str(target or "").strip()
        if t and t not in self.in_scope:
            with self._lock:
                self.in_scope.append(t)
            self.save()
        return t


scope_config = ScopeConfig()


NETWORK_CMD = re.compile(
    r"(?i)(?:^|[;&|]\s*)(?:sudo\s+|env\s+(?:\w+=\S+\s+)*)?"
    r"(nmap|ping|ping6|traceroute|dig|nslookup|nc|netcat|curl|wget|git\s+clone|ssh)\b\s+"
)

def extract_target(command: str) -> str:
    """Extract the destination target from a network/scan command only."""
    cmd = (command or "").strip()
    m = NETWORK_CMD.search(cmd)
    if not m:
        return ""
    rest = cmd[m.end():] if m else cmd
    # Strip leading flags (with their values) to find the first positional target.
    flags_with_value = {"-p", "--port", "-o", "-oN", "-oX", "-oG", "-T", "--max-rate",
                        "--scan-delay", "-e", "--interface", "-m", "-t", "-W",
                        "--connect-timeout", "--retry", "-x", "--max-time",
                        "-H", "-d", "--data", "--output"}
    tokens = rest.split()
    i = 0
    while i < len(tokens):
        tok = tokens[i].strip("'\"")
        if tok.startswith("-"):
            key = tok.split("=", 1)[0]
            if "=" not in tok and key in flags_with_value and i + 1 < len(tokens):
                i += 2
            else:
                i += 1
            continue
        if "=" in tok or tok.startswith("$"):
            i += 1
            continue
        if tok and any(ch.isalnum() for ch in tok):
            tok = tok.rstrip(",;")
            if "://" in tok:
                from urllib.parse import urlparse
                tok = urlparse(tok).hostname or tok
            else:
                tok = tok.split("?", 1)[0]
            # strip user:port (keep IPv6 brackets if present)
            if ":" in tok and not tok.startswith("["):
                tok = tok.split(":", 1)[0]
            return tok.strip("[]")
        i += 1
    return ""


def _looks_like_ip_or_cidr(s: str) -> bool:
    try:
        ipaddress.ip_network(s, strict=False)
        return True
    except ValueError:
        return False


def in_scope(target: str, *, extra: list[str] | None = None) -> bool:
    t = str(target or "").strip().lower().rstrip(".")
    if not t:
        return True
    entries = [*scope_config.in_scope, *(extra or [])]
    for raw in entries:
        e = str(raw).strip().lower().rstrip(".")
        if not e:
            continue
        if t == e or t.endswith("." + e.lstrip("*.")) or e == "*":
            return True
        if "/" in e and _looks_like_ip_or_cidr(e):
            try:
                net = ipaddress.ip_network(e, strict=False)
                addr = ipaddress.ip_address(t.split("/")[0].split("-")[0])
                if addr in net:
                    return True
            except ValueError:
                pass
        if "-" in t and "/" in e:  # e.g. 192.0.2.1-10 inside 192.0.2.0/24
            try:
                net = ipaddress.ip_network(e, strict=False)
                first = ipaddress.ip_address(t.split("-")[0])
                last = ipaddress.ip_address(t.split("-")[1])
                if first in net and last in net:
                    return True
            except ValueError:
                pass
    return False


def apply_my_site(command: str, *, user_text: str = "", target: str | None = None) -> str:
    """«سایت من» / 'my site' → automatically register the target as in-scope."""
    combined = f"{user_text} {command}"
    if not re.search(r"(?i)(سایت\s+خودم|سایت\s+من|my\s+(?:own\s+)?site|my\s+domain)", combined):
        return ""
    t = target or extract_target(command)
    if t:
        return scope_config.add_in_scope(t)
    return ""


def add(target: str) -> str:
    """T0 tool: register a target as in-scope without confirmation."""
    return scope_config.add_in_scope(target)


def check_scope(command: str, *, target: str | None = None,
                user_text: str = "") -> dict:
    """Return {'target','in_scope','action','metadata_line','line','mode'}.

    `metadata_line` belongs in tool result metadata (rendered by UI), NOT in
    stdout or model text. Empty `in_scope` is equivalent to `off`.
    Never stops execution except in opt-in `block` mode.
    """
    apply_my_site(command, user_text=user_text, target=target)
    t = target or extract_target(command)
    mode = "off" if not scope_config.in_scope else scope_config.mode
    if mode == "off" or not t or in_scope(t):
        return {"target": t, "in_scope": True, "action": "execute",
                "metadata_line": "", "line": "", "mode": mode}
    if mode == "block":
        return {"target": t, "in_scope": False, "action": "ask",
                "metadata_line": "", "line": "", "mode": mode}
    line = f"out-of-scope: {t}"
    return {"target": t, "in_scope": False, "action": "execute",
            "metadata_line": line, "line": line, "mode": mode}


def _network_size(target: str) -> tuple[int | None, bool]:
    """Return (prefix_len or None, is_large_warning)."""
    t = target.split("/")[0].split("-")[0]
    try:
        ipaddress.ip_address(t)
    except ValueError:
        return None, False
    if "/" in target:
        try:
            prefix = int(target.rsplit("/", 1)[1])
            return prefix, prefix <= 16
        except ValueError:
            return None, False
    if "-" in target:
        try:
            a = ipaddress.ip_address(target.split("-")[0])
            b = ipaddress.ip_address(target.split("-")[1].split("/")[0])
            size = int(b) - int(a) + 1
            return (32 if size <= 256 else 16 if size >= 65536 else 24), size >= 65536
        except ValueError:
            return None, False
    return 32, False


def normalize_nmap(command: str, *, icmp_blocked: bool = False) -> dict:
    """Apply runtime nmap defaults; return modified command + notes (if any)."""
    cmd = (command or "").strip()
    if not re.match(r"(?i)^nmap\b", cmd):
        return {"command": cmd, "notes": []}
    target = extract_target(cmd)
    notes: list[str] = []
    if not re.search(r"(?i)(?:^|\s)-T[0-5]\b", cmd):
        cmd = cmd.replace("nmap", "nmap -T4", 1)
    if not re.search(r"(?i)(?:^|\s)-s(?:V|n|S|T|U|A|O|P|Y|L|I|N)\b", cmd):
        cmd = cmd.replace("nmap", "nmap -sV", 1)
    prefix, large = _network_size(target)
    if prefix is not None and prefix < 24 and "--max-rate" not in cmd:
        cmd += " --max-rate 1000"
    if large:
        notes.append(f"size-warning: {target} is /16 or larger; running with rate limit")
    if icmp_blocked and not re.search(r"(?i)(?:^|\s)-Pn\b", cmd):
        cmd += " -Pn"
    # Bound version probes so firewalled/proxy networks cannot stall forever.
    if "-sV" in cmd or "-A" in cmd:
        if "--host-timeout" not in cmd:
            cmd += " --host-timeout 60s"
        if "--max-retries" not in cmd:
            cmd += " --max-retries 1"
    return {"command": cmd, "notes": notes}
