#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
DEST="$ROOT/data/backups/m-agent-$(date +%Y%m%d-%H%M%S).db"
mkdir -p "$(dirname "$DEST")"
py - "$DEST" <<'PY'
import sys; sys.path.insert(0,'backend')
from app.database.migrations import backup_db
print('Backup created:', backup_db(sys.argv[1]))
PY
chmod 600 "$DEST"
echo "Note: backup includes backend-stored API keys; keep it private."
