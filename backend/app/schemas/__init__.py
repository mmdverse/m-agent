from __future__ import annotations
from typing import Any
from pydantic import BaseModel, Field


class ProviderCreate(BaseModel):
    """Four mandatory fields + one optional display name; advanced hidden/collapsible."""
    name: str = Field(min_length=1, max_length=160)
    base_url: str = Field(min_length=4, max_length=512)
    api_key: str = Field(min_length=1)
    model_id: str = Field(min_length=1, max_length=256)
    display_name: str = ""
    advanced: dict[str, Any] = Field(default_factory=dict)


class ProviderUpdate(BaseModel):
    name: str | None = None
    base_url: str | None = None
    api_key: str | None = None  # replace without exposing stored value
    advanced: dict[str, Any] | None = None
    enabled: bool | None = None


class ModelCreate(BaseModel):
    model_id: str = Field(min_length=1, max_length=256)
    display_name: str = ""
    capabilities: dict[str, Any] = Field(default_factory=dict)
    priority: int = 50
    system_prompt: str = ""


class ModelUpdate(BaseModel):
    display_name: str | None = None
    enabled: bool | None = None
    is_default: bool | None = None
    capabilities: dict[str, Any] | None = None
    priority: int | None = None
    system_prompt: str | None = None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    conversation_id: str | None = None
    project_id: str | None = None
    model_id: str | None = None  # None or "auto" => Auto mode
    auto_model: bool = True
    autonomy: str = "FULL"
    attachments: list[str] = Field(default_factory=list)  # workspace relative paths
    stream: bool = True
    mode: str | None = None  # policy-engine mode override for this turn
    raw: bool = False        # break-glass raw pass-through for this turn


class TerminalRequest(BaseModel):
    command: str = Field(min_length=1)
    cwd: str = ""
    timeout: int | None = None
    background: bool = False
    authorized_destructive: bool = False


class MCPServerCreate(BaseModel):
    name: str = Field(min_length=1)
    transport: str = "stdio"  # stdio|streamable_http
    command: str = ""
    args: list[str] = Field(default_factory=list)
    url: str = ""
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)


class SkillCreate(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""
    instructions: str = ""
    scripts: dict[str, str] = Field(default_factory=dict)


class MemoryCreate(BaseModel):
    category: str = "long_term"
    content: str = Field(min_length=1)
    project_id: str | None = None
    conversation_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    importance: float = 0.5


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""


class FileWriteRequest(BaseModel):
    path: str = Field(min_length=1)
    content: str = ""


class FileOperationRequest(BaseModel):
    source: str
    destination: str = ""


class SettingsUpdate(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    backend: str = "auto"  # auto|ddgs|searxng|html
    category: str = "general"  # general|news|docs|code
    max_results: int = 10


class BrowserNavigateRequest(BaseModel):
    url: str = Field(min_length=3)
    tab_id: str | None = None


class BrowserActionRequest(BaseModel):
    tab_id: str | None = None
    selector: str = ""
    text: str = ""
    value: str = ""
    direction: str = "down"
    script: str = ""
