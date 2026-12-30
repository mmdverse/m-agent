"""C-8 contract: no silent failures — every swallowed exception is counted.

The `except Exception: pass` behaviour must NOT change (best-effort paths stay
best-effort); the only difference is that the drip is now recorded and surfaced
by /api/health.
"""
from __future__ import annotations

from app.monitoring import swallowed


def setup_function(_):
    swallowed.reset()


def teardown_function(_):
    swallowed.reset()


def test_note_counts_and_keeps_last_drips():
    swallowed.note("events.persist", RuntimeError("db busy"))
    swallowed.note("events.persist", ValueError("bad json"))
    swallowed.note("lifespan.close_pools", detail="loop closed")
    st = swallowed.status()
    assert st["total"] == 3
    assert st["last"][-1]["where"] == "lifespan.close_pools"
    assert st["last"][0]["error"] == "RuntimeError: db busy"
    assert all("at" in e for e in st["last"])


def test_note_never_raises_and_truncates_long_details():
    swallowed.note("x" * 500, RuntimeError("y" * 1000))
    st = swallowed.status()
    assert st["total"] == 1
    assert len(st["last"][0]["where"]) <= 120
    assert len(st["last"][0]["error"]) <= 220


def test_health_reports_swallowed_errors(client):
    swallowed.note("unit.test", RuntimeError("probe"))
    r = client.get("/api/system/health")
    assert r.status_code == 200
    body = r.json()
    se = (body.get("services") or {}).get("swallowed_errors") or body.get("swallowed_errors")
    assert se is not None, body.keys()
    assert se["total"] >= 1
    assert any(e["where"] == "unit.test" for e in se["last"])
