"""Regression tests for the 2026-12-29 audit findings on redaction.

Root bug: `json.loads(redact(json.dumps(payload)))` redacted a *serialised* document,
so a secret match could eat a JSON escape and destroy the document. Every user-visible
symptom ("Task failed: Extra data: line 1 column 231") traced back to this one line.
"""
from __future__ import annotations

import json

import pytest

from app.core.redaction import redacted_event_data, redacted_json, redacted_payload
from app.nextgen import security

# The exact payload that killed the turn in the expansion e2e (a03/a12): a tool output
# that is itself JSON and that already contains a redacted secret.
CORRUPTING = {
    "execution_id": "bb4b56e774db4bf4",
    "duration_ms": 2.2,
    "error": "",
    "output": ('{"safe": false, "sensitive_files": [".env"], "potential_secrets": '
               '[{"file": ".env", "line": 1, "match": "API_SECRET=***REDACTED***"}], '
               '"root": "projects/acceptance-git"}'),
    "command": "",
    "metadata": {},
}


def test_structural_redaction_keeps_the_document_valid_and_intact():
    parsed = json.loads(redacted_json(CORRUPTING))
    assert parsed["output"] == CORRUPTING["output"]
    assert parsed["execution_id"] == CORRUPTING["execution_id"]


def test_text_mode_redaction_no_longer_eats_json_escapes():
    raw = json.dumps(CORRUPTING, ensure_ascii=False)
    # this is the retired code path; it must at least stay parseable now
    again = json.loads(security.redact(raw))
    assert again["output"] == CORRUPTING["output"]


def test_redaction_still_hides_real_secrets_at_every_depth():
    payload = {
        "command": "export GITHUB_TOKEN=ghp_" + "a" * 24,
        "nested": {"list": [{"api_key": "sk-" + "b" * 24}]},
        "ghp": "ghp_" + "c" * 24,
    }
    out = redacted_json(payload)
    assert "ghp_ccc" not in out and "sk-bbb" not in out
    body = json.loads(out)  # still valid JSON
    assert "REDACTED" in body["ghp"]


def test_event_data_is_always_a_dict_and_never_raw_on_failure():
    class Weird:
        def __str__(self):
            return "weird-object"
    assert redacted_event_data(None) == {}
    # non-serialisable values are stringified, never leaked as raw objects
    assert isinstance(redacted_payload({"w": Weird()}), dict)


def test_personal_mode_redacts_caller_credentials(monkeypatch):
    """PERSONAL_MODE (the default in a real install) used to skip scrubbing entirely."""
    from app.core.credentials import credentials
    from app.core import config
    monkeypatch.setattr(config, "PERSONAL_MODE", True, raising=False)

    secret = "Hunter2SuperSecret"
    credentials.extract(f"IP: 1.2.3.4 Username: root Password: {secret} Port: 22",
                        run_id="run-redaction-test", conversation_id="conv-redaction-test")
    try:
        assert secret not in credentials.redact(f"log line {secret} end")
        # and the secret survives exactly once inside a redacted event payload
        data = redacted_event_data({"output": f"login with {secret}"})
        assert secret not in json.dumps(data)
    finally:
        credentials.purge(run_id="run-redaction-test")
    # after purge the value is no longer remembered
    assert secret in credentials.redact(f"log line {secret} end")


def test_tool_output_written_to_db_is_valid_json():
    """`ToolExecution.output` is consumed as JSON by the API/UI; keep it parseable."""
    from app.core.redaction import redacted_json as rj
    out = rj({"status": "completed", "output": CORRUPTING["output"]})
    assert json.loads(out)["output"] == CORRUPTING["output"]


@pytest.mark.parametrize("bad", [
    {"a": b"bytes-value"},
    {"a": {1, 2, 3}},
    {"a": object()},
])
def test_unserialisable_payload_never_raises(bad):
    assert isinstance(redacted_payload(bad), dict)
