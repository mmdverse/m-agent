#!/usr/bin/env bash
# Isolated CLI launcher: puts magent-voice's matching libonnxruntime.so (1.28.2)
# first on LD_LIBRARY_PATH for sherpa-onnx's Android arm64 wheel, without
# changing Termux system libs used by other projects.
HERE="$(cd "$(dirname "$0")" && pwd)"
if [[ -f "$HERE/lib/libonnxruntime.so" ]]; then
  export LD_LIBRARY_PATH="$HERE/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
exec "$HERE/.venv/bin/magent-voice" "$@"
