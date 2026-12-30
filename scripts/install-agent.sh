#!/usr/bin/env bash
# Install the global `agent` command — idempotent, safe to re-run.
#
# Why this exists: the `agent` shim can only self-install once it runs, but the
# command must already exist to be run. This script breaks that loop: it creates
# the symlink in the right bin directory, then verifies the command resolves.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/scripts/agent"
chmod +x "$SRC" 2>/dev/null || true

if [[ -n "${TERMUX_VERSION:-}" && -n "${PREFIX:-}" ]]; then
  BIN="$PREFIX/bin"                       # Termux: on PATH by default
elif [[ "$(id -u 2>/dev/null || echo 1)" == "0" && -d /usr/local/bin ]]; then
  BIN="/usr/local/bin"                    # root Linux
else
  BIN="${HOME:-/home}/.local/bin"         # user-local fallback
  mkdir -p "$BIN"
  case ":${PATH:-}:" in
    *":$BIN:"*) ;;
    *) echo "▲ add this to your ~/.bashrc for the command to be global:"
       echo "    export PATH=\"$BIN:\$PATH\"" ;;
  esac
fi

mkdir -p "$BIN"
ln -sf "$SRC" "$BIN/agent"
echo "◆ installed: $BIN/agent -> $SRC"

hash -r 2>/dev/null || true
if command -v agent >/dev/null 2>&1; then
  echo "◆ ready — run:  agent   (or  agent status  for the quiet view)"
else
  echo "▲ 'agent' is not visible in THIS shell yet — open a new session, or run: hash -r"
fi
