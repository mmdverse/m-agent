#!/usr/bin/env bash
# Best-effort Internet Gateway extras: SearXNG Python deps + Playwright Chromium.
# Never aborts setup on Android/Termux where some compiled wheels/binaries are unavailable.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$ROOT/.venv"
echo "◆ Internet Gateway optional dependencies"

if [[ -f "$ROOT/integrations/searxng/requirements.txt" ]]; then
  while IFS= read -r line; do
    [[ -z "$line" || "$line" == \#* ]] && continue
    if ! "$VENV/bin/pip" install -q "$line" >/dev/null 2>&1; then
      echo "  ! skipped SearXNG dep: ${line%%==*}"
    fi
  done < "$ROOT/integrations/searxng/requirements.txt"
fi

BROWSERS="$ROOT/integrations/playwright-browsers"
mkdir -p "$BROWSERS"
if [[ -n "${TERMUX_VERSION:-}" ]]; then
  # Playwright has no official Chromium headless-shell build for Android/Termux.
  # HTTP/HTTPS, SearXNG, DDGS, HTML, PDF, proxy and SSRF still work without it.
  echo "  ! Termux detected: Playwright Chromium download skipped (no official Android build)."
  echo "    Set M_AGENT_PLAYWRIGHT_ENABLED=false if browser mode reports unavailable."
else
  if PLAYWRIGHT_BROWSERS_PATH="$BROWSERS" "$VENV/bin/playwright" install --only-shell chromium >/dev/null 2>&1; then
    echo "  ✓ Playwright Chromium headless shell installed in $BROWSERS"
  else
    echo "  ! Playwright Chromium unavailable; HTTP extraction adapter remains active."
  fi
fi
echo "◆ Internet Gateway dependencies ready"
