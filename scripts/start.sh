#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
if pid_alive "$(cat "$PID_FILE" 2>/dev/null || true)"; then
  PORT="$(cat "$PORT_FILE" 2>/dev/null || echo "$DEFAULT_PORT")"
  echo "m-agent already running at http://$HOST:$PORT"
  [[ -f "$ROOT/magent-voice/ensure-service.sh" ]] && bash "$ROOT/magent-voice/ensure-service.sh" || true
  exit 0
fi
if [[ ! -d "$VENV" ]]; then echo "Run ./scripts/setup.sh first" >&2; exit 1; fi
PORT="$(pick_port "$DEFAULT_PORT")"
echo "$PORT" > "$PORT_FILE"
M_AGENT_PORT="$PORT" nohup "$VENV/bin/python" -m uvicorn app.api.app:app \
  --app-dir "$ROOT/backend" --host "$HOST" --port "$PORT" \
  --log-level "${M_AGENT_LOG_LEVEL:-info}" >> "$LOG_FILE" 2>&1 &
PID=$!
echo "$PID" > "$PID_FILE"
for _ in $(seq 1 40); do
  if curl -fsS "http://$HOST:$PORT/api/health" >/dev/null 2>&1; then
    echo "◆ m-agent running → http://$HOST:$PORT"
    echo "  PID: $PID | Log: $LOG_FILE"
    if [[ -f "$ROOT/magent-voice/ensure-service.sh" ]]; then
      bash "$ROOT/magent-voice/ensure-service.sh" || true
    fi
    exit 0
  fi
  sleep 0.4
done
echo "Startup failed; see $LOG_FILE" >&2; exit 1
