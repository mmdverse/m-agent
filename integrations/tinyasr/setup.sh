#!/usr/bin/env bash
# TinyASR dictation engine — one-shot setup for m-agent.
#
#   bash integrations/tinyasr/setup.sh
#
# What it does:
#   1. x86_64 Linux: copies the prebuilt 1.4 MB binary from the repo — no
#      compiler, no clone. Other platforms: clone upstream tinyasr (pinned
#      commit), drop our CLI bins in, build with rustup stable.
#   2. Downloads the Persian ASR pack (fa.tzf, ~34 MiB) + Silero VAD (~2 MiB)
#      from HuggingFace into data/models/tinyasr/ (gitignored).
#   3. Smoke test: 1 s of silence through the streaming binary.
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
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# ---- 1. binary: prebuilt when the platform matches -------------------------
# x86_64 Linux needs NO compiler at all — we ship the 1.4 MB binary in the repo.
# Anything else (arm64, Termux, musl) falls back to a full source build below.
BIN=""
if [ "$(uname -s)" = "Linux" ] && [ "$(uname -m)" = "x86_64" ] \
   && [ -x "$ROOT/integrations/tinyasr/prebuilt/transcribe-stream-linux-x86_64" ]; then
  cp "$ROOT/integrations/tinyasr/prebuilt/transcribe-stream-linux-x86_64" "$BIN_DIR/transcribe-stream"
  BIN="$BIN_DIR/transcribe-stream"
  echo "[setup] using prebuilt linux-x86_64 binary (no compiler needed)"
fi

if [ -z "$BIN" ]; then
  # ---- 2. rustup stable (source-build path only) -------------------------
  if ! command -v cargo >/dev/null 2>&1 && [ ! -x "$HOME/.cargo/bin/cargo" ]; then
    echo "[setup] installing rustup (stable toolchain)..."
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable --profile minimal
  fi
  export PATH="$HOME/.cargo/bin:$PATH"
  echo "[setup] cargo: $(cargo --version)"

  # ---- 3. clone + build ----------------------------------------------------
  # Full-history clone of upstream is >1 GB (giant pack); we only ever need the
  # pinned commit's build sources: shallow + blobless + sparse (src/include/web)
  # ≈ 7 MB.
  echo "[setup] fetching tinyasr @ ${TINYASR_REF:0:8} (shallow+sparse, ~7 MB) ..."
  git init --quiet "$WORK/tinyasr"
  git -C "$WORK/tinyasr" remote add origin https://github.com/dkaraush/tinyasr.git
  git -C "$WORK/tinyasr" sparse-checkout init --cone
  git -C "$WORK/tinyasr" sparse-checkout set src include web
  git -C "$WORK/tinyasr" fetch --quiet --depth 1 --filter=blob:none origin "$TINYASR_REF"
  git -C "$WORK/tinyasr" checkout --quiet --detach FETCH_HEAD
  mkdir -p "$WORK/tinyasr/src/bin"
  cp "$ROOT/integrations/tinyasr/src/transcribe.rs" "$WORK/tinyasr/src/bin/transcribe.rs"
  cp "$ROOT/integrations/tinyasr/src/transcribe-stream.rs" "$WORK/tinyasr/src/bin/transcribe-stream.rs"

  echo "[setup] building release binaries (a few minutes)..."
  cargo build --release --manifest-path "$WORK/tinyasr/Cargo.toml" --bins
  cp "$WORK/tinyasr/target/release/transcribe-stream" "$BIN_DIR/transcribe-stream"
  cp "$WORK/tinyasr/target/release/transcribe" "$BIN_DIR/transcribe"
fi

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
import struct, subprocess, sys, os, json
bin_, models, work = sys.argv[1], sys.argv[2], sys.argv[3]
pcm = open(os.path.join(work, 'silence.pcm'), 'rb').read()
p = subprocess.Popen([bin_, f"{models}/fa.tzf", f"{models}/silero_vad.onnx", "fa"],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
p.stdin.write(struct.pack('<I', len(pcm))); p.stdin.write(pcm)
p.stdin.close()
final = None
for _ in range(1000):                       # one line per message; wait for the final one
    line = p.stdout.readline()
    if not line: break
    if b'"final":true' in line: final = line
p.wait(timeout=10)
assert final, "no final line from transcribe-stream"
print("[setup] OK —", final.decode().strip()[:100])
PY

echo "[setup] done:"
echo "  binary: $BIN_DIR/transcribe-stream"
echo "  models: $MODELS_DIR/{fa.tzf,silero_vad.onnx}"
