#!/usr/bin/env bash
# Run real acceptance tests for the ULTIMATE CAPABILITY EXPANSION (isolated temporary data).
source "$(dirname "$0")/common.sh"
echo "◆ m-agent expansion acceptance"
"$VENV/bin/python" tests/e2e/acceptance_expansion.py
