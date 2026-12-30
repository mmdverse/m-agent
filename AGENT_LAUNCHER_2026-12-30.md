# M-AGENT Cinematic Launcher — `agent` (2026-12-30)

One command boots the whole platform with a cinematic sequence and hands over to a
live, **real-data-only** dashboard. Final complete version (not MVP).

## Usage

```
agent            # full cinematic boot → M-AGENT ONLINE → live dashboard
agent status     # one-shot, no animations: real service status
```

Global install is done by `scripts/install-agent.sh` (idempotent): it symlinks the
shim into `$PREFIX/bin/agent` on Termux (`/usr/local/bin` as root,
`~/.local/bin` otherwise) and verifies the command resolves. `scripts/setup.sh` and
`scripts/update.sh` both run it automatically. The shim additionally self-links when
it runs under Termux. It resolves the repo through the symlink, prefers
`.venv/bin/python`, and installs Rich (`MIT, free`) on first run if missing.

First-time setup on a device:

    cd ~/m-agent && git pull && ./scripts/install-agent.sh
    agent          # new shell if the current one can't see it yet (hash -r)

## Boot sequence (9 stages, each with its own design)

| # | Stage | Visual | Data behind it |
|---|-------|--------|----------------|
| 1 | Logo | typed ANSI-shadow logo + glitch frame + settle | static art |
| 2 | System identity | typewriter + reveal rows | version from `app/api/app.py`, platform, kernel, python |
| 3 | System initialization | spinner checklist | real path/dir/db checks via `app.core.config` |
| 4 | Dependency & resource scan | per-package bars | versions probed in the **backend interpreter** (venv), `/proc/meminfo` RAM |
| 5 | AI provider link | table + link-pulse ◇◈◆ | providers/models from **read-only SQLite snapshot** |
| 6 | Core + Tool engine | dual count-up bars | agents/tools counts from DB |
| 7 | Backend + Web interface | elapsed spinner | starts `app.supervise` (own session, like `scripts/start.sh`) or **adopts** an already-running instance; probes `/`, `frontend/dist` |
| 8 | Health verification | checklist | `/api/system/health` + `/api/system/resources` (real CPU/RAM/disk/agents/tools/providers) |
| 9 | M-AGENT ONLINE | pulsing ONLINE panel ×3 | real boot time, real URL |

Then: browser auto-open (`termux-open` → `xdg-open` → `webbrowser`) and the live
dashboard (2 s refresh, full-screen Live on TTY). `ctrl+c` → detach panel; services
keep running. Everything on screen is measured/probed/read — **no simulated values**;
animations are visual only.

## Safety contract

- Second launcher instance is refused (pid-lock `data/launcher.pid`).
- Running backend is adopted (`data/magent.pid` + `/api/health` probe + port sweep) — never duplicated.
- Supervisor is spawned `start_new_session=True` → CTRL+C never reaches it; launcher exit never kills services.
- Failure path: health timeout (90 s, real elapsed shown) → explicit error + log path → exit 1; launcher stops/kills nothing (the supervisor's own fail-limit/rollback logic is untouched).
- `agent status` works offline (DB read-only) and online.

## QA / real-environment tests

`scripts/agent-launcher-e2e.py` — **32/32 checks** (2026-12-30): cold boot, all
stages recorded, real pid/url on dashboard, warm adopt (same pid), duplicate-launcher
refusal, SIGINT safety (backend survives, lock released), 44/56-column layouts
(emblem logo + stacked dashboard), `status` online/offline, path independence,
occupied-ports failure (exit 1, no kill). Standing orb checks still green
(`orb-round6-check`, `orb-wave-check`: `ok: true`). Real-speed cold boot ≈ 20-23 s
(backend cold start dominates), warm boot ≈ 12 s animations.

QA env knobs (test-only; never change data): `M_AGENT_LAUNCHER_FAST`,
`_RECORD`, `_DASHBOARD_SECONDS`, `_HEALTH_TIMEOUT`, `_NO_BROWSER`.

Files: `scripts/agent` (shim), `scripts/agent.py` (launcher), `scripts/agent-launcher-e2e.py`,
`rich` added to `requirements-termux.txt`.
