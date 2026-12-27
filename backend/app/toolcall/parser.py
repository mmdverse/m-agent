"""Lenient structured tool-call parser with explicit repair reporting."""
from __future__ import annotations
import json, re, uuid
from typing import Any
from app.toolcall.models import CanonicalToolCall, ParseIssue, ToolCallMode


def strip_thinking(text: str) -> str:
    return re.sub(r"<think>[\s\S]*?(?:</think>|$)", "", text or "", flags=re.I).strip()


def _single_to_double(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_double = False
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            out.append(text[i:i + 2]); i += 2; continue
        if c == '"':
            in_double = not in_double; out.append(c); i += 1; continue
        if c == "'" and not in_double:
            j = i + 1
            buf = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    pair = text[j:j + 2]
                    buf.append("'" if pair == "\\'" else pair)
                    j += 2
                    continue
                if text[j] == "'":
                    break
                buf.append(text[j]); j += 1
            val = "".join(buf).replace('\\"', '"').replace('"', '\\"')
            out.append('"' + val + '"')
            i = j + 1
            continue
        out.append(c); i += 1
    return "".join(out)


def _repair_json(text: str) -> str:
    s = text.strip()
    if "'" in s:
        s = _single_to_double(s)
    s = re.sub(r",\s*([}\]])", r"\1", s)
    s = re.sub(r"(?<=[{,])\s*([A-Za-z_][A-Za-z0-9_-]*)\s*:", r'"\1":', s)
    stack: list[str] = []
    in_str = False
    esc = False
    pairs = {"}": "{", "]": "["}
    depth_open = 0
    depth_close = 0
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch); depth_open += 1
        elif ch in "}]" and stack and stack[-1] == pairs[ch]:
            stack.pop(); depth_close += 1
    if in_str:
        s += '"'
    if stack:
        s += "".join("}" if c == "{" else "]" for c in reversed(stack))
    if depth_open > depth_close + 6:
        raise ValueError("implausibly truncated JSON")
    return s


def _loads_maybe_repair(raw: str) -> tuple[Any, bool]:
    try:
        return json.loads(raw), False
    except (ValueError, TypeError):
        return json.loads(_repair_json(raw)), True


