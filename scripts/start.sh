#!/usr/bin/env bash
# Start m-agent **supervised**: the supervisor owns the process, so a self-repair can
# reload repaired source without any human step, and a crash loop rolls back instead of
# leaving you with a dead service.  Equivalent to: python -m app.supervise
source "$(dirname "$0")/common.sh"
if pid_alive "$(cat "$PID_FILE" 2>/dev/null || true)"; then
  PORT="$(cat "$PORT_FILE" 2>/dev/null || echo "$DEFAULT_PORT")"
  echo "m-agent already running at http://$HOST:$PORT"
  exit 0
fi
if [[ ! -d "$VENV" ]]; then echo "Run ./scripts/setup.sh first" >&2; exit 1; fi
PORT="$(pick_port "$DEFAULT_PORT")"
echo "$PORT" > "$PORT_FILE"
PYTHONPATH="$ROOT/backend" M_AGENT_PORT="$PORT" M_AGENT_HOST="$HOST" \
  setsid nohup "$VENV/bin/python" -m app.supervise --port "$PORT" --host "$HOST" \
  >> "$LOG_FILE" 2>&1 &
SUP_PID=$!
for _ in $(seq 1 150); do
  if curl -fsS "http://$HOST:$PORT/api/health" >/dev/null 2>&1; then
    echo "◆ m-agent running (supervised) → http://$HOST:$PORT"
    echo "  supervisor pid: $SUP_PID | app pid: $(cat "$PID_FILE" 2>/dev/null) | log: $LOG_FILE"
    exit 0
  fi
  sleep 0.4
done
echo "Startup failed; see $LOG_FILE" >&2; exit 1
