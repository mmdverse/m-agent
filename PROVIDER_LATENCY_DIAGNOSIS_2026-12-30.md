# 100milionseek provider latency diagnosis (2026-12-30)

**Verdict: the slowness is on the provider's server, not in m-agent.** No API key is stored in
this report. Correct API base URL is `https://100milionseek.top/v1` (the dashboard link
`https://100milionseek.top/dashboard` is the website; root `/models` returns 404 and root
`/chat/completions` returns 405).

## Separate measurements (model `deepseek-v4.1-flash-free`, prompt `Reply with exactly: ok`, `max_tokens=16`)

| Test | Tool | Result |
| --- | --- | --- |
| A. DNS + TCP + TLS 1.3 to host | Python `socket`/`ssl` | DNS 47 ms, TCP 0.7 ms, TLS 22–27 ms (Cloudflare `104.21.29.208`) |
| B. `GET /v1/models` | `httpx` | 84–135 ms, HTTP 200 |
| C. `POST /v1/chat/completions` | `httpx` (independent of app) | **24.2 s, 7.0 s, 6.1 s** |
| D. Same request, completely independent client | `curl` | **26.6 s, 18.1 s, 9.9 s**; `connect 0.003 s`, `appconnect 0.030 s`, `starttransfer = total` |
| E. Our `OpenAICompatibleClient.test_connection()` | app backend | **5.8 s, 3.6 s, 8.0 s** (≈ raw POST, client adds ~0.1 s) |
| F. `stream_chat()` (first chunk = TTFT) | app backend | **36.1 s, 10.7 s, 8.2 s**, whole answer arrives in one burst |

Key facts from the response: `prompt_tokens ≈ 664` for a 7-token user prompt (the provider
injects a large system prompt) and it emits `reasoning_content` before `content: "ok"`.
`curl`'s `starttransfer == total` proves the entire delay is **time to first byte** from their
upstream, not download or client processing.

## Provider's own status endpoint (`GET /api/status`)

```json
"upstream": {
  "name": "openai-compatible", "keys": 1, "capacity": 9999,
  "inflight": 389, "peak_today": 420,
  "retries": 49710, "retried_ok": 4580, "retried_failed": 17312,
  "hedged": 255830
},
"allowance": { "qos_tokens_per_second_per_stream": 50, "session_limit": 5 }
```

One shared upstream key with **389 requests in flight**, 49,710 upstream retries (17,312
failed) and 255,830 hedged requests — a heavily congested shared free tier. That explains
both the 10× slower test and the 6–36 s chat latency; other providers are not affected.

## Client-side hardening applied (does not make their server faster, avoids amplifying it)

- `backend/app/providers/client.py`: `test_connection()` now shares one `httpx.AsyncClient`
  and runs `/models` discovery and the chat probe **concurrently** (`max(a,b)` instead of
  `a+b` + a second TLS handshake); `chat()` and `stream_chat()` no longer retry on
  `httpx.TimeoutException`, so a slow upstream is never charged twice the wait. Unlimited
  call timeouts are preserved (acceptance gate `test_no_artificial_model_call_timeouts`).
- `frontend/src/pages/ProvidersPage.tsx`: the Test button now shows a spinner with elapsed
  seconds and the toast reports measured latency, so a 10–30 s provider test reads as
  "working" rather than frozen.
- `tests/unit/test_provider_client_latency.py`: two new regression tests prove parallel
  discovery+chat and no timeout-retry amplification.

## Verification

- `pytest -q`: **339 passed** (including clause-18 gate and the 2 new tests).
- `frontend`: `tsc -b` clean, `vitest 82/82`, `npm run build` clean.

## Practical advice

Nothing to fix on our side for the raw speed: the shared free upstream is queued. Streaming
still buffers until their upstream responds, so it does not feel faster. If consistent speed
matters, use a paid/less congested endpoint or another model on this provider (e.g.
`jev-1.13-free` routes to `/v1/systemone`) — or simply keep this provider as a fallback
rather than the default model.
