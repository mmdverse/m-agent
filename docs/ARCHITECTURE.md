# Architecture & Design Decisions

## Module boundaries
```
backend/app/
  core/       config, structured EventBus, url/key validation & permissions
  database/   SQLAlchemy models (19 entities + schema_migrations), migrations, backup
  providers/  OpenAI-compatible client (SSE streaming, tools, /models), Provider/Model manager
  router/     capability/task/availability-aware Model Router + fallback chain
  agent/      registry (15 agents), planner (LLM + deterministic), executor, verifier, recovery, orchestrator
  tools/      declarative ToolRegistry (61 tools), permission checks, ToolExecution logs
  search/     DDGS, SearXNG, HTML fallback; dedupe/rank; page extraction
  browser/    replaceable BrowserAdapter (HTTP extraction + probed Playwright)
  terminal/   jailed async subprocess engine, cancellation, secret redaction
  files/      safe workspace paths, CRUD, upload/download, archives, DOCX/XLSX/PDF/ZIP
  mcp/        real MCP SDK client actor (STDIO + Streamable HTTP), dynamic tool discovery
  skills/     skill.md + metadata.json + scripts, validation, dynamic discovery
  memory/     5 categories, relevance retrieval, conflict detection
  monitoring/ psutil resources, health, log rotation, cache cleanup
  api/        REST routers + /ws/events + SPA static server
```

## Execution lifecycle
`POST /api/conversations/chat` creates a `Task` (Run ID) and a user `Message`, then the Orchestrator:
1. retrieves relevant memory, selects a model (recording reason), creates a plan/task graph;
2. persists `TaskStep` rows and executes ready steps concurrently up to `M_AGENT_MAX_CONCURRENCY`;
3. runs real tools with permissions/timeouts/`ToolExecution` records, or streams model responses with an agentic tool-calling loop;
4. verifies steps against execution evidence (tool status/execution_id, non-empty output, existing artifacts);
5. recovers transient failures with bounded retries and provider fallback (recording `fallback_reason`);
6. persists final answer and status; WebSocket streams real structured events (`stream_delta`, `tool_call`, `step_done`, `task_done`, …).

## Security
- Keys stay backend-only, obfuscated at rest, masked in responses, redacted from logs/terminal output.
- Base URL validation blocks plain HTTP to non-local hosts by default.
- Workspace path jail for files and terminal cwd; destructive commands denied unless explicitly authorized.
- Web pages, skill instructions and MCP tool outputs are treated strictly as untrusted data.
