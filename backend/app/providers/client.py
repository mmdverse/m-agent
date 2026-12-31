"""Real OpenAI-compatible HTTP client: chat, streaming, tool calling, discovery, testing."""
from __future__ import annotations
import asyncio, json, threading, time
from typing import Any, AsyncIterator
import httpx

from app.core.config import redact_secrets

# --- Connection pool (A1') -------------------------------------------------
# Like keeping a friend's phone number and leaving the line open, instead of
# looking up their house and ringing the doorbell for every single sentence.
# One long-lived httpx.AsyncClient per (base_url, api_key), reused across all
# requests; TLS handshakes happen once per connection, not once per call.
# The pool is per event loop: TestClient/uvicorn run different loops, and an
# httpx client must not hop loops. A dead loop's client is simply dropped.
_POOLS: dict[tuple[str, str], tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}
_POOL_LOCK = threading.Lock()

# --- Liveness timeouts (A1'') ----------------------------------------------
# connect: only the moment of dialing. User decision: 30s — some providers sit
# behind slow proxies/Tor exits where the handshake itself is genuinely slow,
# and dialing is NOT productivity, so it must never be the thing that kills a
# working call.
CONNECT_TIMEOUT_S = 30.0
# stream read: the MAXIMUM GAP BETWEEN TWO CHUNKS, not a total-duration cap.
# A half-hour answer that keeps streaming tokens is never interrupted; only
# absolute silence (no byte for 90s) is treated as a dead stream.
STREAM_IDLE_TIMEOUT_S = 90.0


def _get_pool(base_url: str, api_key: str, timeout: httpx.Timeout) -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    key = (base_url, api_key)
    entry = _POOLS.get(key)
    if entry is not None and entry[0] is loop and not entry[1].is_closed:
        return entry[1]
    client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)
    with _POOL_LOCK:
        _POOLS[key] = (loop, client)
    return client


async def close_pools() -> None:
    """Close every pooled connection (used on graceful shutdown)."""
    with _POOL_LOCK:
        entries = list(_POOLS.values())
        _POOLS.clear()
    for _loop, client in entries:
        try:
            await client.aclose()
        except Exception:
            pass


class ProviderError(Exception):
    def __init__(self, message: str, status_code: int | None = None, retryable: bool = False):
        super().__init__(redact_secrets(message))
        self.status_code = status_code
        self.retryable = retryable or (status_code in {408, 429, 500, 502, 503, 504} if status_code else False)


