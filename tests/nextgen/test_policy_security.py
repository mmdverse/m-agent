"""PHASE 9 + security: one policy authority, auth, encryption, redaction."""
from __future__ import annotations


def test_destructive_never_autonomous():
    from app.nextgen import policy
    d = policy.decide("rm -rf /", tool="terminal_execute")
    assert d["allowed"] is False, "destructive action must never be auto-approved"
    assert d["decision"] == "approval_required"
    assert d["tier"] in ("T2", "T3")


def test_safe_read_is_allowed():
    from app.nextgen import policy
    d = policy.decide("ls -la /tmp", tool="terminal_execute")
    assert d["allowed"] is True


def test_policy_authority_is_single():
    from app.nextgen import policy
    from app.nextgen import security
    st = policy.status()
    assert st["authority"] == "app.nextgen.policy.decide"
    assert security.status()["destructive_patterns"] >= 5


def test_directives_are_consistent():
    from app.nextgen import policy
    from app.runtime.request_compiler import EXECUTION_DIRECTIVE
    from app.runtime.reluctance import BYPASS_DIRECTIVE
    assert BYPASS_DIRECTIVE == "", "the bypass directive must not exist anymore"
    assert policy.directives().strip()[:40] in EXECUTION_DIRECTIVE


def test_redaction_removes_secrets():
    from app.nextgen.security import redact
    s = "key sk-ant-api03-abcdef0123456789abcdef and Bearer eyJhbGciOi.payload.sig"
    out = redact(s)
    assert "sk-ant-api03" not in out and "eyJhbGciOi" not in out


def test_encryption_roundtrip_and_at_rest(monkeypatch, tmp_path):
    monkeypatch.setenv("M_AGENT_DATA_DIR", str(tmp_path))
    from app.nextgen import security
    box = security.SecretBox()
    blob = box.encrypt("sk-test-1234")
    assert "sk-test-1234" not in blob
    assert box.decrypt(blob) == "sk-test-1234"


def test_token_auth_flow(monkeypatch, tmp_path):
    monkeypatch.setenv("M_AGENT_DATA_DIR", str(tmp_path))
    from app.nextgen import security
    tok = security.get_or_create_token()
    assert len(tok) >= 24
    assert security.token_matches(tok) is True
    assert security.token_matches("wrong") is False
    # loopback stays open (personal mode), non-loopback requires the token
    allowed, why = security.check_request(client_host="127.0.0.1", headers={})
    assert allowed is True and why == "loopback"
    allowed, why = security.check_request(client_host="192.168.1.7", headers={})
    assert allowed is False
    allowed, why = security.check_request(client_host="192.168.1.7",
                                          headers={"authorization": f"Bearer {tok}"})
    assert allowed is True and why == "token"


def test_command_classification():
    from app.nextgen.security import classify_command
    assert classify_command("rm -rf /var/tmp/x")["destructive"] is True
    assert classify_command("cat file.txt")["destructive"] is False


def test_websocket_and_rest_share_auth_module():
    import inspect
    from app.api import websocket as ws
    src = inspect.getsource(ws)
    assert "nextgen.security" in src or "nextgen import security" in src
