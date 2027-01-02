"""Clauses 1-9: independent permission matrix / target scope, network, container,
toolchain, wall clock & background jobs. Real execution where practical."""
from __future__ import annotations

import asyncio
import importlib
import os
import sys
import time
from pathlib import Path

import pytest

from app.core import config
from app.terminal.executor import terminal


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path)
    monkeypatch.setenv("M_AGENT_POLICY_MODE", "autonomous")
    from app.workspace.scope import scope_config
    monkeypatch.setattr(scope_config, "in_scope", ["example.com", "192.0.2.0/24"])
    monkeypatch.setattr(scope_config, "mode", "warn")
    return tmp_path


# --- Clause 1: two independent modules --------------------------------------

# --- Approval wait: a gated call must wait for the user's decision ---------
# Excel-follow-up failure, 2026-08-10: a read-only openpyxl heredoc was gated,
# _ask returned pending instantly, the agent gave up and never answered.
# A tap on the approval card now resolves the in-flight call.)

def test_approval_call_holds_open_until_decided(tmp_path, monkeypatch):
    import asyncio
    from app.runtime import permissions
    monkeypatch.setenv("M_AGENT_POLICY_MODE", "strict")
    monkeypatch.setattr(permissions, "APPROVAL_WAIT_S", 5.0)
    monkeypatch.setattr(permissions, "APPROVAL_FILE", tmp_path / "approvals.json")
    mgr = permissions.ApprovalManager()

    async def scenario():
        async def call():
            return await mgr.authorize(
                "rm -rf /", tool="terminal_execute",
                args={"command": "rm -rf /"},
                conversation_id="c1")

        task = asyncio.create_task(call())
        approval_id = ""
        for _ in range(100):
            await asyncio.sleep(0.01)
            async with mgr._lock:
                if mgr._pending:
                    approval_id = next(iter(mgr._pending))
                    break
        assert approval_id, "approval was never registered"
        decided = mgr.decide(approval_id, approved=True, duration="session")
        result = await asyncio.wait_for(task, timeout=3)
        assert decided["approved"] is True
        assert result["allowed"] is True, result
        assert result["decision"] == "grant"

    asyncio.run(scenario())


def test_approval_timeout_stays_pending_and_safe(tmp_path, monkeypatch):
    import asyncio
    from app.runtime import permissions
    monkeypatch.setattr(permissions, "APPROVAL_WAIT_S", 0.2)
    monkeypatch.setattr(permissions, "APPROVAL_FILE", tmp_path / "approvals.json")
    mgr = permissions.ApprovalManager()

    async def scenario():
        result = await mgr.authorize(
            "rm -rf /", tool="terminal_execute",
            args={"command": "rm -rf /"},
            conversation_id="c1")
        assert result["allowed"] is False
        assert result["decision"] == "pending"
        assert result["approval_id"] in mgr._pending

    asyncio.run(scenario())


def test_permissions_and_scope_are_separate_modules():
    from app.runtime import permissions
    from app.workspace import scope
    assert permissions.__name__ == "app.runtime.permissions"
    assert scope.__name__ == "app.workspace.scope"
    p_src = open(permissions.__file__).read()
    s_src = open(scope.__file__).read()
    assert "from app.workspace" not in p_src and "import app.workspace" not in p_src
    assert "from app.runtime" not in s_src and "import app.runtime" not in s_src


