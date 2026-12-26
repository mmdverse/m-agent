"""Validate and repair canonical tool calls against the central Tool Registry schemas."""
from __future__ import annotations
import difflib, json
from typing import Any
from app.toolcall.models import CanonicalToolCall, ToolDescriptor

_TYPES = {
    "string": str, "integer": int, "number": (int, float),
    "boolean": bool, "array": list, "object": dict, "null": type(None),
}


def _coerce(value: Any, schema: dict[str, Any]) -> tuple[Any, str]:
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), t[0] if t else None)
    if not t or t == "any":
        return value, ""
    if t == "integer" and isinstance(value, str):
        try:
            return int(value.strip()), ""
        except ValueError:
            pass
    if t == "number" and isinstance(value, str):
        try:
            return float(value.strip()), ""
        except ValueError:
            pass
    if t == "boolean" and isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "1", "yes"}:
            return True, ""
        if low in {"false", "0", "no"}:
            return False, ""
    if t == "array" and isinstance(value, str):
        s = value.strip()
        if s.startswith("[") or s.startswith("{"):
            try:
                return json.loads(s), ""
            except ValueError:
                pass
    if t == "object" and isinstance(value, str):
        s = value.strip()
        if s.startswith("{"):
            try:
                return json.loads(s), ""
            except ValueError:
                pass
    expected = _TYPES.get(t)
    if expected and isinstance(value, expected) and not (t == "boolean" and isinstance(value, int)):
        return value, ""
    return value, f"expected {t}, got {type(value).__name__}"


def _validate_schema(args: dict[str, Any], schema: dict[str, Any], path: str = "") -> tuple[dict[str, Any], list[str]]:
    schema = schema or {"type": "object", "properties": {}}
    out: dict[str, Any] = {}
    errors: list[str] = []
    props = schema.get("properties") or {}
    required = schema.get("required") or []
    for key, val in args.items():
        if props and key not in props:
            errors.append(f"unknown argument '{key}' removed")
            continue
        sub = props.get(key) or {}
        coerced, err = _coerce(val, sub)
        if err:
            errors.append(f"{path}{key}: {err}")
            continue
        if "enum" in sub and coerced not in sub["enum"]:
            errors.append(f"{path}{key}: must be one of {sub['enum']}")
            continue
        if sub.get("type") == "object" and isinstance(coerced, dict):
            cleaned, sub_err = _validate_schema(coerced, sub, path=f"{path}{key}.")
            errors.extend(sub_err)
            coerced = cleaned
        if sub.get("type") == "array" and isinstance(coerced, list) and isinstance(sub.get("items"), dict):
            fixed = []
            for i, item in enumerate(coerced):
                v, e = _coerce(item, sub["items"])
                if e:
                    errors.append(f"{path}{key}[{i}]: {e}")
                else:
                    fixed.append(v)
            coerced = fixed
        out[key] = coerced
    for key in required:
        if key not in out:
            errors.append(f"missing required argument '{key}'")
    return out, errors


def validate_call(call: CanonicalToolCall, descriptors: dict[str, ToolDescriptor]) -> tuple[CanonicalToolCall | None, str]:
    """Return (repaired_call, note). None means unrecoverable; note is a repair hint for the model."""
    spec = descriptors.get(call.name)
    if not spec:
        close = difflib.get_close_matches(call.name, list(descriptors.keys()), n=3, cutoff=0.5)
        hint = f"Unknown tool '{call.name}'. Available tools: {', '.join(sorted(descriptors.keys()))}"
        if close:
            hint += f". Did you mean: {', '.join(close)}?"
        return None, hint
    if not isinstance(call.arguments, dict):
        return None, f"Tool '{call.name}' requires a JSON object of arguments."
    cleaned, errors = _validate_schema(call.arguments, spec.input_schema)
    notes = [call.repair_note] if call.repair_note else []
    notes.extend(errors)
    if any(e.startswith("missing required") or ": expected " in e or "must be one of" in e for e in errors):
        return None, f"Invalid arguments for '{call.name}': {'; '.join(errors)}. Expected schema: {json.dumps(spec.input_schema, ensure_ascii=False)[:600]}"
    call.arguments = cleaned
    call.repair_note = "; ".join(n for n in notes if n)
    return call, call.repair_note
