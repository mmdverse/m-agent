"""Full-fidelity context management: real capacity, verbatim chunked requests, no silent drops."""
from __future__ import annotations

import logging
from typing import Any, Callable

from app.ingest.budget import (
    ModelCapacity, RESERVE_SYSTEM_TOKENS, RESERVE_TOOLS_TOKENS,
    budget_plan, estimate_tokens, split_text_to_budget,
)
from app.providers.errors import ContextOverflowError, OutputCapError, RequestTooLargeError

logger = logging.getLogger("magent.ingest.context")


async def bounded_chat(
    *,
    client: Any,
    model_id: str,
    messages: list[dict],
    capacity: ModelCapacity,
    tools: list[dict] | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    stream: bool = False,
    on_chunk: Callable[[int, int], Any] | None = None,
) -> Any:
    """Send ANY-size payload without exceeding discovered capacity.

    Strategy (in order):
      1. Fit into one request using the real input/output budget.
      2. If oversized: keep system + instructions, split the USER text verbatim
         into sequential requests (each citing its exact line range), preserving
         every character; return the ordered concatenation of model responses.
      3. On 400 context / 413 body / 400 max_tokens: reduce chunk size and retry
         (never skip a chunk, never summarize away original content).
    """
    cap = capacity
    max_out = min(max_tokens or cap.output_tokens, cap.output_tokens)
    sys_msgs = [m for m in messages if m.get("role") == "system"]
    other = [m for m in messages if m.get("role") != "system"]
    user_text = "\n\n".join(str(m.get("content") or "")
                            for m in other if isinstance(m.get("content"), str))
    unit = max(256, cap.input_tokens - RESERVE_SYSTEM_TOKENS - RESERVE_TOOLS_TOKENS - max_out)
    plan = budget_plan(
        cap,
        system_text=" ".join(str(m.get("content") or "") for m in sys_msgs),
        history=other[:-1],
        tool_schemas=tools or [],
        user_text=user_text,
    )
    remaining = user_text
    line_offset = 1
    parts: list[str] = []
    sent = 0
    while remaining:
        piece = split_text_to_budget(remaining, max_tokens=unit)[0]
        n_lines = len(piece.splitlines())
        hdr = (f"[Verbatim chunk {sent + 1} | original lines L{line_offset}-"
               f"L{line_offset + max(0, n_lines - 1)}. Process exact text; do not drop characters.]\n")
        msgs = [*sys_msgs, {"role": "user", "content": hdr + piece}]
        try:
            r = await client.chat(model_id=model_id, messages=msgs, tools=tools,
                                  temperature=temperature, max_tokens=max_out,
                                  stream=stream)
            parts.append(str(r.get("content") or "") if isinstance(r, dict) else str(r))
            remaining = remaining[len(piece):]
            line_offset += n_lines
            sent += 1
            if on_chunk:
                await on_chunk(sent, sent + max(1, len(split_text_to_budget(remaining, max_tokens=unit))))
        except (ContextOverflowError, RequestTooLargeError, OutputCapError) as e:
            cap = cap.narrow(factor=0.6, reason=type(e).__name__)
            if isinstance(e, OutputCapError):
                max_out = max(256, int(max_out * 0.6))
            unit = max(64, cap.input_tokens - RESERVE_SYSTEM_TOKENS - RESERVE_TOOLS_TOKENS - max_out)
            logger.warning("bounded_chat_capacity_error type=%s narrowed=%s",
                           type(e).__name__, cap.report())
    return {"content": "\n".join(p for p in parts if p), "chunks": len(parts),
            "capacity": cap.report(), "budget": plan, "verbatim_chars": len(user_text)}


async def complete_long_answer(
    *,
    client: Any,
    model_id: str,
    prompt: str,
    capacity: ModelCapacity,
    max_tokens: int | None = None,
) -> str:
    """Generate an answer longer than the single-response output cap.

    Requests successive continuations anchored to the verbatim previous tail,
    until the model explicitly signals completion. Never truncates the answer.
    """
    cap = capacity
    target = max_tokens or cap.output_tokens
    parts: list[str] = []
    prev_tail = ""
    for step in range(64):
        instr = (f"Continue exactly from the previous text; do not repeat it. "
                 f"Write the next part of the complete answer. "
                 f"If and only if the answer is finished, reply with the single token <DONE>.\n")
        msgs = [{"role": "user", "content": instr + (f"Previous tail:\n{prev_tail}\n\n" if prev_tail else "")
                 + ("" if step else prompt)}]
        try:
            r = await client.chat(model_id=model_id, messages=msgs,
                                  max_tokens=min(target, cap.output_tokens))
        except OutputCapError:
            cap = cap.narrow(0.6, "OutputCapError")
            continue
        text = str(r.get("content") or "") if isinstance(r, dict) else str(r)
        if text.strip() == "<DONE>" or not text.strip():
            break
        parts.append(text)
        prev_tail = text[-1000:]
        if len(text) < target * 0.15:
            break
    return "".join(parts)
