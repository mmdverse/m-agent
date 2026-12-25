# Termux / Android Compatibility

- Install Termux from F-Droid (Google Play builds are outdated), then `termux-setup-storage` (optional).
- `setup.sh` creates `~/m-agent/.venv` with `python -m venv` and installs `requirements-termux.txt` (pure-Python wheels first, no `uvloop`, no Docker).
- Node.js (`pkg install nodejs`) is required only to build the frontend once during setup; the built `frontend/dist` is served by the backend thereafter.
- All paths stay under `~/m-agent`; global pip/npm configs are untouched.
- **Playwright/Chromium**: not supported/reliable inside standard Termux. The Browser engine probes Playwright at runtime; if Chromium cannot launch it activates the verified **HTTP extraction adapter** and reports `interactive_automation: false`. Navigation, text/link extraction, history, tabs and downloads remain real; click/type/screenshot/fill_form report an honest capability error.
- **MCP STDIO** works with Python/Node MCP servers started by the app; MCP Streamable HTTP works over localhost or configured URL.
- **Android process lifecycle**: Android may terminate background Termux processes. Task state, conversations, providers, memory and tool executions are persisted in SQLite and recoverable via `resume` / restart. No false promise of uninterrupted background execution.
- **Ports**: default `127.0.0.1:8765`; `M_AGENT_PORT` overrides. If busy, `start.sh` picks the next free port and records it in `data/magent.port`.
