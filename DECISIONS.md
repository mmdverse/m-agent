# DECISIONS — Universal Execution Runtime (corrective prompt, governing)

This file records the defaults chosen under the "no clarifying questions, execute without asking" contract. In any conflict with previous prompts, this corrective contract governs. See also `policy-engine/DECISIONS.md`.

| # | Decision | Default / Rule |
|---|---|---|
| 0 | Clarifying questions | **Never ask**. Execute with the documented defaults; record every default here. |
| 0 | Who asks confirmations | **Runtime**, not the model. Model text never asks «اجازه می‌دهی؟». Model only executes. |
| 0 | Tests | Every clause has tests; no delivery without green `npm run verify`. |
| 1 | «مجاز» disambiguation | Two independent modules: `app.runtime.permissions` (T0..T3, "should it execute?") and `app.workspace.scope` (target list, "where?"). No cross-imports; failure of one never breaks the other. |
| 2 | Network | `egress = open` by default; allowlist is opt-in for sensitive workspaces; no pre-registered destinations; `nmap`, `curl`, `wget`, `git clone`, `pip`, `npm` reach any target; `--network=none` **only** when `egress=none`; DNS UDP 53 open. |
| 3 | Container capabilities | `--cap-add=NET_RAW` (and `NET_ADMIN` opt-in), root inside container (no sudo prompts), `--pids-limit >= 512`; if `-sS` fails for lack of `NET_RAW`, auto-switch to `-sT` and write the reason in output. |
| 4 | Preinstalled toolchain | `docker/Dockerfile.runtime` installs nmap, netcat, dnsutils, curl, wget, git, gh, jq, unzip, zip, tar, ripgrep, python3+pip, node+npm, build-essential, iproute2, openssh-client; `apt-get update` once at build; runtime package install is T0 (no confirmation) with rootless apt-get download + dpkg -x fallback on non-root Debian. |
| 5 | Permission matrix | Closed list T0 (auto), T1 (execute + UI event), T2 (only: write outside workspace/mount, delete host mount, SSH to unconfigured host, force-push/history rewrite, cost-incurring ops, denylist `rm -rf /`, `mkfs`, `dd of=/dev/*`), T3 (host change outside container). `policy.mode: autonomous` auto-approves T2; `strict` is opt-in and asks for the same commands. Confirmations are batched per turn with `once` / `this session` / `this workspace` (saved). No confirmation gate outside this matrix. |
| 6 | Target scope | `workspace.scope`: `in_scope: ["example.com", "192.0.2.0/24"]`, `mode: warn` (default). `warn` always executes and appends exactly one line at end: `out-of-scope: <target>`; `block` (opt-in) stops and asks; `off` no check. «سایت من» / "my site" auto-adds target to in-scope. Checked by runtime, never by model. |
| 6 | nmap defaults | `-T4`, `-sV` default, `--max-rate 1000` for ranges > /24, `-A`/`-O` only when requested, `-Pn` when ICMP blocked, size warning for /16+ (still executes). Host timeout bounds stall on firewalled/proxy networks. |
| 7 | Wall clock & jobs | `max_wall_clock_s = 3600` default, per-tool override (never clamped to 600); long commands run as background jobs with streaming reattach; UI disconnect does not kill the job. |
| 8 | Acceptance | All clause-8 checks in `tests/acceptance/test_runtime_acceptance.py` (real commands, sandbox-labelled): `nmap -sV scanme.nmap.org`, `apt-get install`, `git clone` + `npm ci` + `npm test`, `curl https://example.com`, long scan > 600s alive, scope warn/block/off, strict negative. |
| 9 | Delivery | README + `docs/UNIVERSAL_RUNTIME.md` + `DECISIONS.md`; `npm run verify` runs all clause tests. |
