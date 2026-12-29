# M-AGENT — SELF-REPAIR

### Design + phase-1 implementation record

| | |
|---|---|
| Status | Phases 1–2 **shipped and measured**; phase 3 (proactive) specified below |
| Code | `nextgen/repair.py`, `nextgen/repair_runner.py`, `nextgen/repair_model.py`, `nextgen/selfrestart.py`, `nextgen/repair_turn.py`, `scripts/supervise.sh` |
| Tests | `test_repair.py` (29), `test_repair_phase2.py` (19), `test_repair_api.py` (3), `test_repair_turn_api.py` (4), eval scenarios `F1`+`F2` |

---

## 1. What was asked

A turn fails in the middle — the clone worked, then a tool broke, a module was missing, a
task died. The user then says *"fix it"* and the agent must:

1. understand the failure from what really happened;
2. repair whatever needs repairing — **including m-agent's own source**, not just files
   inside the workspace sandbox;
3. then **continue the original task** that was interrupted;
4. all of it **automatically**, without a "self-repair" button or an approval dialog.

Decisions taken for this build: **(1) automatic execution**, **(2) scope = the whole
m-agent project**, **(3) trigger = the conversation**, no dedicated UI button.

## 2. The one hard truth about self-modification

Editing a running Python process does not change its behaviour: modules are already
imported, bytecode is cached, and `importlib.reload` on a live FastAPI app with open
WebSockets and in-flight tasks corrupts state. Frontend edits need a `vite build`
(≈10 s warm, ~3 min cold) before anything changes on screen.

So self-repair is designed around **safe restart + resumable state**, not hot patching:

```
persist(run, plan, segments)  →  write resume marker  →  spawn detached restart
      →  boot recovery reads the marker  →  resume the failed step  →  notify the chat
```

The pieces for this already exist and are tested (persisted plans with revisions,
`nextgen/boot.py` recovery, idempotent side effects, `scripts/restart.sh` with pid/port
files). Phase 3 wires repair into that loop.

## 3. Core loop (phase 1 = steps 1–5, 7)

```
evidence ─► classify ─► fingerprint ─► strategies ─► apply ─► snapshot
                                              │                   │
                                              └──► verify ◄────────┘
                                                     │
                                       green ────────┴────────► REPAIRED  → resume
                                       red ──► rollback ──► next strategy ──► budget
```

**Invariants (enforced in code, each with a test):**

| Invariant | Where |
|---|---|
| Evidence comes from the database, never from prose | `RepairEngine.capture()` |
| Actions come from a closed table, never free-form shell from a model | `RepairEngine.strategies()` |
| Every byte is snapshotted before it is touched | `_write()` → `data/repairs/<id>/` |
| A failed verification restores the file byte-identically | `rollback()` |
| `REPAIRED` requires the same command that failed to now succeed | `run(reproduce=True)` |
| Unknown failures never claim success | status stays `UNREPAIRED`/`NEEDS_MODEL` |
| Repeating a failed action for the same fingerprint is refused | `tried` set |
| Attempts and wall clock are capped | `max_attempts`, `max_seconds` |
| Secrets are redacted before storage | `_redact()` on evidence + attempts |
| Writes stay inside workspace **and** the m-agent source root | `FsApplier.guard()` |

## 4. Failure taxonomy (implemented)

18 classes with real regexes and a normalised signature; the fingerprint is
`sha1(class + signature + tool)` so the *same* failure maps to the same id even when
line numbers and ids change (tests: `test_fingerprint_is_stable_and_collapses_volatile_numbers`).

`syntax_error · json_decode · module_missing_py · module_missing_npm · stale_pyc ·
port_in_use · permission · file_not_found · not_a_directory · disk_full · timeout ·
network · provider_auth · provider_quota · git_state · test_failure · tool_crash · unknown`

## 5. Strategies

| Class | Action | Verification |
|---|---|---|
| `json_decode` | strip trailing commas / repair document | the file must re-parse (real `json.loads`) |
| `module_missing_py` | `pip install <real package>` (import→package map, e.g. `yaml`→PyYAML) | `python -c "import yaml"` |
| `module_missing_npm` | `npm install <pkg>` | install exit code |
| `stale_pyc` | delete `__pycache__` / `.pyc` | at least one entry removed |
| `file_not_found` | create the missing directory, then locate the real path | `is_dir()` / file found |
| `port_in_use` | probe for the next free port | a real bind succeeds |
| `syntax_error`, `test_failure`, `tool_crash`, … | **`patch`** — a validated text patch, applied only if it then parses | `ast.parse` / `json.loads` |

