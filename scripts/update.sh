#!/usr/bin/env bash
# Safe in-place update: never deletes or re-clones the project.
# Preserves .env (API keys), SQLite DB, conversations, and venvs.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

OLD="$(git rev-parse HEAD 2>/dev/null || true)"
if [[ -n "$OLD" ]]; then
  echo "◆ Updating m-agent in place (current: ${OLD:0:7})"
else
  echo "◆ Updating m-agent in place (current: none)"
fi

git fetch origin main --prune
if [[ -n "$OLD" ]] && ! git merge-base --is-ancestor "$OLD" origin/main; then
  echo "  ! Local HEAD has diverged from origin/main. To keep local data but adopt upstream:" >&2
  echo "    git stash -u && git reset --hard origin/main" >&2
  echo "    (your .env, data/, .venv, models/ are all gitignored and stay untouched)" >&2
  exit 1
fi
git pull --ff-only origin main

NEW="$(git rev-parse HEAD)"
if [[ "$OLD" == "$NEW" ]]; then
  echo "  Already up to date ($(git rev-parse --short HEAD)). Ensuring services are running..."
  ./scripts/start.sh
  exit 0
fi
echo "  Updated: ${OLD:0:7} → ${NEW:0:7}"

# Re-run setup only when dependency/install scripts actually changed (fast on normal pushes).
CHANGED="$([[ -n "$OLD" ]] && git diff --name-only "$OLD" "$NEW" || true)"
if grep -Eq '^(requirements|scripts/setup\.sh)' <<< "$CHANGED"; then
  echo "◆ Dependencies/install scripts changed — running ./scripts/setup.sh (idempotent)"
  ./scripts/setup.sh
else
  echo "  No dependency changes; keeping existing .venv and data."
fi

# re-ensure the global `agent` command after updates
"$ROOT/scripts/install-agent.sh" >/dev/null 2>&1 || true

echo "◆ Restarting m-agent"
./scripts/restart.sh
./scripts/status.sh || true
echo "◆ Done — no re-clone, no data loss. HEAD: $(git rev-parse --short HEAD)"
