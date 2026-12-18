#!/usr/bin/env bash
# Linux/Jetson version of get_voice.ps1:  bash tools/get_voice.sh [cori|jenny|alba]
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:-cori}" in
  cori) v=cori/medium/en_GB-cori-medium ;; jenny) v=jenny_dioco/medium/en_GB-jenny_dioco-medium ;;
  alba) v=alba/medium/en_GB-alba-medium ;; *) echo "Choose cori, jenny or alba"; exit 1 ;;
esac
mkdir -p voices; n=$(basename "$v")
for ext in onnx onnx.json; do
  [ -s "voices/$n.$ext" ] || wget -O "voices/$n.$ext" "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/$v.$ext"
done
echo "Done: voices/$n.onnx"
