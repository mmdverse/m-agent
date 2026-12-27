"""Dynamic Context & Token Budget Manager — provider-independent, measured capacity.

Never assumes a fixed context window. Capacity comes from provider `advanced`,
model `capabilities`, `/v1/models` metadata or a conservative fallback, and is
adapted down when the provider returns 400/413. Token estimates use tiktoken
when available and a conservative Persian/English/code fallback otherwise.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

try:
    import tiktoken
    _ENC = tiktoken.get_encoding("cl100k_base")
except Exception:
    _ENC = None

FALLBACK_INPUT_TOKENS = 32000
FALLBACK_OUTPUT_TOKENS = 4096
RESERVE_SYSTEM_TOKENS = 1200
RESERVE_TOOLS_TOKENS = 1600
RESERVE_OUTPUT_FRACTION = 0.20


def estimate_tokens(text: Any) -> int:
    """Token estimate (tiktoken when installed, conservative CJK/Persian-aware fallback)."""
    s = str(text or "")
    if not s:
        return 0
    if _ENC is not None:
        try:
            return len(_ENC.encode(s, disallowed_special=()))
        except Exception:
            pass
    # Conservative: Persian script is often 1.5-2 chars/token, Latin/code ~3.5.
    fa = len(re.findall(r"[\u0600-\u06ff]", s))
    other = max(0, len(s) - fa)
    return max(1, int(fa / 1.6 + other / 3.4) + 1)


@dataclass
class ModelCapacity:
    input_tokens: int
    output_tokens: int
    source: str = "fallback"

    @staticmethod
    def discover(
        *, provider: Any = None, model: Any = None, capacity_hint: dict | None = None,
        observed_input: int | None = None, observed_output: int | None = None,
    ) -> "ModelCapacity":
        """Resolve real capacity from provider/model metadata; never hardcode one vendor."""
        adv = {}
        caps = {}
        if provider is not None:
            adv = dict(getattr(provider, "advanced", None) or {})
        if model is not None:
            caps = dict(getattr(model, "capabilities", None) or {})
        if capacity_hint:
            caps.update(capacity_hint)
        raw_in = (adv.get("context_length") or caps.get("context_length")
                  or caps.get("max_input_tokens") or observed_input)
        raw_out = (adv.get("max_output_tokens") or caps.get("max_output_tokens")
                   or caps.get("max_tokens") or observed_output)
        try:
            inp = int(raw_in) if raw_in else FALLBACK_INPUT_TOKENS
        except (TypeError, ValueError):
            inp = FALLBACK_INPUT_TOKENS
        try:
            out = int(raw_out) if raw_out else FALLBACK_OUTPUT_TOKENS
        except (TypeError, ValueError):
            out = FALLBACK_OUTPUT_TOKENS
        # Some providers advertise total context (input+output); keep output headroom.
        if raw_in and not raw_out:
            out = max(FALLBACK_OUTPUT_TOKENS, min(65536, inp // 4))
        inp = max(1024, inp - max(0, out) if raw_in and not raw_out else inp)
        out = max(256, out)
        source = "provider_settings" if (adv.get("context_length") or adv.get("max_output_tokens")) else \
            ("model_capabilities" if caps else "fallback")
        if observed_input and observed_input <= inp:
            inp = max(1024, observed_input)
            source = "observed_400"
        if observed_output and observed_output < out:
            out = max(256, observed_output)
            source = "observed_400"
        return ModelCapacity(input_tokens=int(inp), output_tokens=int(out), source=source)

    def narrow(self, factor: float = 0.6, reason: str = "") -> "ModelCapacity":
        """Adapt to an observed provider rejection instead of guessing again."""
        return ModelCapacity(
            input_tokens=max(256, int(self.input_tokens * factor)),
            output_tokens=max(256, int(self.output_tokens * factor)),
            source=f"observed_400:{reason}" if reason else "observed_400",
        )

    def report(self) -> dict:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "source": self.source}


def budget_plan(
    capacity: ModelCapacity,
    *,
    system_text: str = "",
    history: list[dict] | None = None,
    tool_schemas: list[dict] | None = None,
    user_text: str = "",
) -> dict:
    """Compute exact token budget for every prompt component before sending."""
    sys_t = estimate_tokens(system_text)
    hist_t = sum(estimate_tokens(str(m.get("content") or "")) for m in (history or []))
    tool_t = estimate_tokens(tool_schemas)
    user_t = estimate_tokens(user_text)
    out_t = max(256, min(capacity.output_tokens, int(capacity.input_tokens * RESERVE_OUTPUT_FRACTION)))
    usable = max(512, capacity.input_tokens - out_t - RESERVE_SYSTEM_TOKENS - RESERVE_TOOLS_TOKENS)
    return {
        "capacity": capacity.report(),
        "input_token_budget": usable,
        "output_token_budget": out_t,
        "system_tokens": sys_t,
        "history_tokens": hist_t,
        "tools_tokens": tool_t,
        "user_tokens": user_t,
        "used_tokens": sys_t + hist_t + tool_t + user_t,
        "remaining_tokens": usable - (sys_t + hist_t + tool_t + user_t),
        "needs_compaction": (sys_t + hist_t + tool_t + user_t) > usable,
    }


def split_text_to_budget(text: str, max_tokens: int, *, min_lines: int = 1) -> list[str]:
    """Split text on line boundaries so each part fits max_tokens (never cuts a line)."""
    s = str(text or "")
    if not s:
        return []
    lines = s.splitlines(keepends=True)
    cap = max(64, int(max_tokens))
    if estimate_tokens(s) <= cap:
        return [s]
    parts: list[str] = []
    cur: list[str] = []
    for line in lines:
        if cur and estimate_tokens("".join(cur) + line) > cap:
            parts.append("".join(cur))
            cur = []
        cur.append(line)
        # One enormous single line: split on character boundaries only as last resort
        # while preserving exact characters in order.
        while len(cur) == 1 and estimate_tokens(cur[0]) > cap:
            huge = cur[0]
            step = max(64, int(len(huge) * cap / max(1, estimate_tokens(huge))))
            parts.append(huge[:step])
            cur = [huge[step:]]
    if cur:
        parts.append("".join(cur))
    assert "".join(parts) == s, "budget split lost content"
    return parts


def compact_history(
    history: list[dict], max_tokens: int, *, keep_last: int = 2
) -> list[dict]:
    """Drop oldest turns (from the front) to fit token budget; never mutate callers."""
    rows = [dict(m) for m in (history or [])]
    while rows and estimate_tokens("\n".join(str(m.get("content") or "") for m in rows)) > max_tokens:
        if len(rows) <= keep_last:
            break
        rows.pop(0)
    return rows


def trim_tools_to_budget(
    tools: list[dict], max_tokens: int, *, core: tuple[str, ...] = ("terminal_execute", "file_read", "file_write")
) -> list[dict]:
    """Reduce tool schema count to fit budget while retaining core execution tools."""
    out = list(tools or [])
    while out and estimate_tokens(out) > max_tokens and len(out) > len(core):
        removable = next((i for i, t in enumerate(out)
                          if (t.get("function", {}).get("name") or t.get("name")) not in core), None)
        if removable is None:
            break
        out.pop(removable)
    return out
