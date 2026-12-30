"""Typed provider errors for context/output overflow recovery."""
from __future__ import annotations

from app.providers.client import ProviderError


class ProviderLimitError(ProviderError):
    """Quota / credit / plan limit exhausted on the provider (HTTP 429 & friends).

    NOT a transient error: retrying the same provider right away cannot succeed.
    The router treats it as "this shop is closed for now" — switch providers and
    record a cooldown so subsequent turns do not knock on the locked door.
    """

    def __init__(self, message: str, status_code: int | None = 429):
        super().__init__(message, status_code=status_code, retryable=False)



class ContextOverflowError(ProviderError):
    """HTTP 400 context_length_exceeded — input exceeds model context window."""

    def __init__(self, message: str):
        super().__init__(message, status_code=400, retryable=False)


class RequestTooLargeError(ProviderError):
    """HTTP 413 body_too_large — request body exceeds provider plan cap."""

    def __init__(self, message: str):
        super().__init__(message, status_code=413, retryable=False)


class OutputCapError(ProviderError):
    """HTTP 400 max_tokens / max_output_tokens rejected by provider."""

    def __init__(self, message: str):
        super().__init__(message, status_code=400, retryable=False)


import re

# Quota / credit / plan-exhaustion phrasing seen across OpenAI-compatible providers.
_LIMIT_MARKERS = re.compile(
    r"(?i)quota|insufficient|credit|billing|balance|exceeded your|usage limit|"
    r"plan limit|limit reached|rate limit exceeded|too many requests|"
    r"monthly limit|daily limit|token limit reached|exhausted")


def classify_http_error(status: int | None, detail: str) -> type[ProviderError] | None:
    low = str(detail or "").lower()
    if status == 413 or "body_too_large" in low or "request entity too large" in low:
        return RequestTooLargeError
    if status == 400 and ("context_length_exceeded" in low or "context length" in low
                          or "maximum context" in low or "prompt is too long" in low):
        return ContextOverflowError
    if status == 400 and ("max_tokens" in low or "max_output_tokens" in low
                          or "invalid_max_tokens" in low):
        return OutputCapError
    if status == 429 or _LIMIT_MARKERS.search(low or ""):
        return ProviderLimitError
    return None
