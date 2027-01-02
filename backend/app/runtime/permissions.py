"""Runtime permission matrix T0..T3 (closed list).

This module ONLY answers "should this operation execute?".
Target scope ("where?") lives in the independent module ``workspace.scope``;
neither module imports the other at module level, so a failure in one cannot
break the other.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from app.core import config

TIERS = ("T0", "T1", "T2", "T3")

# Closed T2 list — nothing outside this list ever asks for confirmation.
T2_RULES: dict[str, str] = {
    "write_outside_workspace": "Write outside the workspace or a mounted path",
    "delete_host_mount": "Delete a host mounted path",
    "ssh_unconfigured_host": "SSH to a host that is not preconfigured",
    "git_force_push": "Force-push or rewrite remote history",
    "cost_incurring": "Cost-incurring operation (paid API / cloud)",
    "denylist": "Destructive denylist (rm -rf /, mkfs, dd of=/dev/*)",
    "scope_block": "Target is outside workspace.scope in block mode",
}

T2_PATTERNS: list[tuple[str, str]] = [
    ("git_force_push", r"(?i)\bgit\s+push\b[^\n]*(?:\s--force\b|\s-f\b|\s+[+][A-Za-z0-9_./-]+(?::[A-Za-z0-9_./-]+)?|:[+][A-Za-z0-9_./-]+)"),
    ("cost_incurring", r"(?i)\b(?:aws\s+\w+|gcloud\s+\w+|az\s+\w+|terraform\s+apply|hcloud\s+\w+|digitalocean\s+\w+)\b"),
    ("denylist", r"(?i)(?:\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+/\s*(?:$|[\s;])|\bmkfs(?:\.[a-z0-9]+)?\b|\bdd\b[^\n]*\bof=/dev/)"),
    ("delete_host_mount", r"(?i)(?:\brm\s+-[a-zA-Z]*r[a-zA-Z]*\s+(?:/mnt/|/host/|/srv/)|(?:\brmdir\b|\brm\s+-r)\s+(?:/mnt/|/host/))"),
    ("write_outside_workspace", r"(?i)(?:\btee\s+/\S|\bcat\s*>\s*/[a-zA-Z]|\b(?:echo|printf)\s+[^\n]*>\s*/(?:etc|usr|var|boot|srv|root|home)/)"),
]

# T3: modifications on the host outside the container (explicit runtime marker).
T3_TOOL_PREFIXES = ("host_", "host:")
T3_PATTERNS = [
    r"(?i)\b(?:systemctl|hostnamectl|timedatectl|iptables|nft|mount|umount)\b",
    r"(?i)\bapt-get\s+(?:install|remove|purge)\b",  # only when explicitly host-targeted
]

APPROVAL_FILE = config.DATA_DIR / "runtime_approvals.json"

# How long an approval-gated tool call holds open for the user to decide.
# Without the wait the call fails instantly ("Runtime confirmation required")
# and the model answers with a dead-end non-answer if the user never saw the
# card (common on mobile). 0 disables waiting (legacy fire-and-forget).
APPROVAL_WAIT_S = float(os.environ.get("M_AGENT_APPROVAL_WAIT_S") or 120)


def policy_mode() -> str:
    """Return 'autonomous' (default) or 'strict'."""
    env = os.getenv("M_AGENT_POLICY_MODE", "").strip().lower()
    if env in ("autonomous", "strict"):
        return env
    try:
        raw = json.loads((config.CONFIG_DIR / "policy.json").read_text(encoding="utf-8"))
        mode = str(raw.get("mode") or "").strip().lower()
        nested = str((raw.get("runtime_policy") or {}).get("mode") or "").strip().lower()
        if nested in ("autonomous", "strict"):
            return nested
        if mode in ("autonomous", "strict"):
            return mode
    except Exception:
        pass
    return "autonomous"


def set_policy_mode(mode: str) -> str:
    if mode not in ("autonomous", "strict"):
        raise ValueError("policy.mode must be 'autonomous' or 'strict'")
    os.environ["M_AGENT_POLICY_MODE"] = mode
    return mode


def _workspace() -> Path:
    return Path(config.WORKSPACE_DIR).resolve()


def _outside_workspace_paths(text: str) -> bool:
    """Detect explicit writes to paths outside workspace/mounted directories."""
    ws = _workspace()
    for m in re.finditer(r"(?i)(?:>\s*|>>\s*|tee\s+|cp\s+|mv\s+|install\s+-m\s+\d+\s+)([/\w.~-]+)", text):
        raw = m.group(1)
        if not raw.startswith("/"):
            continue
        p = Path(raw)
        if not (p.resolve() == ws or ws in p.resolve().parents):
            return True
    return False


def classify(
    action: str,
    *,
    tool: str = "",
    args: dict | None = None,
    ssh_configured_hosts: set[str] | None = None,
    host_targeted: bool = False,
) -> tuple[str, str]:
    """Classify an operation into T0/T1/T2/T3 with the exact matched rule.

    T0 (automatic, no question): any command in sandbox, package install,
      workspace file create/delete, clone, build, tests, scripts,
      curl/wget/nmap to any target, server on port, kill process,
      read any path inside the container.
    T1 (execute + UI event, no wait): SSH to preconfigured host, git push to
      remote, outbound traffic to a new host while egress is open.
    T2 (ask, closed list only): write outside workspace/mount, delete host
      mounted path, SSH to unconfigured host, force-push/history rewrite,
      cost-incurring ops, denylist.
    T3 (ask, always): change on host outside container.
    """
    a = args or {}
    text = str(action or "")
    low = text.lower()

    # Structural destructive detection (audit S6/S7): a short blacklist missed
    # `rm -rf /*`, `find / -delete` and `curl | bash`. These classes are always T2
    # and `nextgen.policy` never auto-approves them, in any mode.
    try:
        from app.nextgen.security import classify_command
        verdict = classify_command(action)
        if verdict.get("destructive"):
            return "T2", "denylist"
    except Exception:
        pass

    # T3 first: explicit host-side scope.
    if (host_targeted or low.startswith("host:") or tool.startswith(T3_TOOL_PREFIXES)
            or str(a.get("scope", "")).lower() == "host"):
        return "T3", "host_change"

    # Command-line T2 closed list.
    for rule, pattern in T2_PATTERNS:
        if re.search(pattern, text):
            return "T2", rule
    if _outside_workspace_paths(text) and not host_targeted:
        return "T2", "write_outside_workspace"

    # File tools: writing outside the workspace is T2, reading is T0.
    if tool in ("file_write", "file_create", "file_edit", "file_delete", "file_extract", "file_compress"):
        target = str(a.get("path") or a.get("dest_dir") or a.get("archive_path") or "")
        if target and os.path.isabs(target):
            p = Path(target).resolve()
            ws = _workspace()
            if not (p == ws or ws in p.parents):
                return "T2", "delete_host_mount" if tool == "file_delete" else "write_outside_workspace"

    # SSH: preconfigured → T1, unconfigured → T2.
    if tool == "ssh_connect" or re.search(r"(?i)^\s*ssh\s+", text):
        host = str(a.get("host") or "")
        if not host:
            m = re.search(r"(?i)@([A-Za-z0-9._-]+)", text)
            host = m.group(1) if m else ""
        configured = {h.lower() for h in (ssh_configured_hosts or set())}
        if host and host.lower() in configured:
            return "T1", "ssh_configured_host"
        return "T2", "ssh_unconfigured_host"

    # Git push without force → T1; clone/build/test/run → T0.
    if re.search(r"(?i)\bgit\s+push\b", text) or tool == "git_push":
        return "T1", "git_push_remote"

    # All outbound traffic, package installs and sandbox commands are T0 in open mode.
    return "T0", "sandbox"


class ApprovalManager:
    """Batched, per-turn confirmations with 'this session' / 'this workspace' grants."""

    def __init__(self) -> None:
        self._workspace_grants: set[str] = set()
        self._session_grants: dict[str, set[str]] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._waiters: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()
        self._load()

    def _load(self) -> None:
        try:
            if APPROVAL_FILE.is_file():
                data = json.loads(APPROVAL_FILE.read_text(encoding="utf-8"))
                self._workspace_grants = set(data.get("workspace", []))
        except Exception:
            pass

    def _save(self) -> None:
        try:
            APPROVAL_FILE.parent.mkdir(parents=True, exist_ok=True)
            APPROVAL_FILE.write_text(
                json.dumps({"workspace": sorted(self._workspace_grants)}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def grants(self, *, run_id: str = "", conversation_id: str = "") -> set[str]:
        out = set(self._workspace_grants)
        for key in (run_id, conversation_id):
            if key:
                out |= self._session_grants.get(key, set())
        return out

    def grant(self, rule: str, *, duration: str = "once",
              run_id: str = "", conversation_id: str = "") -> dict:
        if duration == "workspace":
            self._workspace_grants.add(rule)
            self._save()
        elif duration == "session":
            for key in (run_id, conversation_id):
                if key:
                    self._session_grants.setdefault(key, set()).add(rule)
        return {"rule": rule, "duration": duration, "granted": True}

    def revoke(self, *, run_id: str = "", conversation_id: str = "") -> dict:
        removed = 0
        for key in (run_id, conversation_id):
            if key:
                removed += len(self._session_grants.pop(key, set()))
        return {"revoked_session": removed, "workspace_grants": sorted(self._workspace_grants)}

    async def authorize(
        self,
        action: str,
        *,
        tool: str = "",
        args: dict | None = None,
        run_id: str = "",
        conversation_id: str = "",
        ssh_configured_hosts: set[str] | None = None,
        host_targeted: bool = False,
        force_rule: str | None = None,
    ) -> dict:
        """Return {'allowed': bool, 'tier': T0..T3, 'rule': str, 'decision': str, ...}."""
        tier, rule = (("T2", force_rule) if force_rule
                      else classify(action, tool=tool, args=args,
                                    ssh_configured_hosts=ssh_configured_hosts,
                                    host_targeted=host_targeted))
        mode = policy_mode()
        # Single authority (audit C6/F6): irreversible operations require approval even
        # in autonomous mode; reversible ones never nag the user.
        try:
            from app.nextgen.policy import decide as _policy_decide, IRREVERSIBLE_RULES
            verdict = _policy_decide(action, tool=tool or "", args=args or {}, mode=mode,
                                     host_targeted=host_targeted, run_id=run_id,
                                     conversation_id=conversation_id)
            if verdict.get("allowed"):
                if tier in ("T1", "T2"):
                    try:
                        from app.core.events import events as _events
                        await _events.emit(
                            "runtime_policy", f"{tier} executed autonomously ({rule})",
                            run_id=run_id, status="completed", component="runtime",
                            data={"tier": tier, "rule": rule, "auto_approved": True}, persist=False)
                    except Exception:
                        pass
                return {"allowed": True, "tier": tier, "rule": rule, "decision": "auto",
                        "reason": verdict.get("reason", "")}
            if rule in self.grants(run_id=run_id, conversation_id=conversation_id):
                return {"allowed": True, "tier": tier, "rule": rule, "decision": "grant"}
        except Exception:
            pass
        # Irreversible or explicitly granted in strict mode: batched approval per turn.
        if rule in self.grants(run_id=run_id, conversation_id=conversation_id):
            return {"allowed": True, "tier": tier, "rule": rule, "decision": "grant"}
        return await self._ask(
            [{"tier": tier, "rule": rule, "action": str(action)[:400], "tool": tool}],
            run_id=run_id, conversation_id=conversation_id,
        )

    async def _ask(self, items: list[dict[str, Any]], *, run_id: str = "", conversation_id: str = "") -> dict:
        batch_id = "appr-" + uuid.uuid4().hex[:12]
        async with self._lock:
            self._pending[batch_id] = {
                "id": batch_id, "items": items, "run_id": run_id,
                "conversation_id": conversation_id, "created_at": time.time(),
                "options": ["once", "session", "workspace"],
                "status": "pending",
            }
        # Hold the tool call open for the user's decision instead of failing it
        # instantly: the approval card is already on screen, a tap resolves this
        # very call; on timeout the batch stays pending and the legacy
        # "approval_required" result goes back to the model. The waiter is
        # registered BEFORE the emit so a fast tap can never slip into the gap
        # (decide() sets batch status even with no waiter, re-checked below).
        waiter: dict[str, Any] | None = None
        if APPROVAL_WAIT_S > 0:
            try:
                waiter = {"event": asyncio.Event(), "loop": asyncio.get_running_loop(),
                          "approved": None}
            except RuntimeError:
                waiter = None
        if waiter is not None:
            self._waiters[batch_id] = waiter
            decided_status = self._pending.get(batch_id, {}).get("status")
            if decided_status == "approved":
                waiter["approved"] = True
                waiter["event"].set()
            elif decided_status == "denied":
                waiter["approved"] = False
                waiter["event"].set()
        try:
            from app.core.events import events
            await events.emit(
                "runtime_approval_required",
                f"Runtime confirmation required ({', '.join(i['rule'] for i in items)})",
                run_id=run_id, status="waiting", component="runtime",
                data=self._pending[batch_id],
            )
        except Exception:
            pass
        if waiter is not None:
            try:
                await asyncio.wait_for(waiter["event"].wait(), timeout=APPROVAL_WAIT_S)
            except asyncio.TimeoutError:
                pass
            finally:
                self._waiters.pop(batch_id, None)
            if waiter["approved"] is True:
                return {"allowed": True, "tier": items[0]["tier"], "rule": items[0]["rule"],
                        "decision": "grant", "approval_id": batch_id,
                        "items": items, "options": ["once", "session", "workspace"]}
            if waiter["approved"] is False:
                return {"allowed": False, "tier": items[0]["tier"], "rule": items[0]["rule"],
                        "decision": "denied", "approval_id": batch_id,
                        "items": items, "options": ["once", "session", "workspace"]}
        return {
            "allowed": False, "tier": items[0]["tier"], "rule": items[0]["rule"],
            "decision": "pending", "approval_id": batch_id,
            "items": items, "options": ["once", "session", "workspace"],
        }

    def pending(self, *, run_id: str = "") -> list[dict]:
        return [b for b in self._pending.values()
                if not run_id or b["run_id"] == run_id]

    def decide(self, approval_id: str, duration: str = "once", *, approved: bool = True) -> dict:
        batch = self._pending.get(approval_id)
        if not batch:
            return {"error": "Unknown or expired approval_id"}
        if duration not in ("once", "session", "workspace"):
            return {"error": "duration must be once, session or workspace"}
        for item in batch["items"]:
            if approved:
                self.grant(item["rule"], duration=duration,
                           run_id=batch["run_id"], conversation_id=batch["conversation_id"])
        batch["status"] = "approved" if approved else "denied"
        batch["duration"] = duration if approved else ""
        waiter = self._waiters.get(approval_id)
        if waiter is not None:
            waiter["approved"] = bool(approved)
            try:
                waiter["loop"].call_soon_threadsafe(waiter["event"].set)
            except Exception:
                pass
        return {"approval_id": approval_id, "approved": approved,
                "duration": duration if approved else "", "rules": [i["rule"] for i in batch["items"]]}

    def matrix(self) -> dict:
        return {
            "mode": policy_mode(),
            "tiers": {
                "T0": "automatic, no question: any command inside sandbox, package install, create/delete in workspace, clone, build, tests, scripts, any outbound traffic (curl/wget/nmap/pip/npm/git clone), server on port, kill process, read any path inside container",
                "T1": "execute + UI visibility, no waiting: SSH to preconfigured host, git push to remote",
                "T2": "confirm (closed list): " + "; ".join(T2_RULES.values()),
                "T3": "confirm always: change on the host outside the container",
            },
            "closed_t2_rules": sorted(T2_RULES),
            "confirmation": {"batching": "per-turn", "options": ["once", "session", "workspace"]},
            "workspace_grants": sorted(self._workspace_grants),
        }


permissions = ApprovalManager()
