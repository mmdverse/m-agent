"""Recovery engine: classify errors, bounded retries, provider fallback, replanning."""
from __future__ import annotations
import asyncio
from app.brain.refusal import classify_provider_error
from app.core.events import events


TRANSIENT_MARKERS = ("timeout", "timed out", "connecterror", "network error", "429", "500", "502", "503", "504", "temporarily")
PERMANENT_MARKERS = ("401", "403", "unauthorized", "invalid api key", "model not found", "404", "permission denied", "denied")


def classify_error(error: str) -> str:
    e = (error or "").lower()
    if any(m in e for m in PERMANENT_MARKERS):
        return "permanent"
    if any(m in e for m in TRANSIENT_MARKERS):
        return "transient"
    return "unknown"


async def recover_step(error: str, *, attempt: int, max_attempts: int = 2,
                       run_id: str | None = None, agent_id: str | None = None) -> dict:
    pol = classify_provider_error(None, error)
    kind = "provider_policy" if pol["source"] == "provider_policy" else classify_error(error)
    should_retry = kind not in ("permanent", "provider_policy") and attempt < max_attempts
    await events.emit("recovery", f"Error classified as {kind}; " + ("retrying" if should_retry else "no retry"),
                      run_id=run_id, agent=agent_id, tool=None,
                      status="warning" if should_retry else "failed", component="recovery",
                      data={"kind": kind, "attempt": attempt})
    if should_retry:
        await asyncio.sleep(min(2.0, 0.3 * attempt))
    return {"kind": kind, "retry": should_retry, "reason": error[:300]}
