"""Typed provider errors for context/output overflow recovery."""
from __future__ import annotations

from app.providers.client import ProviderError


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
    return None
