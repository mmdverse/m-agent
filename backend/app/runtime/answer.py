"""Human-grounded answer rendering: never dump raw tool JSON or step logs to the user.

This module is the single guard between verified tool results and the assistant
message stored in the DB/UI. A real tool result is data, not an answer; the
answer must be natural language (or a concise structured human value) grounded
in the real tool output.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

_DICT_REPR_RE = re.compile(r"\{[\sa-zA-Z0-9_.\-]*'[^']+'\s*:")
_JSON_OBJECT_RE = re.compile(r"^\s*[\{\[]")
_PY_DICT_KEY_RE = re.compile(r"'[A-Za-z_][A-Za-z0-9_]*'\s*:\s*")
_JSON_KEY_RE = re.compile(r'"[A-Za-z_][A-Za-z0-9_]*"\s*:\s*')
_ENVELOPE_RE = re.compile(r"(?i)\b(execution_id|tool_calls|backends_used|finish_reason|"
                          r"Verified prior step evidence|Canonical tool results|### )")
_RAW_URL_RE = re.compile(r"(?i)^\s*(?:https?://\S+|api\.\w+\.com/\S+)\s*$")


def looks_like_raw_output(text: Any) -> bool:
    """True when text is a raw tool/JSON/dict dump, never a user-facing answer."""
    t = str(text or "").strip()
    if not t:
        return True
    compact = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I).strip()
    if _JSON_OBJECT_RE.search(compact):
        # Canonical {"answer": ...} or a tiny structured answer like {"status":"ready"}
        # is legitimate model output, not a raw tool/result dump.
        try:
            obj = json.loads(compact)
        except (ValueError, TypeError):
            return True
        if isinstance(obj, dict):
            has_answer = any(k in obj for k in ("answer", "final_answer", "text", "content"))
            has_tool = any(k in obj for k in ("tool", "tool_name", "name", "args", "arguments", "tool_calls"))
            has_envelope = any(k in obj for k in ("execution_id", "output", "results", "backends_used"))
            if has_answer and not has_tool:
                return False
            if len(obj) <= 2 and not has_tool and not has_envelope:
                return False
        return True
    if _DICT_REPR_RE.search(t) or _PY_DICT_KEY_RE.search(t):
        return True
    if _ENVELOPE_RE.search(t):
        return True
    if _RAW_URL_RE.match(t):
        return True
    if re.search(r"(?m)^\s*[^:\n]{2,80}:\s*[\{\[]", t):
        return True
    keys = re.findall(r"(?m)^\s*(?:- )?([a-z][a-z0-9_]{2,24}):\s+\S", t)
    if len(set(keys)) >= 2:
        return True
    if not compact.startswith(("{", "[")) and _JSON_KEY_RE.search(compact) and compact.count('"') >= 4:
        return True
    return False


def _unwrap(output: Any) -> Any:
    if isinstance(output, dict) and "output" in output:
        inner = output["output"]
        if isinstance(inner, (dict, list, str, int, float)) and inner is not None:
            return inner
    return output


def human_fact(key: str, value: Any) -> str:
    k = str(key).strip().replace("_", " ")
    if isinstance(value, float):
        v = f"{value:,.10g}"
    elif isinstance(value, (dict, list)):
        v = json.dumps(value, ensure_ascii=False, default=str)[:160]
    else:
        v = str(value)
    return f"{k}: {v[:200]}"


def describe_payload(tool_name: str, payload: Any, *, max_chars: int = 600) -> str:
    """Turn one verified tool result into readable human text (no braces/dict repr)."""
    p = _unwrap(payload)
    if p is None or p == "":
        return ""
    if isinstance(p, str):
        s = p.strip()
        if looks_like_raw_output(s):
            try:
                p = json.loads(s)
            except (ValueError, TypeError):
                try:
                    p = json.loads(s.replace("'", '"'))
                except (ValueError, TypeError):
                    return ""  # never echo unparseable raw tool/JSON debris
        else:
            return s[:max_chars]
    if isinstance(p, list):
        lines: list[str] = []
        for item in p[:5]:
            if isinstance(item, dict):
                title = item.get("title") or item.get("name") or item.get("url") or ""
                snippet = item.get("snippet") or item.get("content") or item.get("description") or ""
                lines.append(f"- {title}: {str(snippet)[:160]}".strip())
            else:
                lines.append(f"- {str(item)[:160]}")
        return "\n".join(lines)[:max_chars]
    if isinstance(p, dict):
        if tool_name == "market_price" or ("price" in p and "currency" in p and "source" in p):
            asset, price, cur, src = p.get("asset"), p.get("price"), p.get("currency"), p.get("source")
            return f"{asset}: {price} {cur} ({src})"
        if "results" in p and isinstance(p["results"], list):
            head = str(p.get("query") or "").strip()
            lines = ([f"جستجو: {head}"] if head else [])
            for r in p["results"][:5]:
                if isinstance(r, dict):
                    title = r.get("title") or r.get("url") or ""
                    url = r.get("url") or ""
                    lines.append(f"- {title}" + (f" ({url})" if url else ""))
                else:
                    lines.append(f"- {str(r)[:160]}")
            return "\n".join(lines)[:max_chars]
        if "stdout" in p or "output" in p:
            out = p.get("stdout") or p.get("output") or ""
            if isinstance(out, dict):
                return describe_payload(tool_name, out, max_chars=max_chars)
            return str(out)[:max_chars]
        skip = {"execution_id", "status", "error", "metadata", "duration_ms", "url", "as_of"}
        lines = [human_fact(k, v) for k, v in p.items()
                 if k not in skip and isinstance(v, (str, int, float, bool)) and v not in (None, "")]
        return "; ".join(lines)[:max_chars] or ""
    return str(p)[:max_chars]


def _mapping(value: Any) -> dict:
    """Return a mapping or an empty one; malformed payloads are not answers."""
    return dict(value) if isinstance(value, Mapping) else {}


def human_evidence(prior_results: list[dict], *, max_chars: int = 5000) -> str:
    """Compact, human-readable evidence block for synthesis prompts."""
    blocks: list[str] = []
    for r in prior_results or []:
        if not isinstance(r, dict) or r.get("status") != "completed":
            continue
        title = str(r.get("title") or "Step")
        tool_result = _mapping(r.get("tool_result"))
        tool = str(tool_result.get("tool") or r.get("tool_name") or "")
        payload = r.get("output") if r.get("output") is not None else r.get("content")
        text = describe_payload(tool, payload, max_chars=900)
        if not text:
            continue
        blocks.append(f"[{title} | verified result]\n{text}")
    return "\n\n".join(blocks)[:max_chars]


def summarize_results(step_results: list[dict], request: str = "") -> str:
    """Honest deterministic human answer when synthesis did not produce one.

    Uses only real verified tool results. Never prints Python dicts, JSON
    envelopes, execution IDs, or raw step-title prefixes.
    """
    facts: list[str] = []
    for r in step_results or []:
        if not isinstance(r, dict) or r.get("status") != "completed":
            continue
        tool_result = _mapping(r.get("tool_result"))
        tool_name = str(tool_result.get("tool") or r.get("tool_name") or "")
        if not tool_name and r.get("content") and looks_like_raw_output(r.get("content")):
            continue  # a synthesis step echoed raw output; never promote it to an answer
        text = describe_payload(tool_name, r.get("output"), max_chars=400)
        if text and text not in facts:
            facts.append(text)
    if facts:
        return "\n".join(facts)[:1200]
    return ("نتیجه قابل‌گزارش از ابزارهای اجراشده به دست نیامد."
            if any(ord(ch) > 0x600 for ch in (request or ""))
            else "No reportable result was produced by the executed tools.")
