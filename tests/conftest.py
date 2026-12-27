"""Shared test fixtures: isolated DB/workspace and real local OpenAI-compatible mock provider."""
from __future__ import annotations
import os, sys, threading, time, tempfile
from pathlib import Path
import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="magent-pytest-"))
os.environ["M_AGENT_DATA_DIR"] = str(_TEST_ROOT / "data")
os.environ["M_AGENT_WORKSPACE_DIR"] = str(_TEST_ROOT / "workspace")
os.environ["M_AGENT_SKILLS_DIR"] = str(_TEST_ROOT / "skills")
# Security/redaction tests explicitly exercise hardened mode; personal mode is product default.
os.environ["M_AGENT_PERSONAL_MODE"] = "false"
sys.path.insert(0, str(ROOT / "backend"))

from tests.mock_provider import mock_app, MOCK_KEY


@pytest.fixture(scope="session")
def mock_provider():
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    cfg = uvicorn.Config(mock_app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    th.start()
    for _ in range(60):
        if server.started:
            break
        time.sleep(0.05)
    yield {"url": f"http://127.0.0.1:{port}/v1", "key": MOCK_KEY, "port": port}
    server.should_exit = True
    th.join(timeout=3)


@pytest.fixture(scope="session")
def client(mock_provider):
    from fastapi.testclient import TestClient
    from app.api.app import app
    with TestClient(app) as c:
        yield c

os.environ["M_AGENT_POLICY_ENABLED"] = "false"  # isolation tests drive core directly
