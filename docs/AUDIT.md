# m-agent — Technical Audit (Stage 1)

Date: 2026-12-25
Environment inspected: Linux x86_64 sandbox (Debian 13), Python 3.13.18, Node 20.20.2, 2 vCPU, 1.9 GB RAM, 20 GB free.
Target runtime: Android / Termux / ARM64, local browser at http://127.0.0.1.

## Existing project inspection
`~/m-agent` did not exist. No prior codebase, database, configs, or user data were present.
Therefore no destructive migration or data-preserving step was needed; no unrelated Termux project was touched.

| Component | Status | Notes |
|---|---|---|
| Existing architecture | Missing | Greenfield; designed modular FastAPI + React/Vite architecture |
| Frontend | Missing | Built from scratch: monochrome luxury, mobile-first, RTL/Persian |
| Backend | Missing | FastAPI + Pydantic + asyncio + WebSocket |
| Database | Missing | SQLite + SQLAlchemy + idempotent migration engine, 19 entities |
| Provider integration | Missing | Unified OpenAI-compatible adapter with real streaming, tools, test |
| Model management | Missing | Provider/Model separation, discovery, routing, fallback |
| Agent runtime | Missing | Planner/Orchestrator/Executor/Verifier/Recovery + task graph |
| Tool registry | Missing | Declarative registry with permissions, schemas, execution logs |
| MCP | Missing | Real MCP Python SDK (STDIO + Streamable HTTP), dynamic discovery |
| Skills | Missing | skill.md + metadata + scripts, validation, dynamic loading |
| Browser/search | Missing | DDGS/SearXNG + HTTP adapter + optional verified Playwright adapter |
| Terminal | Missing | Isolated subprocess engine with workspace jailing & redaction |
| Memory | Missing | 5 categories, relevance retrieval, conflict detection |
| UI/UX | Missing | Orb + timeline + themes + mobile drawer |
| Security | Missing | Backend-only keys, URL validation, permission engine, secret redaction |
| Termux compatibility | Missing | Isolated venv, no Docker, no global installs, pure-Python first, optional compiled deps |

## Compatibility decisions
- **uvicorn[standard]** avoided on Termux because `uvloop` needs native compilation; plain `uvicorn` works with asyncio.
- **Playwright/Chromium** cannot be assumed on Android/Termux: adapter is capability-probed at runtime; HTTP extraction adapter is always available and reported honestly as HTTP extraction (not interactive automation).
- **python-docx, openpyxl, reportlab, ddgs, mcp** are pure Python / pure wheels and compatible with Termux ARM64.
- **Ports** are configurable (`M_AGENT_PORT`, default 8765) and bound to `127.0.0.1` only.

## Risks & mitigations
- Android may kill background processes → persisted task state + resume/recovery, no false promise of uninterrupted background execution.
- Untrusted web/skill/MCP content → treated strictly as data; permission engine gates destructive actions.
- Provider credential leakage → keys stay server-side, never logged, never sent to the browser, redacted from terminal output.
