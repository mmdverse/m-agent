#!/usr/bin/env bash
# Install the Universal Execution Runtime toolchain (no confirmation, open-source).
# - Termux/Android: pkg install -y
# - Debian root: apt-get install -y (apt-get update cached once per day)
# - Debian non-root: apt-get download + dpkg -x into ~/.local/uer-tools (no sudo)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TOOLS="${*:-nmap netcat-openbsd dnsutils curl wget git gh jq unzip zip tar ripgrep python3 python3-pip nodejs npm build-essential iproute2 openssh-client}"

if command -v pkg >/dev/null 2>&1; then
  echo "◆ Installing runtime toolchain via pkg"
  pkg install -y $TOOLS
elif [[ "$(id -u)" == "0" ]] && command -v apt-get >/dev/null 2>&1; then
  echo "◆ Installing runtime toolchain via apt-get"
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $TOOLS
elif command -v apt-get >/dev/null 2>&1; then
  echo "◆ Rootless Debian install into ~/.local/uer-tools"
  PYTHONPATH="$ROOT/backend" "$ROOT/.venv/bin/python" - <<'PY'
import asyncio, sys
from app.core import config
from app.terminal.executor import terminal
async def main():
    tools = sys.argv[1:]
    for tool in tools:
        res = await terminal.ensure_command(tool)
        print(f"  {tool}: {res['message']}")
asyncio.run(main())
PY
  for tool in $TOOLS; do
    case "$tool" in
      netcat-openbsd) cli=netcat ;;
      dnsutils) cli=dig ;;
      python3-pip|python3-venv) cli=python3 ;;
      build-essential) cli=gcc ;;
      iproute2) cli=ss ;;
      ca-certificates|sudo|bash|procps) continue ;;
      *) cli="$tool" ;;
    esac
    PYTHONPATH="$ROOT/backend" "$ROOT/.venv/bin/python" - <<PYEOF
import asyncio, sys
from app.terminal.executor import terminal
async def main():
    r = await terminal.ensure_command(sys.argv[1])
    print(f"  {sys.argv[1]}: {r['message']}")
asyncio.run(main())
PYEOF
  done
else
  echo "◆ No supported package manager; Docker image docker/Dockerfile.runtime provides the full toolchain"
fi
