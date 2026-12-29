#!/usr/bin/env bash
# Kept for backwards compatibility: supervision now lives in the product itself
# (`python -m app.supervise`), and scripts/start.sh already starts it.
source "$(dirname "$0")/common.sh"
exec env PYTHONPATH="$ROOT/backend" "$VENV/bin/python" -m app.supervise "$@"
