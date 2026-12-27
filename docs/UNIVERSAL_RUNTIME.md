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

## Security, permissions & target scope

Two **independent** modules (no cross-imports; failure of one never breaks the other):

- `backend/app/runtime/permissions.py` — T0..T3 matrix, the single runtime gate for
  "should this operation execute?". Confirmations are asked by the runtime (batched per turn
  with `once` / `this session` / `this workspace`), never by the model in text.
  Default `policy.mode: autonomous` (no questions; T0..T2 execute; T3 asks).
  `policy.mode: strict` re-enables the gate for the same commands.
  The T2 list is closed: write outside workspace/mount, delete host mounted path,
  SSH to unconfigured host, force-push/history rewrite, cost-incurring ops,
  denylist (`rm -rf /`, `mkfs`, `dd of=/dev/*`).
- `backend/app/workspace/scope.py` — target list (`where?`), default
  `{"in_scope": ["example.com", "192.0.2.0/24"], "mode": "warn"}`.
  `warn` always executes and appends a single final line `out-of-scope: <target>`;
  `block` (opt-in) stops and asks; `off` disables checks. «سایت من» auto-adds target.

Network default `egress=open` (no pre-registered destinations; DNS UDP 53 open).
`--network=none` only when `egress=none`. Allowlist is opt-in for sensitive workspaces.

Container (`docker/Dockerfile.runtime`): root inside container (no sudo prompts),
`--cap-add=NET_RAW` (optional `NET_ADMIN`), `--pids-limit>=512`, workspace-only mount,
preinstalled `nmap, netcat, dnsutils, curl, wget, git, gh, jq, unzip, zip, tar, ripgrep,
python3+pip, node+npm, build-essential, iproute2, openssh-client`, and `apt-get update`
once at build. If `-sS` fails for lack of `NET_RAW`, runtime automatically retries with
`-sT` and records the reason in output.

Wall clock default `3600s`, per-tool override (never clamped to 600s); long commands run as
background jobs with streaming reattach so a UI disconnect never kills them.

### Environment flags (`backend/app/core/config.py`, all prefixed `M_AGENT_`)

| Flag | Default | Meaning |
| --- | --- | --- |
| `M_AGENT_POLICY_MODE` | `autonomous` | `autonomous` or `strict` (gate exists, off by default) |
| `M_AGENT_RUNTIME_EGRESS` | `open` | `open`, `allowlist`, or `none` |
| `M_AGENT_RUNTIME_EGRESS_ALLOWLIST` | empty | Opt-in host list for sensitive workspaces |
| `M_AGENT_WORKSPACE_SCOPE` | `config/workspace.scope.json` | Target scope file |
| `M_AGENT_MAX_WALL_CLOCK_S` | `3600` | Default wall-clock limit |
| `M_AGENT_RUNTIME_AUTO_BACKGROUND_S` | `60` | Long commands become reattachable jobs |
| `M_AGENT_RUNTIME_CONTAINER` | `false` | Prefer Docker/Podman container execution |
| `M_AGENT_RUNTIME_CONTAINER_IMAGE` | `m-agent-runtime:latest` | Image built from `docker/Dockerfile.runtime` |
| `M_AGENT_RUNTIME_CONTAINER_USER` | `root` | Root inside container (no sudo prompts) |
| `M_AGENT_RUNTIME_CONTAINER_CAP_NET_RAW` | `true` | SYN scan capability |
| `M_AGENT_RUNTIME_CONTAINER_CAP_NET_ADMIN` | `false` | Optional extra capability |
| `M_AGENT_RUNTIME_CONTAINER_PIDS_LIMIT` | `512` | PID cap (minimum 512) |
| `M_AGENT_RUNTIME_CONTAINER_NETWORK` | `false` | `true` inside container only when egress is open |
| `M_AGENT_RUNTIME_MAX_CPU_SECONDS` / `MAX_MEMORY_MB` / `MAX_FILE_MB` | `3700` / `2048` / `4096` | POSIX rlimits and container caps |
| `M_AGENT_RUNTIME_AUTO_INSTALL` / `INSTALL_TIMEOUT` / `APT_LIST_TTL_H` | `true` / `900` / `24` | T0 package install with cached apt lists |

