"""Canonical internal format for every model, provider and tool-calling method."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable


class ToolCallMode(str, Enum):
    NATIVE_OPENAI = "native_openai"
    STRUCTURED_JSON = "structured_json"
    TEXT_JSON = "text_json"


MODE_DOWNGRADE = [ToolCallMode.NATIVE_OPENAI, ToolCallMode.STRUCTURED_JSON, ToolCallMode.TEXT_JSON]


@dataclass(frozen=True)
class ToolDescriptor:
    id: str
    name: str
    description: str
    input_schema: dict[str, Any]
    permission: str = "read"
    timeout: int = 30
    category: str = "core"

    def openai_schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.id, "description": self.description[:500],
            "parameters": self.input_schema or {"type": "object", "properties": {}},
        }}

    def compact(self) -> dict[str, Any]:
        return {"name": self.id, "description": self.description[:400],
                "parameters": self.input_schema or {"type": "object", "properties": {}}}


@dataclass
class CanonicalToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    method: ToolCallMode = ToolCallMode.NATIVE_OPENAI
    raw: dict[str, Any] | None = None
    repair_note: str = ""


@dataclass
class ParseIssue:
    raw: str
    reason: str
    repaired: bool = False
    hint: str = ""


@dataclass
class CanonicalResponse:
    content: str
    tool_calls: list[CanonicalToolCall] = field(default_factory=list)
    issues: list[ParseIssue] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    reasoning: str = ""
    finish_reason: str = ""
    method: ToolCallMode = ToolCallMode.NATIVE_OPENAI
    raw: Any = None


@dataclass
class ToolCallRequest:
    messages: list[dict[str, Any]]
    tools: list[ToolDescriptor]
    client: Any  # ProviderAdapter or OpenAICompatibleClient-compatible provider client
    model_id: str
    mode: ToolCallMode | None = None
    capabilities: dict[str, Any] | None = None
    max_calls: int = 6
    max_repairs: int = 2
    temperature: float | None = None
    max_tokens: int | None = None
    max_tool_output_chars: int = 24000  # context-budget excerpt; full output always persisted
    extra: dict[str, Any] | None = None
    allowed_tools: list[str] | None = None
    run_id: str = ""
    agent_id: str = ""
    ctx: dict[str, Any] = field(default_factory=dict)
    on_artifact: Callable[[str, Any], None] | None = None
    on_stream: Callable[[str], Awaitable[None] | None] | None = None
    on_reasoning: Callable[[str], Awaitable[None] | None] | None = None


@dataclass
class ToolExecution:
    call_id: str
    tool_name: str
    arguments: dict[str, Any]
    status: str
    output: Any = None
    error: str = ""
    execution_id: str = ""
    repair_note: str = ""
    output_file: str = ""       # full verbatim tool output on disk when excerpted
    output_truncated: bool = False


@dataclass
class EngineResult:
    content: str
    tool_calls: list[ToolExecution] = field(default_factory=list)
    method: ToolCallMode = ToolCallMode.NATIVE_OPENAI
    downgrades: list[str] = field(default_factory=list)
    rounds: int = 0
    repairs: int = 0
    usage: dict[str, Any] = field(default_factory=dict)
    reasoning: str = ""
    errors: list[str] = field(default_factory=list)
    budget_reached: bool = False


class ModeUnsupported(Exception):
    """Raised when the provider/model rejects a tool-calling transport."""
    def __init__(self, mode: ToolCallMode, detail: str = ""):
        super().__init__(detail or f"Unsupported tool calling mode: {mode.value}")
        self.mode = mode
        self.detail = detail
