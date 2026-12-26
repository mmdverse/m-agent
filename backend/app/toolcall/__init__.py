"""Universal, model- and provider-independent tool calling engine."""
from __future__ import annotations
from app.toolcall.models import (
    ToolDescriptor, CanonicalToolCall, ParseIssue, CanonicalResponse,
    ToolCallRequest, ToolExecution, EngineResult, ToolCallMode,
)
from app.toolcall.engine import universal_engine, UniversalToolCallingEngine

__all__ = [
    "ToolDescriptor", "CanonicalToolCall", "ParseIssue", "CanonicalResponse",
    "ToolCallRequest", "ToolExecution", "EngineResult", "ToolCallMode",
    "UniversalToolCallingEngine", "universal_engine",
]
