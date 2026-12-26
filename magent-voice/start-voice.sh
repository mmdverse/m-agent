#!/usr/bin/env bash
# Start the 100% local magent-voice service for the chat-box mic button + SignalOrb.
cd "$(dirname "$0")"
exec .venv/bin/magent-voice serve
