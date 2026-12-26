#!/data/data/com.termux/files/usr/bin/bash
# Install magent-voice into an isolated venv inside Termux. Does not touch other projects.
# Verified assumptions (from PyPI/Termux repos, NOT yet executed on a phone):
#   Termux ships Python 3.14 + python-onnxruntime + espeak-ng;
#   sherpa-onnx publishes cp314 android_24_arm64_v8a wheels.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

echo "[1/6] Termux packages: live mic (PulseAudio), ONNX Runtime, espeak-ng phonemizer"
pkg update -y || true
pkg install -y python python-onnxruntime espeak-ng pulseaudio termux-api

echo "[2/6] Start local PulseAudio with Android SLES capture module"
pulseaudio --start --exit-idle-time=-1 2>/dev/null || true
pactl load-module module-sles-source 2>/dev/null || true

echo "[3/6] Isolated Python venv with access to Termux system site-packages"
if [ ! -d .venv ]; then
  python -m venv --system-site-packages .venv
fi
.venv/bin/pip install --upgrade pip

echo "[4/6] Install sherpa-onnx (Android arm64 wheel) + pure-Python magent-voice"
.venv/bin/pip install "sherpa-onnx>=2.0.0,<3"
# piper-tts is optional on Termux: sherpa-onnx + `espeak-ng` already do phonemization + VITS.
.venv/bin/pip install --no-deps -e . || true
.venv/bin/pip install --no-deps pathvalidate || true

echo "[5/6] Download local models once (offline afterwards)"
.venv/bin/magent-voice install
.venv/bin/magent-voice models

echo "[6/6] Quick offline check"
.venv/bin/magent-voice say "سلام من ام جنت هستم" || true

echo "Done. Start the local voice service (needed for the chat-box mic button + Orb):"
echo "  .venv/bin/magent-voice serve"
echo "Or one-shot test:"
echo "  .venv/bin/magent-voice say 'سلام، من ام‌جنت هستم' --orb"
