#!/usr/bin/env bash
# TinyASR dictation engine — one-shot setup for m-agent.
#
#   bash integrations/tinyasr/setup.sh
#
# What it does:
#   1. Clones upstream tinyasr (pinned commit) into a temp dir and drops our
#      custom CLI bins (src/transcribe.rs, src/transcribe-stream.rs) into it.
#   2. Builds the two release binaries with rustup stable (system rustc is too
#      old for tinyasr's avx512 intrinsics).
#   3. Downloads the Persian ASR pack (fa.tzf, ~34 MiB) + Silero VAD (~2 MiB)
#      from HuggingFace into data/models/tinyasr/ (gitignored).
#   4. Copies the streaming binary to integrations/tinyasr/bin/ — the path the
#      backend /ws/dictate endpoint spawns.
#
# Safe to re-run: skips finished steps.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"   # m-agent repo root
TINYASR_REF="82df8aaa266baacd80f54f80459028dd24e55b31"
MODELS_DIR="$ROOT/data/models/tinyasr"
BIN_DIR="$ROOT/integrations/tinyasr/bin"
FA_URL="https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models/fa.tzf.gz"
VAD_URL="https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models/silero_vad.onnx.gz"

mkdir -p "$MODELS_DIR" "$BIN_DIR"

# ---- 1. rustup stable ------------------------------------------------------
if ! command -v cargo >/dev/null 2>&1 && [ ! -x "$HOME/.cargo/bin/cargo" ]; then
  echo "[setup] installing rustup (stable toolchain)..."
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable --profile minimal
fi
export PATH="$HOME/.cargo/bin:$PATH"
echo "[setup] cargo: $(cargo --version)"

# ---- 2. clone + build ------------------------------------------------------
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
echo "[setup] cloning tinyasr @ ${TINYASR_REF:0:8} ..."
git clone --quiet --filter=blob:none https://github.com/dkaraush/tinyasr.git "$WORK/tinyasr"
git -C "$WORK/tinyasr" checkout --quiet "$TINYASR_REF"
cp "$ROOT/integrations/tinyasr/src/transcribe.rs" "$WORK/tinyasr/src/bin/transcribe.rs"
cp "$ROOT/integrations/tinyasr/src/transcribe-stream.rs" "$WORK/tinyasr/src/bin/transcribe-stream.rs"

echo "[setup] building release binaries (a few minutes)..."
cargo build --release --manifest-path "$WORK/tinyasr/Cargo.toml" --bins
cp "$WORK/tinyasr/target/release/transcribe-stream" "$BIN_DIR/transcribe-stream"
cp "$WORK/tinyasr/target/release/transcribe" "$BIN_DIR/transcribe"

# ---- 3. models -------------------------------------------------------------
fetch() { # url out
  local url="$1" out="$2"
  [ -s "$out" ] && { echo "[setup] cached: $out"; return; }
  echo "[setup] downloading $url"
  curl -L --fail -sS -o "$out.gz" "$url"
  gunzip "$out.gz"
}
fetch "$FA_URL"  "$MODELS_DIR/fa.tzf"
fetch "$VAD_URL" "$MODELS_DIR/silero_vad.onnx"

# ---- 4. smoke test ---------------------------------------------------------
echo "[setup] smoke test: 1s of silence through transcribe-stream"
head -c 32000 /dev/zero > "$WORK/silence.pcm"
python3 - "$BIN_DIR/transcribe-stream" "$MODELS_DIR" "$WORK" <<'PY'
import struct, subprocess, sys, os
bin_, models, work = sys.argv[1], sys.argv[2], sys.argv[3]
pcm = open(os.path.join(work, 'silence.pcm'), 'rb').read()
p = subprocess.Popen([bin_, f"{models}/fa.tzf", f"{models}/silero_vad.onnx", "fa"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
p.stdin.write(struct.pack('<I', len(pcm))); p.stdin.write(pcm)
p.stdin.close()
line = p.stdout.readline()
assert b'"final":true' in line, line
print("[setup] OK —", line.decode().strip()[:100])
PY

echo "[setup] done:"
echo "  binary: $BIN_DIR/transcribe-stream"
echo "  models: $MODELS_DIR/{fa.tzf,silero_vad.onnx}"
