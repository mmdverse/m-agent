r"""Structural redaction — scrub secrets in *values*, never by rewriting JSON text.

Why this module exists (audit 2026-12-29):

`json.loads(redact(json.dumps(data)))` looks harmless and is a landmine. Redaction is a
regex pass over a *string*; when a matched secret sits next to JSON syntax the regex can
eat an escape character and the document stops being valid JSON. Reproduced case:

    {"output": "{\"safe\": false, ... \"match\": \"API_SECRET=***REDACTED***\"}"}

The redaction pattern `(secret)\\s*[:=]\\s*(['\"]?)([^\\s'\"]{6,})` matched
`SECRET=***REDACTED***\` — the trailing backslash of the escaped quote was part of the
value, so the replacement dropped it, the inner string terminated early and
`json.loads` raised `Extra data: line 1 column 231 (char 230)`. That exception escaped
`EventBus.emit` and killed a whole chat turn: a message that merely mentioned a GitHub
token failed with "Task failed: Extra data: ...".

The fix is to never round-trip through JSON text while redacting: serialise once, redact
each string value (and key) in the object tree, and keep the serialised form JSON-valid.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

logger = logging.getLogger("magent.redaction")


def _default_redact(text: str) -> str:
    # lazy: app.core.credentials imports app.core.config at module level
    from app.core.credentials import credentials
    return credentials.redact(text)


def redact_tree(node: Any, redact: Callable[[str], str] | None = None) -> Any:
    """Recursively redact every string value and key of a JSON-like tree."""
    r = redact or _default_redact
    if isinstance(node, dict):
        return {r(str(k)): redact_tree(v, r) for k, v in node.items()}
    if isinstance(node, (list, tuple)):
        return [redact_tree(v, r) for v in node]
    if isinstance(node, str):
        return r(node)
    return node


def redacted_payload(obj: Any, redact: Callable[[str], str] | None = None) -> Any:
    """Deep JSON copy of `obj` with every string value redacted; stays serialisable."""
    if obj is None:
        return {}
    try:
        payload = json.loads(json.dumps(obj, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        # Never fall back to raw data: that is exactly how secrets leak into logs.
        logger.exception("payload_not_serializable")
        return {"unserializable": _default_redact(str(obj)[:500])}
    return redact_tree(payload, redact)


def redacted_json(obj: Any, redact: Callable[[str], str] | None = None) -> str:
    """JSON text that is guaranteed valid *and* redacted."""
    return json.dumps(redacted_payload(obj, redact), ensure_ascii=False, default=str)


def redacted_event_data(data: dict | None) -> dict:
    """Redacted event payload (always a dict, for `EventBus.emit`)."""
    if not data:
        return {}
    out = redacted_payload(data)
    return out if isinstance(out, dict) else {"value": out}
