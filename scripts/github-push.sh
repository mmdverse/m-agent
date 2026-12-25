#!/usr/bin/env bash
# Fast publish to GitHub: ./scripts/github-push.sh "optional commit message"
# Configuration: config/github-publish.json (no secrets)
# Credentials: GITHUB_TOKEN env var or gitignored .env.publish (never committed)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

CFG="$ROOT/config/github-publish.json"
OWNER="$(python3 -c "import json;print(json.load(open('$CFG'))['owner'])")"
REPO="$(python3 -c "import json;print(json.load(open('$CFG'))['repo'])")"
BRANCH="$(python3 -c "import json;print(json.load(open('$CFG'))['branch'])")"
REMOTE="$(python3 -c "import json;print(json.load(open('$CFG'))['remote'])")"

if [[ -f "$ROOT/.env.publish" ]]; then
  set -a; source "$ROOT/.env.publish"; set +a
fi
: "${GITHUB_TOKEN:?Set GITHUB_TOKEN or create gitignored .env.publish (see .env.publish.example)}"

if [[ ! -d "$ROOT/.git" ]]; then
  git init -q -b "$BRANCH"
  git remote add origin "$REMOTE"
fi
git remote set-url origin "$REMOTE" 2>/dev/null || git remote add origin "$REMOTE"

git add -A
if git diff --cached --quiet; then
  echo "◆ Nothing to commit; checking remote sync…"
else
  MSG="${1:-update $(date -u +%Y-%m-%dT%H:%M:%SZ)}"
  git -c user.name="${GITHUB_OWNER:-$OWNER}" -c user.email="${GITHUB_OWNER:-$OWNER}@users.noreply.github.com" \
    commit -q -m "$MSG"
  echo "◆ Committed: $MSG"
fi

# Token passed only as an in-memory HTTP header — never written to .git/config or logs.
AUTH="$(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)"
git -c "http.extraheader=Authorization: Basic $AUTH" push -q -u origin "$BRANCH"
echo "◆ Pushed → https://github.com/$OWNER/$REPO ($BRANCH)"
