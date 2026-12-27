#!/usr/bin/env bash
# npm run verify — Guaranteed Execution Runtime acceptance (18-clause governing spec).
# Runs unit + integration + REAL practical acceptance tests (no mocks for clause 8).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "◆ 1/5 Unit + integration tests"
.venv/bin/python -m pytest -q tests/unit/ tests/integration/test_api.py

echo "◆ 2/5 Runtime policy & scope tests (T0..T3, independent modules, container, time)"
.venv/bin/python -m pytest -q tests/unit/test_runtime_policy_scope.py

echo "◆ 3/5 Practical acceptance (clause 8: real nmap, apt-get, git clone + npm ci + npm test, curl, >600s job, scope, strict)"
.venv/bin/python -m pytest -q tests/acceptance/test_runtime_acceptance.py

echo "◆ 4/5 §17 Guaranteed execution probes (5 per artifact_type, asking fixture, ؟ = failure)"
.venv/bin/python -m pytest -q tests/acceptance/test_guaranteed_execution.py
.venv/bin/python -m pytest -q tests/acceptance/test_latency_budget_ladder.py

echo "◆ 4b/5 Clause 18 acceptance gate (19-clause governing runtime contract)"
.venv/bin/python -m pytest -q tests/acceptance/test_clause18_gate.py

echo "◆ 4c/5 Deep audit: real tool grounding, no raw dumps, no silent tool disablement, zero timeouts"
.venv/bin/python -m pytest -q tests/acceptance/test_live_tool_grounding.py

echo "◆ 4d/5 UTICE: unlimited verbatim ingestion, dynamic budget, parallel continuous execution"
.venv/bin/python -m pytest -q tests/unit/test_utice.py
.venv/bin/python -m pytest -q tests/acceptance/test_utice_e2e.py

echo "◆ 5/5 Policy engine + frontend typecheck"
(cd policy-engine && npm test)
(cd frontend && npx tsc -b --noEmit)

echo "◆ VERIFY PASSED"
