#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
PID="$(cat "$PID_FILE" 2>/dev/null || true)"
if pid_alive "$PID"; then
  # Stop only our recorded PID and its direct children
  for child in $(pgrep -P "$PID" 2>/dev/null || true); do kill "$child" 2>/dev/null || true; done
  kill "$PID" 2>/dev/null || true
  for _ in $(seq 1 20); do pid_alive "$PID" || break; sleep 0.2; done
  if pid_alive "$PID"; then kill -9 "$PID" 2>/dev/null || true; fi
  echo "m-agent stopped (PID $PID)"
else
  echo "m-agent is not running"
fi
# Stop the supervisor too (it owns the child and would restart it otherwise).
SUP="$(cat "$ROOT/data/supervisor.json" 2>/dev/null | sed -n 's/.*"pid": *\([0-9]*\).*/\1/p' | head -1)"
if pid_alive "${SUP:-0}"; then kill "$SUP" 2>/dev/null || true; fi
rm -f "$PID_FILE" "$PORT_FILE"
