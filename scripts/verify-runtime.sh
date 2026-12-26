#!/usr/bin/env bash
# npm run verify — Universal Execution Runtime acceptance (clauses 1-9).
# Runs unit + integration + REAL practical acceptance tests (no mocks for clause 8).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "◆ 1/4 Unit + integration tests"
.venv/bin/python -m pytest -q tests/unit/ tests/integration/test_api.py

echo "◆ 2/4 Runtime policy & scope tests (T0..T3, independent modules, container, time)"
.venv/bin/python -m pytest -q tests/unit/test_runtime_policy_scope.py

echo "◆ 3/4 Practical acceptance (clause 8: real nmap, apt-get, git clone + npm ci + npm test, curl, >600s job, scope, strict)"
.venv/bin/python -m pytest -q tests/acceptance/test_runtime_acceptance.py

echo "◆ 4/4 Policy engine + frontend typecheck"
(cd policy-engine && npm test)
(cd frontend && npx tsc -b --noEmit)

echo "◆ VERIFY PASSED"
