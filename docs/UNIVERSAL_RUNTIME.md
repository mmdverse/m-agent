# Universal Execution Runtime (UER)

m-agent's tool execution substrate is **model-independent**: any connected OpenAI-compatible
provider/model can use the same real tools, whether it supports native `tool_calls`, structured
JSON output, or only plain text. Native tool calling is not required, and no provider-specific
simulation is used.

## Architecture (one unified system)

| Layer | File | Role |
| --- | --- | --- |
| Canonical catalog | `backend/app/runtime/manifest.py` | Domains (`terminal_shell`, `filesystem`, `development`, `browser`, `ssh_remote`, `multimodal`), CLI availability, role-scoped `access_tools()`, capability manifest |
| Runtime facade | `backend/app/runtime/executor.py` | `UniversalRuntime`: capabilities, upload visibility, missing-CLI install, preflight guard, real execution over existing engines |
| Single execution guard | `backend/app/tools/registry.py` | Permission + destructive check + `UniversalRuntime.preflight()` + real handler + DB `ToolExecution` logging + `runtime` telemetry events |
| Shell engine | `backend/app/terminal/executor.py` | Real `/bin/bash -lc` in `WORKSPACE_DIR`, streaming `terminal_output`, timeout/cancel, package-manager install, `RLIMIT_*`, optional container isolation |
| Adapter / protocol | `backend/app/toolcall/{adapter,engine,mode,parser,validator}.py` | `NATIVE_OPENAI` → `STRUCTURED_JSON` → `TEXT_JSON` negotiation; canonical tool JSON over prompt when native tools are absent |
| Agent bridge | `backend/app/agent/executor.py`, `planner.py` | Injects universal tool access for each agent's role; heuristic placeholder commands never execute prose as bash |

No parallel tool-calling system exists. The UI (`frontend/src/components/Timeline.tsx`) displays
running/completed/failed tool status, exact command/operation and real output/errors.

## Capabilities

- **Terminal & shell**: `terminal_execute`, `python_execute`, `node_execute`, `run_script`,
  `install_local_dependency`, auto-install of missing CLI tools (`nmap`, `gh`, `ffmpeg`, ...)
  via `apt-get`/`pkg`/`apk`/`dnf`/`yum`/`brew`/`pip3`/`npm`, process list/stop, streaming output,
  exit codes, timeouts.
- **Filesystem**: read/create/edit/delete/list/search/copy/compress/extract; uploaded files under
  `uploads/` are directly visible; path traversal and archive traversal are blocked.
- **Development**: `git_clone`, dependency install, source inspection/editing, running tests/builds,
  Git commit, repo deploy helpers in `app/infra/`.
- **Browser**: HTTP navigation/extraction and Playwright browser automation when installed.
- **SSH & remote**: controlled `ssh_exec`, file transfer and deploy helpers with secrets redaction.
- **Multimodal**: real image/document/media analysis; declared vision models receive inline image data.

## Model-independent protocol

Models without native `tool_calls` are detected once per model (`tool_call_probed_at` in DB) and
receive a compact canonical tool catalog in the **latest user message** (not the system prompt),
so instruction-following models obey it:

```json
{"tool_calls":[{"name":"terminal_execute","arguments":{"command":"python3 -c 'print(42)'"}}]}
```

Real tool output is appended as `Canonical tool results` (or native `role: tool` messages) and the
model must continue with another tool call or a final `{"answer":"..."}` — there is no fake success
or simulated output. Plain answers that are not tool JSON are accepted immediately without repair loops.

## Security & control

- Workspace jail: commands run in `config.WORKSPACE_DIR`; paths outside are rejected.
- Destructive/irreversible commands and sensitive operations require explicit authorization
  (`authorized_destructive`), otherwise `denied`.
- CPU/RAM/size/time limits: `RLIMIT_CPU`, `RLIMIT_FSIZE`, optional `RLIMIT_AS`, per-call timeout
  (1–600s), process-group kill on cancel.
- Container isolation (optional, when `docker`/`podman` exists): `RUNTIME_CONTAINER=1`,
  `RUNTIME_IMAGE`, `RUNTIME_NETWORK=none`, `RUNTIME_CPU`, `RUNTIME_MEMORY`, `RUNTIME_PIDS`, etc.
- Secrets are sanitized in arguments and redacted from outputs/events.

### Environment flags (`backend/app/core/config.py`)

| Flag | Default | Meaning |
| --- | --- | --- |
All flags are prefixed `M_AGENT_` in the environment (Python attributes in `app.core.config` drop the prefix).

| Environment flag | Default | Meaning |
| --- | --- | --- |
| `M_AGENT_RUNTIME_CONTAINER` | `false` | Prefer container-first execution (uses `docker` or `podman` when present) |
| `M_AGENT_RUNTIME_CONTAINER_IMAGE` | `python:3.12-slim` | Image for container execution |
| `M_AGENT_RUNTIME_CONTAINER_NETWORK` | `false` | Container network enabled (`false` → `--network=none`) |
| `M_AGENT_RUNTIME_MAX_CPU_SECONDS` | `300` | POSIX `RLIMIT_CPU` seconds |
| `M_AGENT_RUNTIME_MAX_MEMORY_MB` | `1024` | POSIX `RLIMIT_AS` / container memory MB |
| `M_AGENT_RUNTIME_MAX_FILE_MB` | `2048` | POSIX `RLIMIT_FSIZE` MB |
| `M_AGENT_RUNTIME_LIMIT_MEMORY` | `true` | Enable address-space memory cap |
| `M_AGENT_RUNTIME_INSTALL_TIMEOUT` | `420` | Max seconds for CLI package install |
| `M_AGENT_RUNTIME_AUTO_INSTALL` | `true` | Allow missing-CLI auto-install via the device package manager |

## API & UI

- `GET /api/system/runtime`: live capability manifest, domain tool IDs, CLI availability,
  isolation report, recent uploaded files.
- `POST /api/system/runtime/install` `{"tool":"nmap"}`: permission-checked real installation.
- Chat timeline: tool status badge, exact command/operation, real output/error details.

## Setup & usage

1. Install dependencies: `./scripts/install.sh` (or `pip install -r backend/requirements.txt`).
2. Optional: install `docker`/`podman` and set `RUNTIME_CONTAINER=1` for container isolation.
3. Start: `./scripts/start.sh` or `uvicorn app.api.app:app --app-dir backend --host 0.0.0.0 --port 8765`.
4. Add any OpenAI-compatible provider in the UI (Auto OFF + a pinned model is supported).
5. Ask naturally in chat: extract an uploaded ZIP, clone/run/fix a repo, install Nmap and run an
   authorized scan, SSH deploy, or write/run/analyze a Python script.
6. Inspect `GET /api/system/runtime` and chat timeline for real commands, status and output.

## Verification

- `pytest -q tests/unit/ tests/integration/test_api.py` (63 tests)
- `tests/unit/test_universal_runtime.py`: real shell/streaming, ZIP extract, Python script,
  timeouts/exit codes/destructive guard, install builder, non-tool-calling model loop.
- Practical live-backend tests verified real ZIP extraction, real Python execution with output
  fed back to a model with **no native tool calling**, real Playwright browser navigation,
  clicking links, real form submission (`https://httpbin.org/forms/post` → `/post`), tabs,
  back/forward and screenshots, plus honest reporting when `nmap` auto-install is blocked by
  missing package-manager permissions (`exit 100: Permission denied`) — no simulated success.