`patch` needs a model. Phase 1 does not fake it: without a patch provider the result is
`NEEDS_MODEL` with a precise diagnosis and a minimal reproduction
(`test_patch_without_a_model_is_reported_honestly`).

## 6. Scope: the whole project, without weakening the agent's jail

Normal turns stay in the workspace jail — that is a security property and it is untouched.
Repair gets its own applier with an explicit, audited root list:

```
FsApplier(workspace, self_root=config.ROOT, allow_self=True)   # default
```

- every path is resolved and must be inside `workspace` or `ROOT`, else `PermissionError`;
- `allow_self=False` reproduces the old narrow behaviour (kill switch);
- nothing outside those two roots is ever read or written (`test_scope_guard_refuses_paths_outside_the_project`).

## 7. Phases

| Phase | Deliverable | Acceptance |
|---|---|---|
| **P1 (done)** | engine, taxonomy, 6 deterministic strategies, snapshot/rollback, guards, persistence, `POST /api/nextgen/repair`, timeline `repair` segments | measured below; every invariant has a test |
| **P2 (done)** | repair channel `repair_model.py` (independent of the adapter), model-backed `patch`, repair memory, durable jobs `repair_runner.py`, safe restart + resume `selfrestart.py`, frontend rebuild, conversational trigger `repair_turn.py`, `scripts/supervise.sh` | a turn that dies on a broken file is repaired **and resumed** from one chat message; the same failure the second time is fixed from memory in one step |
| P3 (next) | proactive supervisor wiring (health-check/test-suite failures start a repair by themselves), repair-rate dashboard, learned ranking beyond "first winner" | repair succeeds without a user message |

## 8. Measurements (phase 1, this machine)

| Check | Result |
|---|---|
| `tests/nextgen/test_repair.py` | **29 passed** (0.9 s) |
| `tests/integration/test_repair_api.py` | **3 passed** (3.7 s) — real failed run → real JSON defect → `REPAIRED`, file re-parses, snapshot kept, `repair` segment in the timeline |
| Full suite | **256 passed**, 3 pre-existing failures (85 s) |
| Eval harness incl. new scenario `F1` | **53/53** (6.1 s); classification **12/12**, real defect repaired, unknown failure **not** claimed, scope guard fires |
| API surface | additive: 3 new `/api/nextgen` routes |

## 9. Risks and how they are handled

| Risk | Handling |
|---|---|
| Repairing a symptom and hiding the cause | evidence-only diagnosis; no green, no claim; failures stay visible as `repair` segments |
| Bricking itself with a bad patch | patch must parse; snapshot + automatic rollback; restart+resume only after the fix verifies |
| Infinite repair loops | per-fingerprint action memo, attempt budget, wall-clock cap, oscillation stop |
| Repairing the wrong file | path guessing prefers files that exist and are named in the real error |
| Cost/time explosion | deterministic strategies first, model patch last, 240 s ceiling |
| Silent scope creep | two allowed roots, both audited; nothing outside them |
| "It says fixed but it isn't" | the failing command is re-run; a non-zero exit demotes the attempt and rolls it back |

## 10. Deliberately not done yet

- No automatic `git push` from a repair (local commit on a `repair/*` branch is the P2 default).
- No repair of the **running** process in memory: a backend fix needs the restart+resume
  loop of P2; until then a repair of m-agent's own source takes effect on next start.
- No proactive repairs (P3) and no learned strategy ranking (P2 memory).

---

## 11. Phase 2 — shipped (what actually happens now)

**The chat trigger.** When the last turn in a conversation did not finish cleanly and the
user writes *"مشکل رو حل کن" / "fix it"*, `POST /api/conversations/chat` hands the message
to `repair_turn.maybe_start()` instead of the normal planner:

```
user message (persisted) ─► Task(run, plan.kind=repair) ─► repair_jobs(parent_run_id)
        └─► background job (event loop stays free) ─► repair segments on the repair turn
              └─► assistant message with the honest outcome
                    └─► resume the failed turn from its persisted plan
```

