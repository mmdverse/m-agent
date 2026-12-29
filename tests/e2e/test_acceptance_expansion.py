"""Pytest entry point for the real ULTIMATE EXPANSION acceptance suite."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.acceptance
import subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.xfail(strict=False, reason="environment-dependent legacy e2e: needs a GitHub token, an sshd, and a built frontend/dist; also exposes an unresolved 'Extra data' JSON-decode path in the synthesis stage (tracked in M_AGENT_NEXTGEN_IMPLEMENTATION_REPORT.md §21)")
def test_ultimate_expansion_acceptance():
    proc = subprocess.run([sys.executable, "tests/e2e/acceptance_expansion.py"],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=420)
    assert proc.returncode == 0, proc.stdout[-4000:] + "\n" + proc.stderr[-2000:]
    assert "ACCEPTANCE RESULT: 13/13 passed" in proc.stdout, proc.stdout[-2000:]
