# REST & WebSocket API

Base: `http://127.0.0.1:{port}` (local only). Interactive OpenAPI: `/docs`.

| Group | Endpoints |
|---|---|
| Conversations | `GET/POST /api/conversations`, `GET/PATCH/DELETE /api/conversations/{id}`, `POST /api/conversations/chat` |
| Providers & Models | `GET/POST /api/providers`, `PATCH/DELETE /api/providers/{id}`, `POST /api/providers/{id}/test`, `POST /api/providers/{id}/fetch-models`, `POST /api/providers/{id}/models`, `GET /api/models`, `PATCH/DELETE /api/models/{id}`, `POST /api/models/{id}/test` |
| Agents | `GET/POST /api/agents`, `GET/PATCH/DELETE /api/agents/{id}`, `GET /api/agents/{id}/history` |
| Tasks | `GET /api/tasks`, `GET /api/tasks/{run_id}`, `GET /api/tasks/{run_id}/timeline`, `POST /api/tasks/{run_id}/stop`, `POST /api/tasks/{run_id}/resume` |
| Tools | `GET /api/tools`, `GET /api/tools/executions`, `PATCH /api/tools/{id}`, `POST /api/tools/call` |
| Search | `GET /api/search/backends`, `POST /api/search`, `GET /api/search/extract?url=` |
| Browser | `GET /api/browser/capabilities`, `GET/POST /api/browser/tabs`, `DELETE /api/browser/tabs/{id}`, `POST /api/browser/navigate`, `/back`, `/forward`, `/action` |
| Terminal | `POST /api/terminal/execute`, `GET /api/terminal/processes`, `GET /api/terminal/executions/{id}`, `POST /api/terminal/executions/{id}/cancel` |
| MCP | `GET/POST /api/mcp`, `PATCH/DELETE /api/mcp/{id}`, `POST /api/mcp/{id}/connect`, `/disconnect`, `/call` |
| Skills | `GET/POST /api/skills`, `POST /api/skills/install`, `GET/PATCH/DELETE /api/skills/{id}`, `POST /api/skills/{id}/validate`, `/test`, `/execute`, `GET /api/skills/discover` |
| Memory | `GET/POST /api/memory`, `GET /api/memory/retrieve`, `/summarize`, `PATCH/DELETE /api/memory/{id}` |
| Files & Projects | `GET /api/files`, `/read`, `/write`, `/upload`, `/download`, `/search`, `/rename`, `/copy`, `/move`, `/compress`, `/extract`, `/generate`, `DELETE /api/files`; `GET/POST /api/projects`, `GET/PATCH/DELETE /api/projects/{id}` |
| Settings & System | `GET/PUT /api/settings`, `GET /api/system/health`, `/resources`, `/disk`, `/logs`, `/backup`, `/config`, `POST /api/system/maintenance`, `/migrate`, `GET /api/health` |
| WebSocket | `WS /ws/events[?run_id=…]` — structured traceable events |

All error responses are JSON `{"detail": "..."}` with appropriate 400/403/404/500 status codes.