def test_one_module_broken_does_not_break_the_other(monkeypatch, workspace):
    from app.workspace import scope as scope_mod
    # Simulate runtime.permissions failing to import / missing.
    monkeypatch.setitem(sys.modules, "app.runtime.permissions", None)
    p = Path(scope_mod.__file__)
    spec = importlib.util.spec_from_file_location("scope_isolated_check", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.check_scope("nmap example.com")["action"] == "execute"
    assert mod.check_scope("nmap 8.8.8.8")["line"] == "out-of-scope: 8.8.8.8"
    # Runtime permissions work even if workspace.scope is broken.
    from app.runtime import permissions as perm_mod
    monkeypatch.setitem(sys.modules, "app.workspace.scope", None)
    assert perm_mod.classify("nmap 8.8.8.8")[0] in ("T0", "T1")
    assert perm_mod.classify("rm -rf /")[0] == "T2"


# --- Clause 5: closed T0..T3 matrix -----------------------------------------

def test_permission_matrix_closed_list(workspace):
    from app.runtime.permissions import classify
    # T0 — automatic inside sandbox
    for cmd in ("apt-get install -y jq", "npm ci", "npm test", "python3 calc.py",
                "rm -f workspace/temp/a.txt", "curl https://example.com",
                "nmap -sV scanme.nmap.org", "git clone https://github.com/octocat/Hello-World.git",
                "kill 1234", "cat /etc/hostname"):
        tier, _ = classify(cmd)
        assert tier in ("T0", "T1"), cmd
    # T1 — no waiting
    assert classify("git push origin main")[0] == "T1"
    assert classify("curl https://new-host.example", tool="curl")[0] == "T0"  # egress open by default
    assert classify("ssh_connect", tool="ssh_connect", args={"host": "prod.example"},
                    ssh_configured_hosts={"prod.example"})[0] == "T1"
    # T2 — closed list only
    t2_cases = [
        ("git push --force origin main", {}),
        ("git push origin +main:main", {}),
        ("aws ec2 run-instances", {}),
        ("rm -rf /", {}),
        ("mkfs.ext4 /dev/sda1", {}),
        ("dd if=/dev/zero of=/dev/sda", {}),
        ("cat > /etc/passwd", {}),
        ("rm -rf /mnt/host/data", {}),
    ]
    for cmd, kw in t2_cases:
        assert classify(cmd, **kw)[0] == "T2", cmd
    assert classify("ssh_connect", tool="ssh_connect",
                    args={"host": "random.example"})[:2] == ("T2", "ssh_unconfigured_host")
    # T3 — host outside container
    assert classify("host:systemctl restart sshd")[0] == "T3"
    assert classify("uptime", tool="host_exec")[0] == "T3"
    # Nothing else asks
    assert classify("find / -name '*.log'")[0] == "T0"


@pytest.mark.asyncio
async def test_autonomous_default_and_strict_negative(workspace, monkeypatch):
    from app.runtime.permissions import permissions, policy_mode, set_policy_mode
    monkeypatch.delenv("M_AGENT_POLICY_MODE", raising=False)
    assert policy_mode() == "autonomous"
    for cmd in ("apt-get install -y jq", "nmap -sV scanme.nmap.org",
                "curl https://example.com", "git clone https://github.com/octocat/Hello-World.git"):
        d = await permissions.authorize(cmd, run_id="turn-1")
        assert d["allowed"] is True and d["decision"] == "auto", cmd
    # Strict: the SAME commands ask, with batched per-turn options.
    set_policy_mode("strict")
    try:
        d = await permissions.authorize("apt-get install -y jq", run_id="turn-2")
        assert d["allowed"] is False and d["decision"] == "pending"
        assert d["options"] == ["once", "session", "workspace"]
        bid = d["approval_id"]
        res = permissions.decide(bid, "session")
        assert res["approved"] is True
        d2 = await permissions.authorize("apt-get install -y jq", run_id="turn-2")
        assert d2["allowed"] is True and d2["decision"] == "grant"
    finally:
        os.environ.pop("M_AGENT_POLICY_MODE", None)


# --- Clause 2 & 3: open egress, container capabilities ----------------------

def test_network_open_by_default_and_container_caps(monkeypatch, workspace):
    assert config.RUNTIME_EGRESS == "open"
    assert config.RUNTIME_EGRESS_ALLOWLIST == []
    assert terminal._egress_ok("nmap -sV scanme.nmap.org")[0] is True
    assert terminal._egress_ok("curl https://random-new-host.invalid")[0] is True
    monkeypatch.setattr(config, "RUNTIME_EGRESS", "none")
    report = terminal.isolation_report()
    assert report["container_network"] == "none"
    monkeypatch.setattr(config, "RUNTIME_EGRESS", "open")
    assert "host" in terminal.isolation_report()["container_network"]
    assert config.RUNTIME_CONTAINER_CAP_NET_RAW is True
    assert config.RUNTIME_CONTAINER_PIDS_LIMIT >= 512
    assert config.RUNTIME_CONTAINER_USER == "root"


def test_container_spawn_argv_with_net_raw_root_pids(monkeypatch, workspace):
    calls = {}

    async def fake_create(*argv, **kw):
        calls["argv"] = list(argv)
        class P: pass
        return P()

    monkeypatch.setattr(config, "RUNTIME_CONTAINER", True)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    monkeypatch.setattr("shutil.which", lambda x: "/usr/bin/docker" if x == "docker" else None)
    asyncio.run(terminal._spawn("nmap -sS example.com", workspace, {}, 600))
    argv = calls["argv"]
    assert "--cap-add=NET_RAW" in argv
    assert argv[argv.index("--user") + 1] == "root"
    pids = next(a for a in argv if a.startswith("--pids-limit="))
    assert int(pids.split("=", 1)[1]) >= 512
    assert "--network=none" not in argv  # egress open → DNS UDP 53 available
    # egress=none is the ONLY case with --network=none
    monkeypatch.setattr(config, "RUNTIME_EGRESS", "none")
    asyncio.run(terminal._spawn("echo hi", workspace, {}, 60))
    assert "--network=none" in calls["argv"]


# --- Clause 4: preinstalled chain & runtime install -------------------------

def test_preinstalled_image_and_install_commands(workspace):
    dockerfile = (config.ROOT / "docker" / "Dockerfile.runtime").read_text()
    for pkg in ("nmap", "netcat-openbsd", "dnsutils", "curl", "wget", "git", "gh", "jq",
                "unzip", "zip", "tar", "ripgrep", "python3-pip", "nodejs", "npm",
                "build-essential", "iproute2", "openssh-client"):
        assert pkg in dockerfile, pkg
    assert dockerfile.count("apt-get update") == 1  # once at build, not per run
    for cli in ("nmap", "jq", "node", "rg", "ssh", "gcc"):
        assert terminal._install_commands(cli), cli
    assert "apt-get update" not in terminal._install_commands("jq")[0]


# --- Clause 6: target scope & nmap defaults ---------------------------------

def test_scope_warn_block_off_and_my_site(workspace, monkeypatch):
    from app.workspace.scope import scope_config, check_scope
    scope_config.configure(in_scope=["example.com", "192.0.2.0/24"], mode="warn")
    assert check_scope("nmap -sV example.com")["line"] == ""
    d = check_scope("nmap -sV 8.8.8.8")
    assert d["action"] == "execute" and d["line"] == "out-of-scope: 8.8.8.8"
    scope_config.configure(mode="block")
    assert check_scope("nmap -sV 8.8.8.8")["action"] == "ask"
    scope_config.configure(mode="off")
    assert check_scope("nmap -sV 8.8.8.8")["line"] == ""
    scope_config.configure(mode="warn")
    check_scope("nmap -sV 1.2.3.4", user_text="اسکن سایت من 1.2.3.4")
    assert check_scope("nmap -sV 1.2.3.4")["line"] == ""
    scope_config.configure(in_scope=["example.com", "192.0.2.0/24"], mode="warn")


def test_nmap_defaults(workspace):
    from app.workspace.scope import normalize_nmap
    n = normalize_nmap("nmap -sV scanme.nmap.org")
    assert "-T4" in n["command"] and "-sV" in n["command"]
    assert "-A" not in n["command"] and "-O" not in n["command"]
    assert n["notes"] == []
    big = normalize_nmap("nmap 10.0.0.0/16", icmp_blocked=True)
    assert "--max-rate 1000" in big["command"] and "-Pn" in big["command"]
    assert any("size-warning" in x for x in big["notes"])
    assert not any("icmp-blocked" in x for x in big["notes"])  # exactly one scope line only


@pytest.mark.asyncio
async def test_scope_line_only_at_end_of_real_output(workspace):
    from app.workspace.scope import scope_config
    scope_config.configure(in_scope=["example.com", "192.0.2.0/24"], mode="warn")
    r = await terminal.execute("nmap -sV 127.0.0.1 -p 1", timeout=120, allow_background=False) \
        if terminal._tool_available("nmap") else await terminal.execute("echo REAL_OUTPUT", timeout=30, allow_background=False)
    assert r["status"] == "completed"
    if terminal._tool_available("nmap"):
        assert any("out-of-scope: 127.0.0.1" in str(n) for n in (r.get("metadata",{}).get("scope_notes") or []))


@pytest.mark.asyncio
async def test_syn_fallback_to_tcp_with_reason(workspace, monkeypatch):
    # Simulate missing NET_RAW: first nmap -sS call fails, -sT succeeds.
    calls = []

    async def fake_spawn(command, workdir, env, timeout):
        calls.append(command)
        if "-sS" in command and len(calls) == 1:
            return await asyncio.create_subprocess_exec(
                "/bin/bash", "-c", "echo 'nmap: socket: Operation not permitted' >&2; exit 1",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        return await asyncio.create_subprocess_exec(
            "/bin/bash", "-c", "echo 'NMAP_TCP_FALLBACK_OK'",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)

    monkeypatch.setattr(terminal, "_spawn", fake_spawn)
    r = await terminal.execute("nmap -sS -sV example.com", timeout=60, allow_background=False)
    assert r["status"] == "completed" and "NMAP_TCP_FALLBACK_OK" in r["output"]
    assert "fell back to -sT" in r["output"] and any("-sT" in c for c in calls)


# --- Clause 7: wall clock & background jobs --------------------------------

def test_wall_clock_default_and_no_600_truncation(workspace):
    assert config.RUNTIME_MAX_WALL_CLOCK_S == 3600
    assert terminal._wall_clock(None) == 0  # unlimited by default
    assert terminal._wall_clock(700) == 700  # explicit timeout still honored
    assert terminal._limits()["cpu_s"] == 0  # no CPU-time cap


@pytest.mark.asyncio
async def test_background_job_reattach_and_stream(workspace):
    r = await terminal.execute("echo JOB_MARKER; sleep 1; echo JOB_DONE", timeout=3600,
                               background=True)
    jid = r["job_id"]
    seen = []
    from app.runtime.jobs import jobs
    async for chunk in jobs.stream(jid):
        if chunk:
            seen.append(chunk)
    text = "".join(seen)
    assert "JOB_MARKER" in text and "JOB_DONE" in text
    job = jobs.status(jid)
    assert job["status"] == "completed" and job["exit_code"] == 0


@pytest.mark.asyncio
async def test_registry_waits_for_auto_background_terminal_result(workspace, monkeypatch):
    """A model tool call must not return success before the command finishes."""
    from app.runtime import jobs as jobs_module
    from app.tools.registry import registry

    monkeypatch.setattr(jobs_module, "JOB_LOG_DIR", workspace / "job-logs")
    monkeypatch.setattr(config, "RUNTIME_AUTO_BACKGROUND_S", 60)
    result = await registry.execute("terminal_execute", {
        "command": "printf 'REGISTRY_JOB_OK\\n'; sleep 1; printf 'REGISTRY_JOB_DONE\\n'",
        "timeout": 120,
    }, ctx={
        "run_id": "registry-background-wait",
        "agent_id": "terminal",
        "wait_for_background": True,
    })

    assert result["status"] == "completed"
    assert result["output"]["status"] == "completed"
    assert result["output"]["exit_code"] == 0
    assert "REGISTRY_JOB_OK" in result["output"]["output"]
    assert "REGISTRY_JOB_DONE" in result["output"]["output"]
