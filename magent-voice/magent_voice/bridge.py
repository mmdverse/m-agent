"""Bridge from magent-voice to m-agent Conversation / Memory / autonomous brain.

Local-only, two modes:
1. Loopback HTTP (default) to m-agent's real `/api/conversations/chat` endpoint
   on 127.0.0.1:8765, then reads the assistant Message from that Conversation
   so Conversation and Memory are updated by m-agent itself.
2. Direct in-process import of `backend.app.agent.orchestrator` when the backend
   source is available (no network socket at all).

No cloud/external host is ever contacted.
"""
from __future__ import annotations
import asyncio, json, os, sys, time, urllib.request
from pathlib import Path
from typing import Any

LOOPBACK = ("http://127.0.0.1", "http://localhost", "http://[::1]")


def _check_local(url: str) -> None:
    if not url.startswith(LOOPBACK):
        raise ValueError("Voice bridge must stay on loopback (100% local)")


def _get_json(url: str, timeout: float = 10.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf8"))


def _post_json(url: str, payload: dict, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf8"))


def _load_persona(backend_dir: Path) -> str:
    for rel in ("data/persona.json", "config/persona.json", "data/user_profile.json"):
        p = backend_dir / rel
        if p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf8"))
                for k in ("persona", "voice_persona", "tone", "name"):
                    if isinstance(d.get(k), str) and d[k]:
                        return d[k]
            except (OSError, ValueError):
                pass
    return ""


def _direct_reply(text: str, backend_dir: Path, conversation_id: str | None = None) -> tuple[str | None, str | None]:
    """Run m-agent's orchestrator in-process; returns (reply, conversation_id)."""
    root = backend_dir.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from backend.app.schemas import ChatRequest
        from backend.app.agent.orchestrator import orchestrator
        req = ChatRequest(message=text, conversation_id=conversation_id, auto_model=True)
        res = asyncio.run(orchestrator.start(req))
        cid = res.get("conversation_id")
        return _wait_assistant_direct(cid), cid
    except Exception:  # noqa: BLE001
        return None, None


def _wait_assistant_direct(conv_id: str | None, timeout: float = 60.0) -> str | None:
    """Wait for the assistant Message row written by the autonomous brain."""
    if not conv_id:
        return None
    try:
        from backend.app.database.models import Message, SessionLocal
        from app.database.models import utcnow  # type: ignore
    except Exception:  # noqa: BLE001
        try:
            from backend.app.database.models import Message, SessionLocal, utcnow
        except Exception:  # noqa: BLE001
            return None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with SessionLocal() as db:
                m = (db.query(Message)
                     .filter_by(conversation_id=conv_id, role="assistant")
                     .order_by(Message.created_at.desc()).first())
                if m and m.content:
                    return m.content
        except Exception:  # noqa: BLE001
            return None
        time.sleep(0.4)
    return None


class MagentBridge:
    """Callable voice bridge with persistent conversation_id (Memory continuity)."""

    def __init__(self, backend_url: str | None = None, backend_dir: Path | None = None,
                 use_direct_import: bool = False, timeout: float = 60.0):
        self.backend_url = (backend_url or os.environ.get("M_AGENT_URL") or
                            "http://127.0.0.1:8765").rstrip("/")
        _check_local(self.backend_url)
        self.backend_dir = backend_dir or Path(os.environ.get("MAGENT_BACKEND_DIR") or
                                               Path.home() / "m-agent" / "backend")
        self.use_direct_import = use_direct_import
        self.timeout = timeout
        self.conversation_id: str | None = None
        self.history: list[dict[str, Any]] = []

    def persona_hint(self) -> str:
        return _load_persona(self.backend_dir)

    def _via_http(self, text: str) -> tuple[str | None, str | None]:
        started = _post_json(self.backend_url + "/api/conversations/chat",
                             {"message": text, "conversation_id": self.conversation_id,
                              "auto_model": True, "stream": True})
        cid = started.get("conversation_id") or self.conversation_id
        if not cid:
            return None, None
        deadline = time.monotonic() + self.timeout
        seen = 0
        while time.monotonic() < deadline:
            try:
                conv = _get_json(f"{self.backend_url}/api/conversations/{cid}")
                msgs = conv.get("messages", [])
                if len(msgs) > seen:
                    seen = len(msgs)
                    for m in reversed(msgs):
                        if m.get("role") == "assistant" and m.get("content"):
                            return m["content"], cid
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)
        return None, cid

    def __call__(self, text: str, lang: str = "fa", tone: str = "neutral") -> str | None:
        self.history.append({"role": "user", "text": text, "lang": lang, "tone": tone})
        reply, cid = (None, None)
        if self.use_direct_import:
            reply, cid = _direct_reply(text, self.backend_dir, self.conversation_id)
        if reply is None:
            try:
                reply, cid = self._via_http(text)
            except Exception:  # noqa: BLE001
                reply = None
        if cid:
            self.conversation_id = cid
        if reply:
            self.history.append({"role": "assistant", "text": reply})
        return reply


def build_bridge(config: dict) -> MagentBridge | None:
    b = config.get("bridge", {})
    return MagentBridge(backend_url=b.get("backend_url"),
                        use_direct_import=bool(b.get("use_direct_import", False)))
