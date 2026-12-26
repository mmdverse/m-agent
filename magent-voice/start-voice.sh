#!/usr/bin/env bash
# Start the 100% local magent-voice service for the chat-box mic button + SignalOrb.
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
if [[ -f "$HERE/lib/libonnxruntime.so" ]]; then
  export LD_LIBRARY_PATH="$HERE/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
exec "$HERE/.venv/bin/python" -m magent_voice.cli serve
