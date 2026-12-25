#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
"$ROOT/scripts/start.sh"
export M_AGENT_E2E_URL="http://$HOST:$(cat "$PORT_FILE")"
export M_AGENT_E2E_MANAGED=1
set +e
"$VENV/bin/python" "$ROOT/tests/e2e/e2e_flow.py"
STATUS=$?
set -e
"$ROOT/scripts/stop.sh"
exit $STATUS
