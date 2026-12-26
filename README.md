# m-agent — Complete Autonomous AI Workspace

Personal, local-first AI operating environment for **Android / Termux (ARM64)**, accessible from the phone browser at `http://127.0.0.1`.

Built from the FINAL MASTER SPECIFICATION: multi-provider OpenAI-compatible Hub, dynamic multi-agent runtime, real tool registry, MCP, Skills, Web Search, HTTP/Playwright browser adapter, Terminal, Files & document generation, persistent memory, WebSocket live events, monochrome luxury mobile-first UI (Dark/Light/System, Persian RTL + English LTR).

## Quick start (Termux)

```bash
cd ~/m-agent
./scripts/setup.sh       # isolated .venv, deps, DB, frontend build
./scripts/start.sh       # prints local URL (default http://127.0.0.1:8765)
./scripts/status.sh      # status, ports, PID, health
./scripts/doctor.sh      # diagnostics
./scripts/stop.sh        # stops only m-agent
./scripts/restart.sh     # graceful restart
./scripts/update.sh      # safe in-place git pull + conditional setup + restart (never re-clones)
./scripts/backup.sh      # SQLite online backup (private, contains backend-stored keys)
```

Ports are auto-selected from `M_AGENT_PORT` (default 8765) if busy; nothing assumes 3000/8000 is free. No Docker, no remote server, no global Python/Node modification, no unrelated Termux project touched.

## First 60 seconds
1. Open the local URL on your phone browser.
2. **Providers → Add Provider**: fill exactly **4 required fields** — Provider Name, API Base URL, API Key, Model ID (optional Display Name; Advanced is collapsed).
3. **Test Connection** performs a real `/models` check + real chat completion with the configured Model ID. Only a real model response marks it healthy.
4. Add more models under the same provider (or **Fetch Models** if `/models` is exposed), set a default, and chat in **Auto** or manual mode.

API keys never leave the backend: masked in UI, obfuscated at rest, redacted from logs and terminal output.

## Architecture
- **Frontend**: React 18 + Vite + TypeScript + Tailwind + Framer Motion + Lucide (single built bundle served by backend).
- **Backend**: FastAPI + Pydantic + AsyncIO + WebSocket + SQLAlchemy/SQLite (WAL, 20 tables incl. 19 required entities + migration bookkeeping).
- **Runtime**: Planner → Task Graph (parallel/dependent steps) → Orchestrator → Executor → Verifier → Recovery Engine, with persisted Run IDs and step timeline.
- **Integrations**: 15 specialized agents, 61 real tools, DDGS/SearXNG/HTML search, HTTP extraction browser adapter (Playwright capability-probed), isolated subprocess terminal, MCP (STDIO + Streamable HTTP), Skills, 5-category memory, real DOCX/XLSX/PDF/ZIP generation.

## Tests
```bash
.venv/bin/pytest -q                    # 10 unit + integration tests (isolated temp DB)
./scripts/e2e.sh                       # 19 live E2E scenarios + restart/recovery
```

See `docs/` for architecture, Termux notes, API reference, and testing details.

## Universal Tool Calling Engine

هستهٔ م-agent دارای موتور فراخوانی ابزار یکپارچه و مستقل از مدل/Provider در `backend/app/toolcall/` است. ایجنت‌ها تنها `available_tools` و بودجه می‌دهند و `ToolCallRequest` می‌سازند؛ انتخاب روش ارتباطی به‌صورت خودکار با probe واقعی انجام می‌شود: `native_openai` ← `structured_json` ← `text_json` (parser و self-repair برای خروجی نامعتبر). تمام مدل‌ها از طریق `ToolRegistry.execute` مرکزی، با اجرای هم‌زمان چند فراخوانی، زنجیره‌سازی، بازگشت نتیجه و downgrade خودکار اجرا می‌شوند. جزئیات ممیزی و معماری: `docs/UNIVERSAL_TOOL_CALLING.md`. وضعیت هر مدل از `GET /api/tools/capabilities` و تشخیص آنی از `POST /api/tools/detect` دردسترس است.

## Universal Execution Runtime — permissions & target scope

**No clarifying questions.** By default `policy.mode: autonomous`: the runtime executes
directly; the model never asks for permission and never simulates output.
Confirmations (only when `M_AGENT_POLICY_MODE=strict` or for T3) are asked by the **runtime**
in batched per-turn UI cards with `once` / `this session` / `this workspace` choices.

### `runtime.permissions` (T0..T3) — "should it execute?"
`backend/app/runtime/permissions.py` is the single permission gate (`ToolRegistry.execute`
and terminal engine both use it). The T2 list is **closed** — nothing outside it asks:

| Tier | Behaviour | Operations |
|---|---|---|
| T0 | Automatic, no question | Any command in sandbox, package install, create/delete files in workspace, clone, build, tests, scripts, curl/wget/nmap to any target, server on port, kill process, read any path inside container |
| T1 | Execute + UI event, no wait | SSH to preconfigured host, git push to remote, outbound traffic to a new host while `egress=open` |
| T2 | Ask (closed list) | Write outside workspace/mounted path; delete host mounted path; SSH to unconfigured host; force-push/history rewrite; cost-incurring ops (paid API/cloud); denylist `rm -rf /`, `mkfs`, `dd of=/dev/*` |
| T3 | Ask always | Change on the host outside the container |

`policy.mode: autonomous` (default) auto-approves T2; `policy.mode: strict` re-enables the
same gate for the same commands. Grants are saved per session or per workspace
(`data/runtime_approvals.json`). API: `GET /api/runtime/permissions`,
`POST /api/runtime/permissions/mode`, `GET /api/runtime/approvals`,
`POST /api/runtime/approvals/{id}/decide`.

### `workspace.scope` — "where?" (independent module)
`backend/app/workspace/scope.py` never imports `runtime.permissions` and never stops
execution except in opt-in `block` mode. Config: `config/workspace.scope.json` or
`GET/POST /api/workspace/scope`.

```json
{ "in_scope": ["example.com", "192.0.2.0/24"], "mode": "warn" }
```

- `warn` (default): scan always executes; out-of-scope target appends exactly one line at the
  end of output: `out-of-scope: <target>` (no preamble, no question).
- `block`: opt-in — only here stop and ask.
- `off`: no check.
- «سایت من» / "my site" → target auto-added to `in_scope`.

Network default: `egress=open`, no pre-registered targets, DNS UDP 53 open, `--network=none`
only when `egress=none`. `nmap` defaults: `-T4`, `-sV`, `--max-rate 1000` for > /24,
`-Pn` when ICMP blocked, `-A`/`-O` only when requested, size warning for /16+.
Container (`docker/Dockerfile.runtime`): root, `--cap-add=NET_RAW`, `--pids-limit>=512`,
all required CLI tools preinstalled, `apt-get update` once at build.
Wall clock default `3600s` (per-tool override); long jobs use
`POST /api/runtime/jobs` + `GET /api/runtime/jobs/{id}/stream` reattach.

### Verify
```bash
npm run verify          # unit + integration + real clause-8 acceptance + policy-engine + tsc
npm run verify:soak     # additionally waits 610s on a live slow nmap job
```
Details: `docs/UNIVERSAL_RUNTIME.md`, `DECISIONS.md`, `policy-engine/DECISIONS.md`.
