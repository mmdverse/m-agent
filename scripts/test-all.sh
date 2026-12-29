#!/usr/bin/env bash
# Full gate. A bare `pytest` runs only the fast suite (see pytest.ini addopts):
#   -m "not acceptance and not network"
# This script runs all three tiers and reports each one honestly.
set -u
cd "$(dirname "$0")/.."
PY="${PY:-.venv/bin/python}"; [ -x "$PY" ] || PY=python3
rc=0
run() { echo "== $1 =="; shift; "$@"; local s=$?; [ $s -ne 0 ] && rc=1; return 0; }
run "fast suite"        "$PY" -m pytest -q
run "network suite"     "$PY" -m pytest -m network -q
run "acceptance suite"  "$PY" -m pytest tests/acceptance tests/e2e -m acceptance -q
[ $rc -eq 0 ] && echo "FULL GATE: PASS" || echo "FULL GATE: FAIL (see the tier that failed above)"
exit $rc
