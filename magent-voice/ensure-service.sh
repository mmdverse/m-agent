#!/usr/bin/env bash
# Idempotently ensure the 100% local magent-voice service is running
# (ws://127.0.0.1:8766/voice-events -> chat-box mic button + SignalOrb).
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
LOG="$HERE/voice-service.log"
PORT="$(python3 -c "import json;print(json.load(open('$HERE/config/default.json'))['bridge'].get('ws_port',8766))" 2>/dev/null || echo 8766)"

if (echo > "/dev/tcp/127.0.0.1/$PORT") >/dev/null 2>&1 && grep -q "magent-voice local service" "$LOG" 2>/dev/null; then
  echo "  ✓ Voice service already running (ws://127.0.0.1:$PORT/voice-events)"
  exit 0
fi

if command -v pulseaudio >/dev/null 2>&1; then
  pulseaudio --start --exit-idle-time=-1 2>/dev/null || true
  pactl load-module module-sles-source 2>/dev/null || true
  pactl load-module module-sles-sink 2>/dev/null || true
fi

pkill -f "[m]agent-voice/.venv/bin/python.*magent-voice serve" 2>/dev/null || true
sleep 0.4
nohup "$HERE/start-voice.sh" > "$LOG" 2>&1 &
sleep 2
if grep -q "magent-voice local service" "$LOG" 2>/dev/null; then
  echo "  ✓ Voice service ready (ws://127.0.0.1:$PORT/voice-events)"
else
  echo "  ! Voice service failed to start; see $LOG" >&2
  exit 1
fi
