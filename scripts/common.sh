#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
VENV="$ROOT/.venv"
PID_FILE="$ROOT/data/magent.pid"
PORT_FILE="$ROOT/data/magent.port"
LOG_FILE="$ROOT/data/logs/server.log"
DEFAULT_PORT="${M_AGENT_PORT:-8765}"
HOST="${M_AGENT_HOST:-127.0.0.1}"

py() { "$VENV/bin/python" "$@"; }
port_open() {
  py - "$1" <<'PY'
import socket, sys
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(('127.0.0.1', int(sys.argv[1])))
    print('free')
except OSError:
    print('busy')
finally:
    s.close()
PY
}
pick_port() {
  local start="${1:-8765}"
  local p="$start"
  for _ in $(seq 0 40); do
    [[ "$(port_open "$p")" == "free" ]] && { echo "$p"; return; }
    p=$((p+1))
  done
  echo "$start"
}
pid_alive() {
  local pid="${1:-}"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}
