#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
echo "◆ m-agent doctor"
echo "  Python: $(python3 --version 2>&1)"
[[ -d "$VENV" ]] && echo "  Venv: OK ($VENV)" || echo "  Venv: MISSING — run setup.sh"
echo "  Node: $(node --version 2>/dev/null || echo missing)"
if [[ -f "$ROOT/frontend/dist/index.html" ]]; then echo "  Frontend build: OK"; else echo "  Frontend build: MISSING"; fi
PYTHONPATH="$ROOT/backend" py - <<'PY' 2>/dev/null || echo "  Backend imports: FAILED"
import sys; sys.path.insert(0,'backend')
from app.api.app import app
from app.database.models import engine
from sqlalchemy import inspect
from app.database.migrations import init_db
print(f"  Backend imports: OK ({init_db()['tables']} tables, {len(inspect(engine).get_table_names())} physical)")
from app.agent.registry import registry
from app.tools.registry import registry as tr
print(f"  Agents: {len(registry.list())} | Tools: {len(tr.list())}")
from app.browser.adapter import browser
print(f"  Browser mode: {browser.capabilities()['mode']}")
PY
PID="$(cat "$PID_FILE" 2>/dev/null || true)"
if pid_alive "$PID"; then
  PORT="$(cat "$PORT_FILE" 2>/dev/null || echo "$DEFAULT_PORT")"
  curl -fsS "http://$HOST:$PORT/api/providers" | "$VENV/bin/python" -c "import json,sys; d=json.load(sys.stdin); print('  Providers configured:', len(d['providers']))"
  echo "  Service: healthy at http://$HOST:$PORT"
else echo "  Service: stopped"; fi
echo "◆ Doctor finished"
