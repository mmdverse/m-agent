"""Real model capacity resolution (audit flaw F2 / P1 / P2).

Detection order is explicit and per-field, never a global constant:

    1. explicit model setting      (ModelConfig.capabilities['context_length'|'max_output_tokens'])
    2. validated model capability  (probe verified: capabilities['verified'] and a probed value)
    3. provider-level setting      (Provider.advanced)
    4. observed by real experiments (learned after a ContextOverflowError, persisted)
    5. conservative fallback

The observed value always wins *downwards*: a provider that rejected N tokens can
never again be treated as larger than what it accepted. Input and output windows
are independent; no code path may overwrite a user's real context window.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from app.nextgen import store

FALLBACK_INPUT = 8192          # conservative on purpose: a wrong-small guess degrades,
FALLBACK_OUTPUT = 2048         # a wrong-large guess hard-fails.
OUTPUT_CEILING = 8192          # derived output for big windows (code/doc artifacts)
MIN_INPUT = 1024
MIN_OUTPUT = 256
KEY_PREFIX = "capacity:"


@dataclass
class Capacity:
    input_tokens: int
    output_tokens: int
    sources: dict[str, str] = field(default_factory=dict)
    observed_max_input: int | None = None
    notes: list[str] = field(default_factory=list)

    def report(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "sources": self.sources,
            "observed_max_input": self.observed_max_input,
            "notes": self.notes,
        }

    def clamp_output(self, requested: int | None) -> int:
        want = int(requested or self.output_tokens)
        return max(MIN_OUTPUT, min(want, self.output_tokens))

    def fits(self, input_tokens: int) -> bool:
        return int(input_tokens) <= self.input_tokens


def _int(v: Any) -> int | None:
    try:
        n = int(v)
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def _key(provider_id: str, model_id: str) -> str:
    return f"{KEY_PREFIX}{provider_id or '?'}::{model_id or '?'}"


def load_observed(db_path: str | None, provider_id: str, model_id: str) -> dict[str, Any]:
    if not db_path:
        return {}
    try:
        con = store.connect(db_path)
        try:
            row = con.execute("SELECT value FROM nextgen_meta WHERE key=?", (_key(provider_id, model_id),)).fetchone()
            return store.loads(row["value"] if row else None, {}) or {}
        finally:
            con.close()
    except Exception:
        return {}


def save_observed(db_path: str | None, provider_id: str, model_id: str, **values: Any) -> None:
    if not db_path:
        return
    cur = load_observed(db_path, provider_id, model_id)
    cur.update(values)
    cur["updated_at"] = store.now()
    try:
        con = store.connect(db_path)
        try:
            con.execute(
                "INSERT INTO nextgen_meta(key, value, updated_at) VALUES(?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (_key(provider_id, model_id), store.dumps(cur), store.now()),
            )
        finally:
            con.close()
    except Exception:
        pass


def resolve(*, model: Any = None, provider: Any = None, db_path: str | None = None,
            model_hint: dict | None = None) -> Capacity:
    """Resolve the real window for this (provider, model) pair."""
    def _attr(obj: Any, key: str, default: Any = None) -> Any:
        if obj is None:
            return default
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    caps: dict[str, Any] = {}
    if isinstance(model, dict):
        # plain dicts (tests, eval harness, provider discovery) may carry the window
        # at the top level instead of inside `capabilities`
        caps = {k: v for k, v in model.items() if k != "capabilities"}
        caps.update(dict(model.get("capabilities") or {}))
    elif model is not None:
        caps = dict(getattr(model, "capabilities", None) or {})
        for k in ("context_window", "context_length", "max_tokens"):
            v = getattr(model, k, None)
            if v is not None and k not in caps:
                caps[k] = v
    if model_hint:
        caps.update({k: v for k, v in model_hint.items() if v is not None})
    adv = dict(_attr(provider, "advanced", None) or {})
    provider_id = str(_attr(provider, "id", "") or "")
    model_id = str(_attr(model, "model_id", None) or _attr(model, "id", "") or "")

    verified = bool(caps.get("verified"))
    observed = load_observed(db_path, provider_id, model_id)
    sources: dict[str, str] = {}
    notes: list[str] = []

    def pick(*candidates: tuple[Any, str]) -> tuple[int | None, str]:
        for value, label in candidates:
            n = _int(value)
            if n:
                return n, label
        return None, ""

    inp, src = pick(
        (caps.get("context_length"), "model_explicit"),
        (caps.get("context_window"), "model_explicit"),
        (caps.get("context_length") if verified else None, "model_verified"),
        (adv.get("context_length"), "provider_setting"),
        (observed.get("max_input"), "observed"),
        (FALLBACK_INPUT, "fallback"),
    )
    out, osrc = pick(
        (caps.get("max_output_tokens"), "model_explicit"),
        (caps.get("max_tokens"), "model_explicit"),
        (adv.get("max_output_tokens"), "provider_setting"),
        (observed.get("max_output"), "observed"),
    )
    if out is None:
        # Derive output from the window instead of pinning it to 2048: a 128k model
        # can produce a real code artifact, an 8k model still gets 2048.
        out = max(MIN_OUTPUT, min(OUTPUT_CEILING, (inp or FALLBACK_INPUT) // 4))
        osrc = "derived"
    sources["input"] = src
    sources["output"] = osrc

    observed_max = _int(observed.get("max_input"))
    if observed_max and inp and observed_max < inp:
        notes.append(f"observed cap {observed_max} < configured {inp}: using observed")
        inp, sources["input"] = observed_max, "observed"

    if not obs_note_present(observed) and inp in (None, 0):
        notes.append("no capacity information found; conservative fallback applied")

    return Capacity(input_tokens=max(MIN_INPUT, int(inp or FALLBACK_INPUT)),
                    output_tokens=max(MIN_OUTPUT, int(out)),
                    sources=sources, observed_max_input=observed_max, notes=notes)


def obs_note_present(observed: dict) -> bool:
    return bool(observed)


def observe_overflow(*, db_path: str | None, provider_id: str, model_id: str,
                     attempted_input: int, error: str = "") -> Capacity:
    """A provider rejected `attempted_input` tokens: learn a smaller real window.

    Uses a 0.75 factor (the request also carried system+tools the provider counted)
    and never raises a previously learned cap.
    """
    proposed = max(MIN_INPUT, int(attempted_input * 0.75))
    cur = load_observed(db_path, provider_id, model_id)
    prev = _int(cur.get("max_input"))
    cap = min(proposed, prev) if prev else proposed
    save_observed(db_path, provider_id, model_id, max_input=cap,
                  last_error=str(error)[:300], updated_at_ts=time.time())
    return Capacity(input_tokens=cap, output_tokens=MIN_OUTPUT,
                    sources={"input": "observed_overflow", "output": "fallback"},
                    observed_max_input=cap,
                    notes=[f"after overflow: capped input to {cap}"])


def observe_success(*, db_path: str | None, provider_id: str, model_id: str,
                    used_input: int, used_output: int | None = None) -> None:
    """Record a successful call so future overflow guesses are better bounded."""
    if used_input <= 0:
        return
    cur = load_observed(db_path, provider_id, model_id)
    best = max(int(cur.get("known_good_input") or 0), int(used_input))
    upd = {"known_good_input": best}
    if used_output:
        upd["max_output"] = max(int(cur.get("max_output") or 0), int(used_output)) or None
    save_observed(db_path, provider_id, model_id, **upd)


def status(db_path: str | None) -> dict[str, Any]:
    """Inventory of learned capacities (observability / diagnostics endpoint)."""
    if not db_path:
        return {"learned": []}
    try:
        con = store.connect(db_path)
        try:
            rows = con.execute(
                "SELECT key, value, updated_at FROM nextgen_meta WHERE key LIKE ? ORDER BY updated_at DESC LIMIT 200",
                (KEY_PREFIX + "%",)).fetchall()
        finally:
            con.close()
    except Exception:
        return {"learned": []}
    out = []
    for r in rows:
        rec = store.loads(r["value"], {}) or {}
        out.append({"target": r["key"][len(KEY_PREFIX):], **rec, "updated_at": r["updated_at"]})
    return {"learned": out}


def dumps(o: Any) -> str:  # tiny helper for logs
    return json.dumps(o, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- output budget
BASE_OUTPUT = {
    "code": 8192, "refactor": 8192, "doc": 8192,
    "analysis": 6144, "deploy": 4096, "config": 4096,
    "payload": 4096, "script": 4096,
    "answer": 2048,          # was 512: a hard cap that truncated real answers (audit F12)
    "greeting": 512,
}
LONG_HINTS = ("explain", "detailed", "in depth", "step by step", "کامل", "مفصل", "توضیح بده",
              "گام به گام", "تحلیل کن", "why", "چرا")


def output_budget(cap: "Capacity", *, artifact_type: str = "answer", request: str = "",
                  minimum: int = 512) -> int:
    """Provider-aware output budget: no fixed artificial ceiling, never above the model."""
    base = BASE_OUTPUT.get(str(artifact_type or "answer"), 2048)
    req = str(request or "")
    if any(h in req.lower() for h in LONG_HINTS):
        base = int(base * 1.5)
    if artifact_type in ("answer", None) and len(req) > 800:
        base = max(base, 3072)
    base = max(minimum, base)
    return max(minimum, min(base, int(cap.output_tokens)))
