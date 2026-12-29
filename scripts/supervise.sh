#!/usr/bin/env bash
# Keep m-agent alive across self-repairs and crash loops.
#
# A self-repair may restart the service to load repaired source. If that restart does
# not come back healthy, the supervisor boots the last known good commit instead of
# leaving the user with a dead m-agent. Usage:  ./scripts/supervise.sh [--once]
set -uo pipefail
source "$(dirname "$0")/common.sh"
ONCE="${1:-}"
GOOD_FILE="$ROOT/data/last-good-commit"
FAIL_LIMIT="${M_AGENT_SUPERVISE_FAILS:-2}"

log() { echo "[supervise $(date +%H:%M:%S)] $*"; }

healthy() {
  local port; port="$(cat "$PORT_FILE" 2>/dev/null || echo "$DEFAULT_PORT")"
  curl -fsS "http://$HOST:$port/api/health" >/dev/null 2>&1
}

mark_good() {
  if git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1; then
    git -C "$ROOT" rev-parse HEAD > "$GOOD_FILE" 2>/dev/null || true
  fi
}

fails=0
while true; do
  if ! healthy; then
    log "service is down — starting"
    "$ROOT/scripts/start.sh" || true
    sleep 3
    if healthy; then
      log "started healthy"
      mark_good
      fails=0
    else
      fails=$((fails + 1))
      log "start failed ($fails/$FAIL_LIMIT)"
      if [[ "$fails" -ge "$FAIL_LIMIT" && -f "$GOOD_FILE" ]]; then
        GOOD="$(cat "$GOOD_FILE")"
        log "rolling back to last known good commit $GOOD"
        git -C "$ROOT" stash push -u -m "auto-rollback $(date +%s)" >/dev/null 2>&1 || true
        git -C "$ROOT" checkout "$GOOD" -- . >/dev/null 2>&1 || true
        "$ROOT/scripts/start.sh" || true
        sleep 3
        if healthy; then log "recovered on last known good"; fails=0; fi
      fi
    fi
  else
    mark_good
    fails=0
  fi
  [[ "$ONCE" == "--once" ]] && exit 0
  sleep "${M_AGENT_SUPERVISE_INTERVAL:-15}"
done
