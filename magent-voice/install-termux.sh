#!/data/data/com.termux/files/usr/bin/bash
# Install magent-voice into an isolated venv inside Termux and start the local
# voice service used by the chat-box mic button + SignalOrb. Does not touch other projects.
# Verified assumptions (from PyPI/Termux repos, NOT yet executed on a phone):
#   Termux ships Python 3.14 + python-onnxruntime + espeak-ng;
#   sherpa-onnx publishes cp314 android_24_arm64_v8a wheels.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
if [ -f "$HERE/lib/libonnxruntime.so" ]; then
  export LD_LIBRARY_PATH="$HERE/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi

echo "[1/7] Termux packages: live mic (PulseAudio), ONNX Runtime, espeak-ng phonemizer"
pkg update -y || true
pkg install -y python python-onnxruntime pulseaudio termux-api
# Termux termux-main ships `espeak` (espeak-ng 1.52), not `espeak-ng`.
pkg install -y espeak || pkg install -y espeak-ng || true

echo "[2/7] Start local PulseAudio with Android SLES capture module"
pulseaudio --start --exit-idle-time=-1 2>/dev/null || true
pactl load-module module-sles-source 2>/dev/null || true
pactl load-module module-sles-sink 2>/dev/null || true

echo "[3/7] Isolated Python venv with access to Termux system site-packages"
if [ ! -d .venv ]; then
  python -m venv --system-site-packages .venv
fi
.venv/bin/pip install --upgrade pip

echo "[4/7] Install sherpa-onnx (Android arm64 wheel) + pure-Python magent-voice"
.venv/bin/pip install "sherpa-onnx>=2.0.0,<3"
# sherpa-onnx's Android wheel needs OrtGetApiBase@VERS_1.28.2; Termux's system
# onnxruntime exports a newer version. Install matching libonnxruntime.so locally.
.venv/bin/python -c "from magent_voice.models import install_ort, is_android_arm64; print(install_ort() if is_android_arm64() else 'ORT: using system runtime')"
# piper-tts is optional on Termux: sherpa-onnx + `espeak` already do phonemization + VITS.
.venv/bin/pip install --no-deps -e . || true
.venv/bin/pip install --no-deps pathvalidate || true

echo "[5/7] Download local models once (offline afterwards)"
./magent-voice.sh install
./magent-voice.sh models

echo "[6/7] Enable local voice service launcher (chat-box mic button + Orb)"
chmod +x "$HERE/start-voice.sh"

# Termux:Boot hook (optional); never overwrite an existing file of another project.
BOOT_DIR="$HOME/.termux/boot"
if [ -d "$BOOT_DIR" ] || command -v termux-boot >/dev/null 2>&1; then
  mkdir -p "$BOOT_DIR"
  if [ ! -e "$BOOT_DIR/magent-voice.sh" ]; then
    cat > "$BOOT_DIR/magent-voice.sh" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
pulseaudio --start --exit-idle-time=-1 2>/dev/null || true
pactl load-module module-sles-source 2>/dev/null || true
pactl load-module module-sles-sink 2>/dev/null || true
nohup "$HERE/start-voice.sh" > "$HERE/voice-service.log" 2>&1 &
EOF
    chmod +x "$BOOT_DIR/magent-voice.sh"
    echo "Termux:Boot hook registered: $BOOT_DIR/magent-voice.sh"
  else
    echo "Existing Termux:Boot hook kept untouched: $BOOT_DIR/magent-voice.sh"
  fi
fi

echo "[7/7] Start local voice service now (ws://127.0.0.1:8766/voice-events)"
bash "$HERE/ensure-service.sh" || true

echo "Done. Commands:"
echo "  $HERE/start-voice.sh        # start/restart voice service (mic button + Orb)"
echo "  pkill -f 'magent-voice serve'  # stop voice service"
echo "  ./magent-voice.sh say 'سلام من ام جنت هستم' --orb"
