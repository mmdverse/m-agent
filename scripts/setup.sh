#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
echo "◆ m-agent setup — isolated environment"
echo "  Root: $ROOT"
TERMUX=0
if [[ -n "${TERMUX_VERSION:-}" ]]; then
  echo "  Environment: Termux (ARM64)"; TERMUX=1
  echo "  Installing Termux build libraries (best effort) ..."
  pkg install -y rust libffi openssl libxml2 libxslt libjpeg-turbo zlib libpng freetype libsodium \
    >/dev/null 2>&1 || true
else echo "  Environment: $(uname -s) $(uname -m)"; fi

if [[ ! -d "$VENV" ]]; then
  python3 -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --upgrade pip -q

REQ="requirements.txt"
[[ "$TERMUX" == "1" ]] && REQ="requirements-termux.txt"
echo "  Installing core requirements ($REQ) ..."

if [[ "$TERMUX" == "1" ]]; then
  # Install one-by-one: a single native-wheel failure must never abort the rest
  # or leave uvicorn missing. Critical imports are verified at the end.
  FAILED=""
  while IFS= read -r line; do
    [[ -z "$line" || "$line" == \#* ]] && continue
    if ! "$VENV/bin/pip" install -q "$line" >/dev/null 2>&1; then
      echo "    ! failed: ${line%%>*}"
      FAILED="$FAILED $line"
    fi
  done < "$ROOT/$REQ"

  echo "  Installing optional Android extras (best effort) ..."
  # PyNaCl cannot compile bundled libsodium on Android Bionic; link to Termux libsodium.
  [[ -f "${PREFIX:-/data/data/com.termux/files/usr}/lib/libsodium.so" ]] && export SODIUM_INSTALL=system
  if [[ -f "$ROOT/requirements-termux-optional.txt" ]]; then
    while IFS= read -r line; do
      [[ -z "$line" || "$line" == \#* ]] && continue
      if ! "$VENV/bin/pip" install -q "$line" >/dev/null 2>&1; then
        echo "    ! skipped optional: ${line%%>*}"
      fi
    done < "$ROOT/requirements-termux-optional.txt"
  fi

  if ! "$VENV/bin/python" -c "import fastapi, uvicorn, sqlalchemy, httpx, aiohttp, bs4, ddgs, yaml, docx, pptx, openpyxl, reportlab, pypdf, socks, httpx_socks, mcp, pytest" >/dev/null 2>&1; then
    echo "  ERROR: one or more critical packages failed:$FAILED" >&2
    echo "  Install missing Termux build libs: pkg install -y rust libffi openssl libxml2 libxslt libjpeg-turbo zlib libpng freetype" >&2
    exit 1
  fi
  echo "  ✓ Core imports verified"
else
  "$VENV/bin/pip" install -q -r "$REQ"
fi

mkdir -p data/database data/logs data/cache workspace/projects workspace/uploads workspace/outputs workspace/temp skills config
if [[ ! -f "$ROOT/.env" ]]; then cp "$ROOT/.env.example" "$ROOT/.env"; fi

py -c "import sys; sys.path.insert(0,'backend'); from app.database.migrations import init_db, backup_db; print('  DB:', init_db())"
if [[ -f "$ROOT/frontend/package.json" ]] && command -v npm >/dev/null 2>&1; then
  if [[ -f "$ROOT/frontend/dist/index.html" ]]; then
    echo "  Frontend build: prebuilt bundle present (skipping npm rebuild)"
  else
    if [[ ! -d "$ROOT/frontend/node_modules" ]]; then
      (cd "$ROOT/frontend" && npm install --no-audit --no-fund)
    fi
    (cd "$ROOT/frontend" && npm run build)
  fi
fi
# Global `agent` command (idempotent; never fatal during setup)
"$ROOT/scripts/install-agent.sh" || echo "  (skipped: could not install agent command)"

# Live dictation engine (TinyASR, fa) — optional feature, never fatal here.
# x86_64 Linux: uses the prebuilt binary from the repo (~37 MB models only).
# Other platforms (incl. Termux): fetches sources (~7 MB) and builds (needs rust,
# installed above in the Termux branch).
if [[ -f "$ROOT/integrations/tinyasr/setup.sh" ]]; then
  echo "  Dictation engine (tinyasr) ..."
  if bash "$ROOT/integrations/tinyasr/setup.sh"; then
    echo "  ✓ Dictation ready (fa) — hold the mic button in the prompt box"
  else
    echo "  (dictation skipped: setup failed — the button will show 'دیکته در دسترس نیست')"
  fi
fi

echo "◆ Setup complete. Run: ./scripts/start.sh   —   or simply:  agent"
