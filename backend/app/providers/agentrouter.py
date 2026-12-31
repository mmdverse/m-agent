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
from typing import Any, AsyncIterator
import httpx

from app.providers.client import CONNECT_TIMEOUT_S, OpenAICompatibleClient, ProviderError

AGENTROUTER_HOST = "agentrouter.org"
CLAUDE_CLI_VERSION = "2.1.158"
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_BETA = (
    "claude-code-20250219,interleaved-thinking-2025-05-14,"
    "effort-2025-11-24,redact-thinking-2026-02-12"
)
# Claude Opus 4.x supports 64k output tokens; downgrade only if a specific
# model on AgentRouter advertises a lower ceiling (400 max_tokens error).
# Only on HTTP 400 max_tokens rejection, max 3 steps. No timeout shrinking:
# providers differ widely in latency and no call may be cut by a timer.
TOKEN_CAP_LADDER = (16384, 8192, 4096)
TOKEN_CAP_TIMEOUT_FACTOR = (1.0, 0.7, 0.5)


def is_agentrouter(name: str, base_url: str) -> bool:
    """Identify an AgentRouter provider without changing any other provider."""
    return (AGENTROUTER_HOST in (base_url or "").lower()
            or "agentrouter" in (name or "").lower())


def claude_code_headers(api_key: str, *, timeout: float | None = None) -> dict[str, str]:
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
        "x-stainless-timeout": str(int(timeout)) if timeout and int(timeout) > 0 else "0",
    }


class AgentRouterClient(OpenAICompatibleClient):
    """OpenAI-compatible client that presents itself as Claude Code to AgentRouter."""

    def __init__(self, base_url: str, api_key: str, *, advanced: dict | None = None,
                 timeout: int | None = None):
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
        configured_cap = 0
        try:
            configured_cap = int(adv.get("max_output_tokens") or 0)
        except (TypeError, ValueError):
            configured_cap = 0
        # Honour provider/model output capacity; fall back to the 400-downgrade ladder.
        self._output_ladder = tuple(sorted({max(TOKEN_CAP_LADDER[-1], configured_cap), *TOKEN_CAP_LADDER},
                                           reverse=True)) if configured_cap > TOKEN_CAP_LADDER[-1] else TOKEN_CAP_LADDER
        self._token_cap = self._output_ladder[0]
        self._step_timeout = self.timeout

    def _client(self) -> httpx.AsyncClient:
        async def guard(resp: httpx.Response) -> None:
            # AgentRouter's WAF returns 200 + Aliyun captcha HTML; never feed that
            # into JSON/SSE parsing. Non-HTML (including SSE) is untouched.
            if "text/html" in resp.headers.get("content-type", "").lower():
                await resp.aread()
                raise self._err(resp)

        # Same liveness philosophy as the base client: the DIAL gets a bounded
        # 30s; the read side keeps the provider's own semantics (None = unlimited).
        return httpx.AsyncClient(
            timeout=httpx.Timeout(connect=CONNECT_TIMEOUT_S, read=self._step_timeout,
                                  write=None, pool=None),
            follow_redirects=True,
            headers={**self.headers,
                     "x-stainless-timeout": str(int(self._step_timeout))
                     if self._step_timeout else "0"},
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
        from app.providers.errors import classify_http_error
        detail = ""
        try:
            b = resp.json()
            detail = str(b.get("error", {}).get("message") if isinstance(b.get("error"), dict)
                         else b.get("error") or b.get("message") or "")
        except Exception:
            detail = resp.text[:400]
        special = classify_http_error(resp.status_code, detail)
        if special is not None:
            return special(f"HTTP {resp.status_code}: {detail or resp.reason_phrase}")
        return OpenAICompatibleClient._err(resp)

    @staticmethod
    def _max_tokens_rejected(err: ProviderError) -> bool:
        from app.providers.errors import OutputCapError
        if isinstance(err, OutputCapError):
            return True
        msg = str(err).lower()
        return (err.status_code == 400 and (
            "max_tokens" in msg or "max_output_tokens" in msg or "too large" in msg
            or "exceed" in msg or "maximum" in msg))

    def _body(self, model_id, messages, *, tools, temperature, max_tokens, stream, extra):
        # Keep small explicit limits (capability probes: 16/96/128) intact,
        # but give reasoning + long answers the maximum available headroom.
        if max_tokens is None or int(max_tokens) >= TOKEN_CAP_LADDER[-1]:
            max_tokens = self._token_cap
        body = super()._body(model_id, messages, tools=tools, temperature=temperature,
                             max_tokens=max_tokens, stream=stream, extra=extra)
        # Claude Code sends an explicit max_tokens on every request.
        body.setdefault("max_tokens", self._token_cap)
        if stream:
            body.setdefault("stream_options", {"include_usage": True})
        return body

    async def chat(self, model_id: str, messages: list[dict], *, tools: list[dict] | None = None,
                   temperature: float | None = None, max_tokens: int | None = None,
                   stream: bool = False, extra: dict | None = None) -> Any:
        for idx, cap in enumerate(self._output_ladder):
            self._token_cap = cap
            self._step_timeout = self.timeout  # never shrunk by the token ladder
            try:
                return await super().chat(model_id, messages, tools=tools,
                                          temperature=temperature, max_tokens=max_tokens,
                                          stream=stream, extra=extra)
            except ProviderError as e:
                if self._max_tokens_rejected(e) and idx + 1 < len(self._output_ladder):
                    continue
                raise
        raise ProviderError("All max_tokens caps rejected by AgentRouter")

    async def stream_chat(self, model_id: str, messages: list[dict], *, tools: list[dict] | None = None,
                          temperature: float | None = None, max_tokens: int | None = None,
                          extra: dict | None = None) -> AsyncIterator[dict]:
        url = self.base_url + self.path
        for idx, cap in enumerate(self._output_ladder):
            self._token_cap = cap
            self._step_timeout = self.timeout  # never shrunk by the token ladder
            body = self._body(model_id, messages, tools=tools, temperature=temperature,
                              max_tokens=max_tokens, stream=True, extra=extra)
            client = self._client()
            try:
                resp = await client.post(url, headers=self.headers, json=body)
                if resp.status_code >= 400:
                    err = self._err(resp)
                    await client.aclose()
                    if self._max_tokens_rejected(err) and idx + 1 < len(self._output_ladder):
                        continue
                    raise err
                if "text/event-stream" in resp.headers.get("content-type", "").lower():
                    async for chunk in self._stream_from_response(client, resp, close_client=True):
                        yield chunk
                    return
                data = resp.json()
                await client.aclose()
                yield {"type": "delta", "content": self._extract_content(data),
                       "tool_calls": self._extract_tool_calls(data), "usage": data.get("usage") or {}}
                return
            except ProviderError:
                await client.aclose()
                raise
            except httpx.HTTPError as e:
                await client.aclose()
                raise ProviderError(f"Network error: {type(e).__name__}: {e}", retryable=True)
        raise ProviderError("All max_tokens caps rejected by AgentRouter")