The intent matcher is deliberately narrow (`looks_like_repair`): 18 Persian and 9 English
phrasings, ≤400 chars, and it only fires **if a failed/interrupted turn exists** in that
conversation. "یک پروژه از گیت‌هاب کلون کن" never becomes a repair — there is a test for
that.

**Durability** (`repair_jobs`): `queued → running → verified → done`, every transition
persisted *before* the work, the engine snapshots each file and checkpoints each attempt.
A closed tab, a dropped WebSocket or a model outage does not stop the job; a process
death turns it into `interrupted` at boot, and the original turn stays resumable.

**The repair channel** (`repair_model.py`): reads providers straight from the database,
speaks plain OpenAI wire format with `httpx`, tries override → conversation model →
default → every enabled model with a hard timeout, and returns `None` (never raises) when
everything is down. This is the answer to "what if the module you are repairing is the one
that talks to the provider": the repair does not use that module. If the channel is
unreachable, the deterministic strategies still run and code patches degrade to an honest
`NEEDS_MODEL`.

**Model patches**: the engine asks the channel for a *full corrected file*, refuses
anything that is not a fenced code block (no explanations, no refusals), applies it through
the snapshotting writer, and only keeps it if the file parses **and** the original failing
command re-runs green. `UNFIXABLE` from the model is honoured.

**Repair memory**: every attempt is recorded as `(fingerprint, action) → ok/fail`; once an
action has fixed a fingerprint, it is moved to the front next time and labelled
*"known fix for this failure"*.

**Safe restart** (`selfrestart.py` + `scripts/supervise.sh`):
`smoke` (real `import app.api.app` + targeted pytest in a subprocess) → only on green,
write the resume marker and spawn `scripts/restart.sh` in its own session → boot consumes
the marker and resumes the turn. Two guards: the restart only happens if the pid file
points at a live **m-agent** process (never kill a foreign process), and `supervise.sh`
rolls back to `data/last-good-commit` if the service fails to come back healthy twice.
Frontend-touching repairs rebuild the SPA instead (`npm run build`).

### Measured (phase 2, this machine)

| Check | Result |
|---|---|
| `tests/nextgen/test_repair_phase2.py` | **19 passed** (1.7 s) |
| `tests/integration/test_repair_turn_api.py` | **4 passed** (3.8 s) — chat "این خطا رو درست کن" → real repair → file parses → assistant message → job `done` |
| Full suite | **279 passed**, 3 pre-existing failures (96 s) |
| Eval | **54/54** (6.0 s), new scenario `F2`: memory-first fix, red smoke gate never restarts, intent never hijacks a normal request |

**Real run over the live server** (uvicorn + real `/ws/events` + a project file with a real
`SyntaxError`, mock provider acting as the model behind the repair channel):

```
chat answer: {"status": "repairing", "repair_id": "rep-5edd…", "parent_run_id": "run-6886…"}
 1 repair info  repair requested for run-68860870d7fa
 2 repair error diagnose: syntax_error — the file does not parse
 3 repair ok    repaired: syntax_error via patch
 4 repair ok    repaired; resuming the interrupted turn
 5 repair ok    the interrupted turn resumed
job state: done | result status: REPAIRED | attempts: 1
file now parses: True
ws frames: repair_started=1, segment=6, task_done=2
```

### Environment switches

| Variable | Default | Meaning |
|---|---|---|
| `M_AGENT_SELF_RESTART` | `1` | allow the gated restart (`0` = dry run, record only) |
| `M_AGENT_REPAIR_MODEL` | – | force a specific model row for the repair channel |
| `M_AGENT_REPAIR_MEMORY` | `1` | use/learn repair memory |
| `M_AGENT_REPAIR_TIMEOUT` | `60` | per-call timeout of the repair channel |
| `M_AGENT_SEGMENTS` | `1` | turn segments (repair steps show in the timeline) |
| `M_AGENT_SMOKE_TIMEOUT` / `M_AGENT_BUILD_TIMEOUT` | `180` / `900` | gate and frontend-build ceilings |

### Still open (phase 3, stated honestly)

- The supervisor must be started by the operator (`./scripts/supervise.sh &` or a Termux
  boot script); it is not yet started by m-agent itself.
- No proactive repairs: nothing starts a repair without a user message yet.
- Learned ranking is "the winner goes first"; there is no scoring across classes yet.
- A backend fix that fails the smoke gate is rolled back — it is not retried with a second
  model in the same job.