def _json_spans(text: str) -> list[str]:
    """Find top-level balanced {...} or [...] spans, respecting JSON strings."""
    spans: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch not in "{[":
            i += 1
            continue
        start = i
        stack: list[str] = []
        in_str = False
        esc = False
        pairs = {"}": "{", "]": "["}
        while i < n:
            c = text[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c in "{[":
                stack.append(c)
            elif c in "}]":
                if stack and stack[-1] == pairs[c]:
                    stack.pop()
                    if not stack:
                        i += 1
                        break
            i += 1
        spans.append(text[start:i])
    return spans


def _normalize_candidates(obj: Any, mode: ToolCallMode, issues: list[ParseIssue]) -> list[CanonicalToolCall]:
    calls: list[CanonicalToolCall] = []
    items: list[Any] = []
    if isinstance(obj, dict):
        if "tool_calls" in obj or "calls" in obj:
            v = obj.get("tool_calls") if "tool_calls" in obj else obj.get("calls")
            if isinstance(v, list):
                items = v
            elif isinstance(v, dict):
                items = [v]
        elif isinstance(obj.get("tool_call"), dict):
            items = [obj["tool_call"]]
        elif any(k in obj for k in ("answer", "final_answer", "content", "text", "message")) and not any(
                k in obj for k in ("name", "tool", "tool_name", "function", "args", "arguments")):
            return []  # canonical final answer, not a tool call
        else:
            items = [obj]
    elif isinstance(obj, list):
        items = obj
    else:
        issues.append(ParseIssue(str(obj)[:300], "JSON is not an object or array", False))
        return []

    for item in items:
        if not isinstance(item, dict):
            issues.append(ParseIssue(str(item)[:300], "tool call entry is not an object", False))
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else None
        name = (item.get("name") or item.get("tool") or item.get("tool_name") or
                (fn.get("name") if fn else None))
        args = item.get("arguments") if item.get("arguments") is not None else (
            item.get("args") if item.get("args") is not None else (fn.get("arguments") if fn else None))
        if args is None:
            args = {}
        repaired_arg = False
        if isinstance(args, str):
            try:
                args, rep = _loads_maybe_repair(args)
                repaired_arg = rep
            except Exception:
                issues.append(ParseIssue(args[:300], "arguments string is not valid JSON", False,
                                         "Return arguments as a JSON object, not text."))
                continue
        if not isinstance(args, dict):
            issues.append(ParseIssue(str(args)[:300], "arguments must be a JSON object", False,
                                     "Return arguments as a JSON object."))
            continue
        if not isinstance(name, str) or not name.strip():
            issues.append(ParseIssue(json.dumps(item, ensure_ascii=False)[:300],
                                     "missing tool name", False,
                                     "Include the exact tool name."))
            continue
        cid = str(item.get("id") or item.get("call_id") or
                  "call-" + uuid.uuid4().hex[:10])
        note = "repaired stringified arguments" if repaired_arg else ""
        calls.append(CanonicalToolCall(id=cid, name=name.strip(), arguments=args,
                                       method=mode, raw=item, repair_note=note))
    return calls


def parse_tool_calls(text: str, mode: ToolCallMode = ToolCallMode.TEXT_JSON) -> tuple[list[CanonicalToolCall], list[ParseIssue]]:
    """Parse model text into canonical calls; returns (calls, issues). Pure function, never executes tools."""
    issues: list[ParseIssue] = []
    clean = strip_thinking(text or "")
    if not clean:
        return [], issues
    calls: list[CanonicalToolCall] = []

    # Explicit <tool_call> blocks have priority
    tag_spans = re.findall(r"<tool_call[^>]*>([\s\S]*?)</tool_call>", clean, flags=re.I)
    fenced = re.findall(r"```(?:json|tool_calls?)?\s*([\s\S]*?)```", clean, flags=re.I)
    raw_spans = [s.strip() for s in (tag_spans + fenced) if s.strip()]
    if not raw_spans:
        raw_spans = _json_spans(clean)
        if not raw_spans:
            raw_spans = [clean]

    # Prose-prefixed tool calls: "Executing: terminal_execute {\"command\": ...}" or
    # "terminal_execute {\"command\": ...}". Only exact registered tool IDs qualify,
    # so ordinary text containing a dict (e.g. "Live market price: {\"asset\": ...}")
    # is NOT mistaken for a tool invocation.
    if not calls:
        try:
            from app.tools.registry import registry
            known = {t["id"] for t in registry.list()}
        except Exception:
            known = set()
        for m in re.finditer(r"(?<![A-Za-z0-9_])([a-z][a-z0-9_]{2,})\s*(?::|=|\s)\s*(?=\{)", clean):
            name = m.group(1)
            if name not in known:
                continue
            pos = clean.find("{", m.end())
            spans = _json_spans(clean[pos:])
            if not spans:
                continue
            raw_spans.append(json.dumps({"tool": name, "args": spans[0]}, ensure_ascii=False))

    for raw in raw_spans:
        try:
            obj, repaired = _loads_maybe_repair(raw)
        except Exception as e:
            issues.append(ParseIssue(raw[:400], f"invalid JSON: {type(e).__name__}: {str(e)[:120]}", False,
                                     "Output ONLY a valid JSON object: {\"tool_calls\":[{\"name\":...,\"arguments\":{...}}]}"))
            continue
        got = _normalize_candidates(obj, mode, issues)
        if repaired and got and not any(i.raw == raw for i in issues):
            issues.append(ParseIssue(raw[:300], "repaired malformed JSON", True))
        calls.extend(got)
    return calls, issues