class OpenAICompatibleClient:
    def __init__(self, base_url: str, api_key: str, *, advanced: dict | None = None, timeout: int | None = None):
        adv = advanced or {}
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        # Set by manager.get_client; lets the client self-report quota exhaustion to
        # the provider ledger so the router routes around a closed shop.
        self.provider_id = ""
        self.path = adv.get("custom_api_path") or "/chat/completions"
        if not self.path.startswith("/"):
            self.path = "/" + self.path
        _t = adv.get("timeout", timeout)
        self.timeout = float(_t) if _t and float(_t) > 0 else None  # None = unlimited
        # Liveness philosophy: the ONLY hard timeout is the dial (connect). A read
        # timeout on a NON-STREAMING call would cap the model's total thinking time,
        # which contradicts "the system should grow, not be moderated" — so it stays
        # None unless the user explicitly set one. Streaming uses an IDLE timeout:
        # the max silence between two chunks, never a cap on the whole answer.
        self.connect_timeout = float(adv.get("connect_timeout", 0) or 0) or CONNECT_TIMEOUT_S
        self.stream_idle_timeout = float(adv.get("stream_idle_timeout", 0) or 0) or STREAM_IDLE_TIMEOUT_S
        self._nonstream_timeout = httpx.Timeout(connect=self.connect_timeout, read=self.timeout,
                                                write=None, pool=None)
        self._stream_timeout = httpx.Timeout(connect=self.connect_timeout, read=self.stream_idle_timeout,
                                             write=None, pool=None)
        self.retries = max(0, min(3, int(adv.get("retry_count", 1))))
        self.headers = {"Content-Type": "application/json"}
        if api_key:
            self.headers["Authorization"] = f"Bearer {api_key}"
        custom_headers = adv.get("custom_headers")
        if isinstance(custom_headers, dict):
            for k, v in custom_headers.items():
                if str(k).lower() not in {"authorization", "host", "content-length"}:
                    self.headers[str(k)] = str(v)
        compat = adv.get("compatibility") or {}
        self.extra_body = compat.get("extra_body") if isinstance(compat, dict) else None

    def _client(self) -> httpx.AsyncClient:
        """Long-lived pooled client (never closed by callers; shared per URL+key)."""
        return _get_pool(self.base_url, self.api_key, self._nonstream_timeout)

    @staticmethod
    def _err(resp: httpx.Response) -> ProviderError:
        detail = ""
        try:
            body = resp.json()
            detail = str(body.get("error", {}).get("message") if isinstance(body.get("error"), dict) else body.get("error") or body.get("message") or "")
        except Exception:
            detail = resp.text[:400]
        status = resp.status_code
        msg = f"HTTP {status}: {detail or resp.reason_phrase}" if detail or status else "Network failure"
        from app.providers.errors import classify_http_error
        special = classify_http_error(status, detail)
        if special is not None:
            return special(msg)
        return ProviderError(msg, status_code=status or None, retryable=status in {408, 429, 500, 502, 503, 504})

    def _body(self, model_id, messages, *, tools, temperature, max_tokens, stream, extra):
        body: dict[str, Any] = {"model": model_id, "messages": messages, "stream": stream}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if temperature is not None:
            body["temperature"] = temperature
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if self.extra_body and isinstance(self.extra_body, dict):
            body.update(self.extra_body)
        if extra:
            body.update(extra)
        return body

    async def chat(self, model_id: str, messages: list[dict], *, tools: list[dict] | None = None,
                   temperature: float | None = None, max_tokens: int | None = None,
                   stream: bool = False, extra: dict | None = None,
                   _client: httpx.AsyncClient | None = None) -> Any:
        """Non-streaming chat completion with real retries and HTTP error handling."""
        url = self.base_url + self.path
        body = self._body(model_id, messages, tools=tools, temperature=temperature,
                          max_tokens=max_tokens, stream=False, extra=extra)
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                if _client is not None:
                    resp = await _client.post(url, headers=self.headers, json=body)
                else:
                    resp = await self._client().post(url, headers=self.headers, json=body)
                if resp.status_code >= 400:
                    raise self._err(resp)
                data = resp.json()
                self._note_success()
                return {"content": self._extract_content(data), "tool_calls": self._extract_tool_calls(data),
                        "usage": data.get("usage") or {}, "model": data.get("model", model_id), "raw": data}
            except ProviderError as e:
                self._note_limit(e)
                last_exc = e
                if not e.retryable or attempt == self.retries:
                    raise
                await __import__("asyncio").sleep(0.4 * (attempt + 1))
            except httpx.HTTPError as e:
                # A timeout means the upstream is slow, not transiently broken: retrying
                # would just double the wait for the user on an already congested provider.
                err = ProviderError(f"Network error: {type(e).__name__}: {e}",
                                    retryable=not isinstance(e, httpx.TimeoutException))
                last_exc = err
                if not err.retryable or attempt == self.retries:
                    raise err
                await asyncio.sleep(0.4 * (attempt + 1))
        raise last_exc or ProviderError("Unknown provider failure")

    async def stream_chat(self, model_id: str, messages: list[dict], *, tools: list[dict] | None = None,
                          temperature: float | None = None, max_tokens: int | None = None,
                          extra: dict | None = None) -> AsyncIterator[dict]:
        """True SSE streaming: the HTTP client stays open for the generator's lifetime."""
        url = self.base_url + self.path
        body = self._body(model_id, messages, tools=tools, temperature=temperature,
                          max_tokens=max_tokens, stream=True, extra=extra)
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            client = self._client()
            try:
                # stream=True on the REQUEST: the body is consumed incrementally, so the
                # first token is emitted the moment it arrives. A plain `client.post`
                # downloads the entire SSE body before returning, which turned "streaming"
                # into one big dump at the end and left nothing to preserve on cancel.
                # The read timeout here is an IDLE guard: max gap between two chunks —
                # a long answer that keeps streaming is never cut off.
                resp = await client.send(client.build_request(
                    "POST", url, headers=self.headers, json=body,
                    timeout=self._stream_timeout), stream=True)
                if resp.status_code >= 400:
                    await resp.aread()  # error bodies need the content for the message
                    err = self._err(resp)
                    await resp.aclose()
                    if err.retryable and attempt < self.retries:
                        last_exc = err
                        await __import__("asyncio").sleep(0.4 * (attempt + 1))
                        continue
                    raise err
                if "text/event-stream" in resp.headers.get("content-type", "").lower():
                    async for chunk in self._stream_from_response(client, resp):
                        yield chunk
                    self._note_success()
                    return
                # Provider ignored streaming flag: emit its full response as one chunk
                await resp.aread()
                data = resp.json()
                await resp.aclose()
                self._note_success()
                yield {"type": "delta", "content": self._extract_content(data),
                       "tool_calls": self._extract_tool_calls(data), "usage": data.get("usage") or {}}
                return
            except ProviderError as e:
                self._note_limit(e)
                last_exc = e
                if not e.retryable or attempt == self.retries:
                    raise
                await __import__("asyncio").sleep(0.4 * (attempt + 1))
            except httpx.HTTPError as e:
                last_exc = ProviderError(f"Network error: {type(e).__name__}: {e}", retryable=True)
                if attempt == self.retries:
                    raise last_exc
                await __import__("asyncio").sleep(0.4 * (attempt + 1))
        raise last_exc or ProviderError("Unknown provider failure")

    def _note_limit(self, e: ProviderError) -> None:
        """A quota/credit/plan exhaustion is recorded once, centrally."""
        from app.providers.errors import ProviderLimitError
        from app.providers import limits
        if isinstance(e, ProviderLimitError):
            limits.mark_limited(self.provider_id, str(e))

    def _note_success(self) -> None:
        from app.providers import limits
        try:
            if self.provider_id:
                limits.clear(self.provider_id)
        except Exception as e:
            from app.monitoring.swallowed import note as _note
            _note("provider_client.clear_limit", e)

    @staticmethod
    def _strip_think_tags(text: str) -> str:
        """Remove <think>...</think> reasoning blocks from final user-visible content."""
        import re
        return re.sub(r"<think>[\s\S]*?(?:</think>|$)", "", text or "").strip()

    @staticmethod
    def _split_reasoning_delta(delta: dict, in_think: bool) -> tuple[str, str, bool]:
        """Extract (reasoning_text, visible_text, next_in_think) from an SSE delta.

        Supports OpenAI-style reasoning_content/reasoning/thinking fields used by
        DeepSeek, Qwen, Venice, OpenRouter, etc., plus inline <think> blocks.
        """
        reasoning = ""
        for key in ("reasoning_content", "reasoning", "thinking", "thoughts"):
            val = delta.get(key)
            if isinstance(val, str) and val:
                reasoning += val
        text = delta.get("content") or ""
        if not isinstance(text, str):
            text = ""
        visible = ""
        if in_think or "<think>" in text:
            # Handle <think> tags split across multiple deltas as well as inline blocks.
            buf = text
            while buf:
                if in_think:
                    end = buf.find("</think>")
                    if end == -1:
                        reasoning += buf
                        buf = ""
                    else:
                        reasoning += buf[:end]
                        buf = buf[end + len("</think>"):]
                        in_think = False
                else:
                    start = buf.find("<think>")
                    if start == -1:
                        visible += buf
                        buf = ""
                    else:
                        visible += buf[:start]
                        buf = buf[start + len("<think>"):]
                        in_think = True
        elif "</think>" in text:
            # Closing tag without an opening tag in this stream: ignore tag, show remainder.
            visible += text.replace("</think>", "")
        else:
            visible += text
        return reasoning, visible, in_think

    async def _stream_from_response(self, client: httpx.AsyncClient, resp: httpx.Response,
                                    *, close_client: bool = False) -> AsyncIterator[dict]:
        tool_acc: dict[int, dict] = {}
        in_think = False
        try:
            async for line in resp.aiter_lines():
                if not line.strip() or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    if chunk.get("usage"):
                        yield {"type": "usage", "usage": chunk["usage"]}
                    continue
                delta = choices[0].get("delta") or {}
                reason_text, visible_text, in_think = self._split_reasoning_delta(delta, in_think)
                if reason_text:
                    yield {"type": "reasoning", "content": reason_text}
                if visible_text:
                    yield {"type": "delta", "content": visible_text}
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    entry = tool_acc.setdefault(idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    if tc.get("id"):
                        entry["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        entry["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        entry["function"]["arguments"] += fn["arguments"]
                if choices[0].get("finish_reason") == "tool_calls" and tool_acc:
                    yield {"type": "tool_calls", "tool_calls": [tool_acc[k] for k in sorted(tool_acc)]}
                if chunk.get("usage"):
                    yield {"type": "usage", "usage": chunk["usage"]}
        finally:
            # Only release the RESPONSE back to the pool; the pooled client stays
            # open for the next request (no repeated TLS handshakes). Subclasses
            # with their own per-request client (AgentRouter WAF guard) ask for
            # it to be closed explicitly.
            await resp.aclose()
            if close_client:
                await client.aclose()

    @staticmethod
    def _extract_content(data: dict) -> str:
        choices = data.get("choices") or []
        if not choices:
            return ""
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, str):
            return OpenAICompatibleClient._strip_think_tags(content)
        if isinstance(content, list):
            return OpenAICompatibleClient._strip_think_tags("".join(part.get("text", "") for part in content if isinstance(part, dict)))
        return ""

    @staticmethod
    def _extract_tool_calls(data: dict) -> list[dict]:
        choices = data.get("choices") or []
        if not choices:
            return []
        return (choices[0].get("message") or {}).get("tool_calls") or []

    async def list_models(self, _client: httpx.AsyncClient | None = None) -> tuple[bool, list[str], str]:
        """GET /models discovery. Returns (supported, model_ids, error_message)."""
        url = self.base_url + "/models"
        try:
            if _client is not None:
                resp = await _client.get(url, headers=self.headers)
            else:
                resp = await self._client().get(url, headers=self.headers)
            if resp.status_code == 404:
                return False, [], "Provider does not expose /models; manual Model ID entry is available"
            if resp.status_code >= 400:
                err = self._err(resp)
                return False, [], str(err)
            data = resp.json()
            items = data.get("data") if isinstance(data, dict) else data
            if not isinstance(items, list):
                return False, [], "Unexpected /models response format"
            ids = [str(m.get("id")) for m in items if isinstance(m, dict) and m.get("id")]
            return True, ids, ""
        except httpx.HTTPError as e:
            return False, [], f"Model discovery failed: {type(e).__name__}: {e}"

    async def _test_chat(self, client: httpx.AsyncClient, model_id: str) -> Any:
        return await self.chat(model_id, [{"role": "user", "content": "Reply with exactly: ok"}],
                               max_tokens=16, temperature=0, stream=False, _client=client)

    async def test_connection(self, model_id: str) -> dict:
        """Real test: reachability + auth + model availability + actual model response."""
        t0 = time.perf_counter()
        result = {"reachable": False, "authenticated": False, "model_available": False,
                  "model_responded": False, "latency_ms": 0.0, "models_discovery": False,
                  "discovered_models": [], "error": "", "sample": ""}
        # One pooled connection and two concurrent requests: on slow providers the test
        # costs max(models, chat) instead of models + chat + a second handshake.
        client = self._client()
        (discovery_ok, discovered, discovery_err), reply_or_err = await asyncio.gather(
            self.list_models(_client=client),
            self._test_chat(client, model_id),
            return_exceptions=True,
        )
        result["models_discovery"] = discovery_ok
        result["discovered_models"] = discovered[:100]
        result["reachable"] = discovery_ok or ("404" not in discovery_err and bool(discovery_err) and "Network error" not in discovery_err and "ConnectError" not in discovery_err)
        if discovery_ok:
            result["authenticated"] = True
            result["model_available"] = (not discovered) or (model_id in discovered)
            if discovered and model_id not in discovered:
                result["error"] = f"Model '{model_id}' was not found in provider's /models list"
        try:
            reply = reply_or_err
            if isinstance(reply, BaseException):
                raise reply
            content = (reply.get("content") or "").strip()
            result["model_responded"] = True
            result["authenticated"] = True
            result["model_available"] = True
            result["reachable"] = True
            result["sample"] = content[:200]
            if discovery_err and not discovery_ok:
                result["error"] = f"/models unavailable ({discovery_err}), but model responded successfully"
            else:
                result["error"] = ""
        except ProviderError as e:
            result["error"] = str(e)
            if e.status_code in {401, 403}:
                result["authenticated"] = False
            elif e.status_code == 404:
                result["model_available"] = False
        except Exception as e:
            result["error"] = redact_secrets(f"{type(e).__name__}: {e}")
        result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        result["healthy"] = bool(result["model_responded"] and result["reachable"])
        return result