## API & UI

- `GET /api/system/runtime`: live capability manifest, domain tool IDs, CLI availability,
  isolation report, recent uploaded files.
- `POST /api/system/runtime/install` `{"tool":"nmap"}`: T0 real installation.
- `GET/POST /api/runtime/permissions`, `/api/runtime/approvals`, `/api/runtime/scope`,
  `POST/GET /api/runtime/jobs`, `GET /api/runtime/jobs/{id}/stream`: runtime policy, scope
  and reattachable background jobs.
- Chat timeline: tool status badge, exact command/operation, real output/error details.

## Setup & usage

1. Install dependencies: `./scripts/install.sh` (or `pip install -r backend/requirements.txt`).
2. Optional: install `docker`/`podman` and set `M_AGENT_RUNTIME_CONTAINER=true` for container isolation.
3. Start: `./scripts/start.sh` or `uvicorn app.api.app:app --app-dir backend --host 0.0.0.0 --port 8765`.
4. Add any OpenAI-compatible provider in the UI (Auto OFF + a pinned model is supported).
5. Ask naturally in chat: extract an uploaded ZIP, clone/run/fix a repo, install Nmap and run an
   authorized scan, SSH deploy, or write/run/analyze a Python script.
6. Inspect `GET /api/system/runtime` and chat timeline for real commands, status and output.

## Verification

- `npm run verify` (unit + integration + real clause-8 acceptance + policy-engine + tsc)
- `tests/unit/test_universal_runtime.py`: real shell/streaming, ZIP extract, Python script,
  timeouts/exit codes/destructive guard, install builder, non-tool-calling model loop.
- Practical live-backend tests verified real ZIP extraction, real Python execution with output
  fed back to a model with **no native tool calling**, real Playwright browser navigation,
  clicking links, real form submission (`https://httpbin.org/forms/post` → `/post`), tabs,
  back/forward and screenshots, and rootless real `nmap` package installation — no simulated success.

## Guaranteed Execution Layer — 18-clause governing contract

The Persian prompt «پرامپت نهایی — لایه‌ی اجرای تضمین‌شده در m-agent» governs all conflicts
with earlier specs. Full decisions table: `DECISIONS.md`.

- **Three independent modules**: `app.runtime.permissions` (T0..T3 — whether it runs),
  `app.workspace.scope` (where — never stops execution in `warn`), and
  `app.runtime.decision_defaults` (what/with which parameters).
- **Compiled request** (`app/runtime/request_compiler.py`):
  `{intent, artifact_type, constraints[], done_criteria[], defaults_applied[]}` with the closed
  9-type enum; clause-10 Persian execution directive is appended LAST before every model turn.
- **Deterministic paths** (`app/runtime/deterministic.py`): runtime executes install, clone,
  build, tests, scripts, format, move/copy, curl/wget/nmap directly without the model.
  Executor output starts with `Executing:` or a constrained `{tool, args}` tool-call token.
- **Scope metadata**: one `out-of-scope: <target>` line in `metadata.scope_notes`, rendered by
  the UI (`data-testid="scope-notes"`), never inside model text. Empty `in_scope` == `off`.
- **Failure recovery** (`app/runtime/recovery.py`): 9 distinct classes, class→strategy map,
  hard attempt cap, cheap deterministic artifact verifier; reluctance/paralysis broken by
  mechanism, incapacity bypassed via real research/model escalation.
- **Metrics → router** (`app/runtime/metrics.py`): per-(model × artifact_type)
  `askRate/refusalRate/stubRate/formatViolationRate` drive `_capability_score`.
- **New APIs**: `GET /api/runtime/decision-defaults`, `POST /api/runtime/request/compile`,
  `GET /api/runtime/metrics`.
- **§17 probes**: `tests/acceptance/test_guaranteed_execution.py` (5 probes per artifact_type,
  asking-fixture recovery, «؟» = failure) is included in `npm run verify`.
