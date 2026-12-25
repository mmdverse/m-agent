# Testing & Verification

## Unit + Integration (isolated temp DB & skills dir)
```bash
.venv/bin/pytest -q
```
Covers config/security/redaction, migrations, provider CRUD & key masking, model routing/fallback, agent & tool registries, planner/verifier/recovery, memory/skills, real HTTP provider connection test with a local OpenAI-compatible mock server, terminal jail/permissions, file & document generation, autonomous chat with real tool loop, WebSocket-independent task timeline, and real MCP STDIO connect/discover/call.

## End-to-End (live server + restart)
```bash
./scripts/e2e.sh
```
19 scenarios from spec §24 against the real server started by `scripts/start.sh`, including real DDGS search, page extraction, browser history, Python execution, DOCX/PDF generation, multi-step agent tasks, provider fallback, MCP, Skills, Memory, stop/resume, restart persistence, and live WebSocket token streaming.

Credentials-dependent real third-party provider tests require the user's own API key; they are performed by adding a provider in the UI and clicking **Test Connection**. No unexecuted test is reported as passing.
