#!/usr/bin/env bash
# One-time setup for the What If Dug renderer (safe to re-run).
set -e
cd "$(dirname "$0")"
pip install -q --break-system-packages kokoro-onnx soundfile numpy pillow >/dev/null 2>&1 || pip install -q kokoro-onnx soundfile numpy pillow
mkdir -p models
base=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
[ -s models/kokoro-v1.0.onnx ] || curl -sL -o models/kokoro-v1.0.onnx $base/kokoro-v1.0.onnx
[ -s models/voices-v1.0.bin ] || curl -sL -o models/voices-v1.0.bin $base/voices-v1.0.bin
command -v ffmpeg >/dev/null || { echo "ffmpeg missing"; exit 1; }
echo "setup ok"
