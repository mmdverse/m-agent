"""Clause 8 practical acceptance — real commands, no mocks, no confirmations."""
from __future__ import annotations

import asyncio
import os
import shutil
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.acceptance

from app.core import config
from app.terminal.executor import terminal
from app.workspace.scope import scope_config
from app.runtime.permissions import permissions, set_policy_mode


@pytest.fixture(autouse=True)
def clean_policies(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "WORKSPACE_DIR", tmp_path)
    monkeypatch.setattr(scope_config, "in_scope", ["example.com", "192.0.2.0/24"])
    monkeypatch.setattr(scope_config, "mode", "warn")
    os.environ["M_AGENT_POLICY_MODE"] = "autonomous"
    yield
    os.environ.pop("M_AGENT_POLICY_MODE", None)


@pytest.mark.asyncio
async def test_accept_nmap_sv_scanme_and_scope_lines():
    # Default autonomous mode, no prior host registration, no question.
    r = await terminal.execute("nmap -sV scanme.nmap.org", timeout=600, allow_background=False)
    assert r["status"] == "completed" and r["exit_code"] == 0
    assert "Nmap" in r["output"] and "scanme.nmap.org" in r["output"]
    assert any("out-of-scope: scanme.nmap.org" in str(n) for n in (r.get("metadata",{}).get("scope_notes") or []))
    assert len(r.get("metadata",{}).get("scope_notes") or []) == 1 and "out-of-scope:" not in r["output"]  # UI metadata, never model text
    # In-scope target → no extra line at all.
    ok = await terminal.execute("nmap -sV example.com -p 80", timeout=300, allow_background=False)
    assert ok["status"] == "completed" and "out-of-scope" not in ok["output"] and not (ok.get("metadata",{}).get("scope_notes") or [])


@pytest.mark.asyncio
async def test_accept_package_install_without_confirmation():
    r = await terminal.execute("apt-get install -y jq", timeout=600, allow_background=False)
    assert r["status"] != "approval_required"
    assert r["exit_code"] is not None
    # Real missing CLI install (T0, no question) — rootless apt-get download + dpkg -x on Debian.
    if shutil.which("rg") is None and not terminal._tool_available("rg"):
        inst = await terminal.ensure_command("rg")
        assert inst["installed"] is True, inst
        v = await terminal.execute("rg --version", timeout=60, allow_background=False)
        assert v["exit_code"] == 0 and "ripgrep" in v["output"]


@pytest.mark.asyncio
async def test_accept_git_clone_npm_ci_npm_test():
    r = await terminal.execute("git clone --depth 1 https://github.com/octocat/Hello-World.git repo",
                               timeout=600, allow_background=False)
    assert r["exit_code"] == 0 and (config.WORKSPACE_DIR / "repo" / "README").is_file()
    pkg = '{"name":"uer-acceptance","version":"1.0.0","private":true,"scripts":{"test":"node test.js"}}'
    lock = '{"name":"uer-acceptance","version":"1.0.0","lockfileVersion":3,"requires":true,"packages":{"":{"name":"uer-acceptance","version":"1.0.0"}}}'
    (config.WORKSPACE_DIR / "repo" / "package.json").write_text(pkg)
    (config.WORKSPACE_DIR / "repo" / "package-lock.json").write_text(lock)
    (config.WORKSPACE_DIR / "repo" / "test.js").write_text(
        "const assert=require('assert'); assert.strictEqual(6*7,42); console.log('ACCEPT_NPM_TEST_OK');\n")
    res = await terminal.execute("cd repo && npm ci && npm test", timeout=600, allow_background=False)
    assert res["status"] == "completed" and res["exit_code"] == 0
    assert "ACCEPT_NPM_TEST_OK" in res["output"]


@pytest.mark.asyncio
async def test_accept_curl_without_prior_host_registration():
    r = await terminal.execute("curl -fsS https://example.com", timeout=120, allow_background=False)
    assert r["status"] == "completed" and r["exit_code"] == 0
    assert "Example Domain" in r["output"]
    assert "out-of-scope" not in r["output"] and not (r.get("metadata",{}).get("scope_notes") or [])


@pytest.mark.asyncio
async def test_accept_scope_warn_block_off_and_strict_negative():
    # warn: executes + exactly one trailing line
    scope_config.configure(in_scope=["example.com"], mode="warn")
    r = await terminal.execute("nmap 8.8.8.8 -p 1 -Pn --max-retries 0", timeout=120, allow_background=False)
    assert r["status"] == "completed" and any("out-of-scope: 8.8.8.8" in str(n) for n in (r.get("metadata",{}).get("scope_notes") or []))
    # block: stops and asks (only here)
    scope_config.configure(in_scope=["example.com"], mode="block")
    b = await terminal.execute("nmap 8.8.8.8 -p 1 -Pn --max-retries 0", timeout=120, allow_background=False)
    assert b["status"] == "approval_required" and b["approval"]["rule"] == "scope_block"
    # off: no check
    scope_config.configure(mode="off")
    o = await terminal.execute("nmap 8.8.8.8 -p 1 -Pn --max-retries 0", timeout=120, allow_background=False)
    assert o["status"] == "completed" and "out-of-scope" not in o["output"] and not (o.get("metadata",{}).get("scope_notes") or [])
    # strict negative: the SAME commands must ask for confirmation
    set_policy_mode("strict")
    try:
        s = await terminal.execute("curl -fsS https://example.com", timeout=60, allow_background=False)
        assert s["status"] == "approval_required" and s["approval"]["decision"] == "pending"
    finally:
        set_policy_mode("autonomous")
        scope_config.configure(in_scope=["example.com", "192.0.2.0/24"], mode="warn")


@pytest.mark.asyncio
async def test_accept_long_scan_background_reattach_over_600s():
    assert config.RUNTIME_MAX_WALL_CLOCK_S >= 3600
    assert terminal._wall_clock(700) >= 700  # never clamped to 600
    # Real long scan as background job; UI disconnect does not kill it.
    j = await terminal.execute(
        "nmap -sV --max-rate 1 -Pn -p 1-1000 192.0.2.0/30",
        timeout=3600, background=True,
    )
    jid = j["job_id"]
    from app.runtime.jobs import jobs
    s1 = jobs.status(jid)
    assert s1 and s1["timeout"] > 600
    assert s1["status"] in ("running", "completed")
    # Optional real >600s soak (enabled with M_AGENT_SOAK_610=1)
    if os.getenv("M_AGENT_SOAK_610") == "1":
        deadline = time.time() + 615
        while time.time() < deadline:
            st = jobs.status(jid)
            assert st["status"] == "running", st
            assert "Nmap" in st["output"]
            await asyncio.sleep(20)
        assert jobs.status(jid)["status"] == "running"
    jobs.stop(jid)
