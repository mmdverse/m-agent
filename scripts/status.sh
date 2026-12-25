#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
PID="$(cat "$PID_FILE" 2>/dev/null || true)"
PORT="$(cat "$PORT_FILE" 2>/dev/null || echo "$DEFAULT_PORT")"
if pid_alive "$PID"; then
  echo "Status: running | PID: $PID | Port: $PORT | URL: http://$HOST:$PORT"
  curl -fsS "http://$HOST:$PORT/api/system/health" 2>/dev/null | head -c 600; echo
else
  echo "Status: stopped"
fi
