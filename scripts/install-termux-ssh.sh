#!/usr/bin/env bash
# Optional: enable SSH/SFTP tools (paramiko) on Termux/Android.
# PyNaCl's bundled libsodium fails on Android Bionic (memset_explicit undeclared),
# so we link against Termux's system libsodium with SODIUM_INSTALL=system.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$ROOT/.venv"
[[ -x "$VENV/bin/pip" ]] || { echo "Run ./scripts/setup.sh first"; exit 1; }
echo "◆ Installing optional SSH stack for Termux"
pkg install -y libsodium rust openssl >/dev/null 2>&1 || true
export SODIUM_INSTALL=system
if "$VENV/bin/pip" install -q "paramiko>=3.4,<4"; then
  "$VENV/bin/python" -c "import paramiko, nacl.public; nacl.public.PrivateKey.generate(); print('  ✓ SSH ready (paramiko + PyNaCl with system libsodium)')"
else
  echo "  ! SSH stack unavailable on this device; all HTTP/Internet/Brain tools still work."
fi
