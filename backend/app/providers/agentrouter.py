"""AgentRouter provider-specific client with the Claude Code wire image.

AgentRouter's edge gates requests on the Claude Code client fingerprint
(User-Agent, anthropic-version/beta, x-app, X-Stainless-*); a plain
OpenAI-compatible client gets `401 unauthorized client detected`.

This module keeps the emulation strictly in the AgentRouter communication
layer: m-agent's core client, brain, streaming parser and tool-calling
pipeline are untouched. We speak AgentRouter's OpenAI-compatible surface
(https://agentrouter.org/v1) using Claude Code's headers, so SSE streaming
and tool calls flow through the existing OpenAI-compatible protocol.
"""
from __future__ import annotations
import platform
from typing import Any
import httpx

from app.providers.client import OpenAICompatibleClient, ProviderError

AGENTROUTER_HOST = "agentrouter.org"
CLAUDE_CLI_VERSION = "2.1.158"
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_BETA = (
    "claude-code-20250219,interleaved-thinking-2025-05-14,"
    "effort-2025-11-24,redact-thinking-2026-02-12"
)


def is_agentrouter(name: str, base_url: str) -> bool:
    """Identify an AgentRouter provider without changing any other provider."""
    return (AGENTROUTER_HOST in (base_url or "").lower()
            or "agentrouter" in (name or "").lower())


def claude_code_headers(api_key: str, *, timeout: float = 30) -> dict[str, str]:
    """Full Claude Code CLI wire-image header set expected by AgentRouter."""
    arch = "arm64" if platform.machine().lower() in {"aarch64", "arm64"} else "x64"
    os_name = {"Darwin": "macOS", "Windows": "Windows"}.get(platform.system(), "Linux")
    return {
        "Authorization": f"Bearer {api_key}" if api_key else "",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": f"claude-cli/{CLAUDE_CLI_VERSION} (external, sdk-cli)",
        "anthropic-version": ANTHROPIC_VERSION,
        "anthropic-beta": ANTHROPIC_BETA,
        "anthropic-dangerous-direct-browser-access": "true",
        "x-app": "cli",
        "x-stainless-lang": "js",
        "x-stainless-package-version": "0.60.0",
        "x-stainless-runtime": "node",
        "x-stainless-runtime-version": "v22.0.0",
        "x-stainless-os": os_name,
        "x-stainless-arch": arch,
        "x-stainless-retry-count": "0",
        "x-stainless-timeout": str(int(timeout)),
    }


class AgentRouterClient(OpenAICompatibleClient):
    """OpenAI-compatible client that presents itself as Claude Code to AgentRouter."""

    def __init__(self, base_url: str, api_key: str, *, advanced: dict | None = None,
                 timeout: int = 30):
        adv = dict(advanced or {})
        compat = dict(adv.get("compatibility") or {})
        # Claude Code's ANTHROPIC_BASE_URL is the bare domain. Normalize both
        # "https://agentrouter.org" and "https://agentrouter.org/v1" to the
        # OpenAI-compatible surface used by m-agent's core protocol.
        root = (base_url or "").rstrip("/")
        if root.endswith("/v1"):
            root = root[:-3]
        if root.endswith("/v1/chat/completions"):
            root = root[:-len("/v1/chat/completions")]
        if not root.startswith("http"):
            root = f"https://{AGENTROUTER_HOST}"
        super().__init__(root + "/v1", api_key, advanced=adv, timeout=timeout)
        self.path = adv.get("custom_api_path") or "/chat/completions"
        if not self.path.startswith("/"):
            self.path = "/" + self.path
        self.headers = claude_code_headers(api_key, timeout=self.timeout)
        custom = adv.get("custom_headers")
        if isinstance(custom, dict):
            for k, v in custom.items():
                if str(k).lower() not in {"host", "content-length"}:
                    self.headers[str(k)] = str(v)
        if isinstance(compat.get("extra_body"), dict):
            self.extra_body = compat["extra_body"]

    def _client(self) -> httpx.AsyncClient:
        async def guard(resp: httpx.Response) -> None:
            # AgentRouter's WAF returns 200 + Aliyun captcha HTML; never feed that
            # into JSON/SSE parsing. Non-HTML (including SSE) is untouched.
            if "text/html" in resp.headers.get("content-type", "").lower():
                await resp.aread()
                raise self._err(resp)

        return httpx.AsyncClient(timeout=self.timeout, follow_redirects=True,
                                 headers=self.headers,
                                 event_hooks={"response": [guard]})

    async def list_models(self) -> tuple[bool, list[str], str]:
        try:
            return await super().list_models()
        except ProviderError as e:
            return False, [], str(e)

    @staticmethod
    def _err(resp: httpx.Response) -> ProviderError:
        ct = resp.headers.get("content-type", "").lower()
        if "text/html" in ct and "<!doctype html" in resp.text[:200].lower():
            return ProviderError(
                f"HTTP {resp.status_code}: AgentRouter WAF/Bot challenge (HTML page, "
                "not an API error). Verify the Claude Code client headers and retry "
                "from an allowed network/IP.",
                status_code=resp.status_code,
                retryable=resp.status_code in {408, 429, 500, 502, 503, 504},
            )
        return OpenAICompatibleClient._err(resp)

    def _body(self, model_id, messages, *, tools, temperature, max_tokens, stream, extra):
        body = super()._body(model_id, messages, tools=tools, temperature=temperature,
                             max_tokens=max_tokens, stream=stream, extra=extra)
        # Claude Code sends an explicit max_tokens on every request.
        body.setdefault("max_tokens", 4096)
        if stream:
            body.setdefault("stream_options", {"include_usage": True})
        return body
