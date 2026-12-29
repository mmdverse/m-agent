# M-AGENT — SELF-REPAIR

### Design + phase-1 implementation record

| | |
|---|---|
| Status | Phase 1 **shipped and measured**; phases 2–3 specified below |
| Code | `backend/app/nextgen/repair.py`, `POST /api/nextgen/repair`, `GET /api/nextgen/repairs` |
| Tests | `tests/nextgen/test_repair.py` (29), `tests/integration/test_repair_api.py` (3), eval scenario `F1` |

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
| P2 | model-backed `patch` provider (real `file_edit` on m-agent source), repair memory (`fingerprint → winning action`, tried first), self-restart + resume of the interrupted run, frontend rebuild pipeline, conversational trigger ("حلش کن" after a failed run) | a task that dies on a broken module is repaired and **resumed to completion** in one turn; the same failure the second time is fixed from memory in one step |
| P3 | proactive supervisor (failed health check / test suite / boot crash → repair run), dashboard of repair rate | repair succeeds without a user message |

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
