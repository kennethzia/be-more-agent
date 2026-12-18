#!/usr/bin/env bash
# =========================================================================
#  Be More Agent - full install for NVIDIA Jetson Orin Nano (Super) 8GB
#  Target: JetPack 6.2.x (L4T R36, Ubuntu 22.04). JetPack 7 (R39) is detected and allowed,
#  but Ollama/whisper.cpp on it are less battle-tested - see README_JETSON.md.
#
#  Run from the project folder on the Jetson:   bash jetson/setup_jetson.sh
#  Options:
#    --no-kiosk     don't install the boot-straight-into-the-robot service
#    --no-swap      don't create the 8 GB swap file
#    --no-models    don't pull Ollama models (do it later with: ollama pull <model>)
#    --no-power     leave the power mode alone (default: switch to MAXN_SUPER)
#  Safe to re-run: every step checks what is already done.
# =========================================================================
set -uo pipefail

KIOSK=1; SWAP=1; MODELS=1; POWER=1
for a in "$@"; do
  case "$a" in
    --no-kiosk) KIOSK=0 ;; --no-swap) SWAP=0 ;; --no-models) MODELS=0 ;; --no-power) POWER=0 ;;
    -h|--help) sed -n 2,15p "$0"; exit 0 ;;
    *) echo "Unknown option: $a"; exit 1 ;;
  esac
done

BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$BASE_DIR"
LOG="$BASE_DIR/jetson/install.log"
exec > >(tee -a "$LOG") 2>&1

G='\033[0;32m'; Y='\033[1;33m'; R='\033[0;31m'; N='\033[0m'
step() { echo -e "\n${G}==> $*${N}"; }
warn() { echo -e "${Y}[!] $*${N}"; }
die()  { echo -e "${R}[x] $*${N}"; exit 1; }

echo "=== Be More Agent Jetson install: $(date) ==="

# ---------------------------------------------------------------- 0. sanity checks
step "[0/11] Checking hardware and JetPack"
[ -f /etc/nv_tegra_release ] || die "This is not a Jetson (no /etc/nv_tegra_release). Use setup.sh instead."
[ "$(id -u)" -ne 0 ] || die "Run as your normal user (not root). The script uses sudo when it needs to."
L4T_MAJOR=$(sed -n 's/^# R\([0-9]*\).*/\1/p' /etc/nv_tegra_release)
echo "Model:  $(tr -d '\0' < /proc/device-tree/model 2>/dev/null)"
echo "L4T:    $(head -1 /etc/nv_tegra_release)"
case "$L4T_MAJOR" in
  36) echo "JetPack 6 detected - supported." ;;
  38|39) warn "JetPack 7 detected (R$L4T_MAJOR). Allowed, but if Ollama or the whisper CUDA build fails, JetPack 6.2.x is the proven path." ;;
  *) die "L4T R$L4T_MAJOR is too old (need JetPack 6+, L4T R36). Reflash with JetPack 6.2.x." ;;
esac
MEM_GB=$(awk '/MemTotal/ {printf "%d", $2/1024/1024+0.5}' /proc/meminfo)
echo "Memory: ${MEM_GB} GB"
[ "$MEM_GB" -ge 7 ] || warn "Less than 8 GB RAM - pick a smaller model (e.g. gemma3:1b) in config.json."
FREE_GB=$(df -BG --output=avail "$BASE_DIR" | tail -1 | tr -dc 0-9)
[ "${FREE_GB:-0}" -ge 15 ] || warn "Only ${FREE_GB} GB free disk. Models + build need ~15 GB; an NVMe SSD is strongly recommended."
sudo -v || die "sudo is required."
# keep the password fresh for the whole 20-40 minute install (sudo forgets it after 15 minutes)
( while kill -0 "$$" 2>/dev/null; do sudo -n true 2>/dev/null; sleep 50; done ) &

# ---------------------------------------------------------------- 1. power mode
step "[1/11] Power mode"
if [ "$POWER" = 1 ] && command -v nvpmodel >/dev/null; then
  MODE_ID=$(grep -oP 'POWER_MODEL ID=\K[0-9]+(?= NAME=MAXN_SUPER)' /etc/nvpmodel.conf 2>/dev/null | head -1)
  [ -z "$MODE_ID" ] && MODE_ID=$(grep -oP 'POWER_MODEL ID=\K[0-9]+(?= NAME=MAXN)' /etc/nvpmodel.conf 2>/dev/null | head -1)
  if [ -n "$MODE_ID" ]; then
    echo "NO" | sudo nvpmodel -m "$MODE_ID" || warn "nvpmodel could not switch modes (a reboot may be needed)."
  else
    warn "MAXN_SUPER not found in /etc/nvpmodel.conf - is the Super firmware installed? Leaving power mode as is."
  fi
  sudo nvpmodel -q 2>/dev/null | head -2
else
  echo "Skipped."
fi

# ---------------------------------------------------------------- 2. system packages
step "[2/11] System packages (apt)"
# Ubuntu's automatic updater often runs right after first boot: wait for it instead of failing
echo 'DPkg::Lock::Timeout "1800";' | sudo tee /etc/apt/apt.conf.d/99be-more-agent-wait >/dev/null
apt_busy() { sudo fuser /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock >/dev/null 2>&1; }
if apt_busy; then
  echo "Ubuntu is installing updates - waiting for it to finish (up to 30 minutes)..."
  for _ in $(seq 180); do apt_busy || break; sleep 10; done
fi
sudo apt-get update
sudo apt-get install -y \
  python3-venv python3-dev python3-pip python3-tk \
  portaudio19-dev libasound2-dev alsa-utils \
  cmake build-essential git curl wget ca-certificates \
  espeak-ng ffmpeg v4l-utils gstreamer1.0-tools xterm \
  xinit xserver-xorg-legacy openbox unclutter x11-xserver-utils \
  libgl1 libglib2.0-0 \
  || die "apt install failed - see $LOG"
sudo usermod -aG audio,video,render,input "$USER" || true

# CUDA compiler for the whisper.cpp GPU build
export PATH="/usr/local/cuda/bin:$PATH"
if ! command -v nvcc >/dev/null; then
  warn "nvcc (CUDA toolkit) not found - installing nvidia-jetpack (large download, several GB)."
  sudo apt-get install -y nvidia-jetpack || warn "Could not install the CUDA toolkit; whisper.cpp will build CPU-only."
fi
command -v nvcc >/dev/null && nvcc --version | tail -1

# ---------------------------------------------------------------- 3. swap
step "[3/11] Swap"
SWAP_MB=$(awk '/SwapTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$SWAP" = 1 ] && [ ! -f /swapfile ]; then
  echo "Creating 8 GB /swapfile (protects against out-of-memory when the LLM and vision model are busy)..."
  sudo fallocate -l 8G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile \
    && (grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null) \
    || warn "Swap file creation failed."
else
  echo "Swap present (${SWAP_MB} MB) or skipped."
fi

# ---------------------------------------------------------------- 4. Ollama
step "[4/11] Ollama (LLM server, GPU)"
if ! command -v ollama >/dev/null; then
  curl -fsSL https://ollama.com/install.sh | sh || die "Ollama install failed."
fi
sudo mkdir -p /etc/systemd/system/ollama.service.d
sudo tee /etc/systemd/system/ollama.service.d/be-more-agent.conf >/dev/null <<'CONF'
[Service]
# One model at a time and no parallel requests: keeps the 8 GB shared memory free for whisper + the GUI
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_NUM_PARALLEL=1"
CONF
sudo systemctl daemon-reload
sudo systemctl enable --now ollama
sudo systemctl restart ollama
for i in $(seq 1 20); do curl -fs http://127.0.0.1:11434/api/version >/dev/null && break; sleep 1; done
curl -fs http://127.0.0.1:11434/api/version && echo || warn "Ollama API not answering yet."

if [ "$MODELS" = 1 ]; then
  MODELS_TO_PULL=$(python3 - <<'PY'
import json
c = json.load(open("config.json"))
o = c.get("platform_overrides", {}).get("jetson", {})
print(" ".join(sorted({o.get("text_model", c.get("text_model")), o.get("vision_model", c.get("vision_model"))})))
PY
)
  for m in $MODELS_TO_PULL; do echo "Pulling $m ..."; ollama pull "$m" || warn "Could not pull $m"; done
fi

# ---------------------------------------------------------------- 5. Python env
step "[5/11] Python environment (venv-jetson)"
# A separate venv: the 'venv' folder copied from Windows can't run on Linux.
[ -d venv-jetson ] || python3 -m venv venv-jetson
# shellcheck disable=SC1091
source venv-jetson/bin/activate
pip install --upgrade pip wheel
pip install --no-cache-dir --force-reinstall sounddevice
pip install numpy scipy onnxruntime ollama ddgs av Pillow opencv-python-headless piper-tts \
  icalendar recurring-ical-events \
  || die "pip install failed - see $LOG"
# openwakeword pulls in tflite-runtime on Linux, which we don't use (agent.py uses ONNX).
pip install openwakeword || { warn "openwakeword full install failed; installing without tflite."; \
  pip install --no-deps openwakeword && pip install tqdm scikit-learn requests; }
# Recognising children's voices (profiles.py). Optional: everything else works without it.
pip install sherpa-onnx || warn "sherpa-onnx failed to install - Claudette won't recognise voices (names still work)."
mkdir -p voices
[ -s voices/wespeaker_en_voxceleb_resnet34.onnx ] || wget -O voices/wespeaker_en_voxceleb_resnet34.onnx \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx \
  || warn "Couldn't download the voice-recognition model."
python -c "import openwakeword.utils as u; u.download_models(model_names=['hey_jarvis'])" \
  || warn "Couldn't download openwakeword feature models (needs internet)."
deactivate

# ---------------------------------------------------------------- 6. whisper.cpp (CUDA)
step "[6/11] whisper.cpp speech-to-text (CUDA build)"
if [ ! -x whisper.cpp/build-jetson/bin/whisper-cli ] || [ ! -x whisper.cpp/build-jetson/bin/whisper-server ]; then
  [ -f whisper.cpp/source/CMakeLists.txt ] || git clone --depth 1 https://github.com/ggml-org/whisper.cpp.git whisper.cpp/source
  CUDA_FLAG="-DGGML_CUDA=OFF"; command -v nvcc >/dev/null && CUDA_FLAG="-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=87"
  # shellcheck disable=SC2086
  cmake -S whisper.cpp/source -B whisper.cpp/build-jetson -DCMAKE_BUILD_TYPE=Release $CUDA_FLAG \
        -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=ON \
    && cmake --build whisper.cpp/build-jetson -j4 --config Release --target whisper-cli whisper-server \
    || die "whisper.cpp build failed - see $LOG"
fi
mkdir -p whisper.cpp/models
[ -s whisper.cpp/models/ggml-base.en.bin ] || wget -O whisper.cpp/models/ggml-base.en.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin

# ---------------------------------------------------------------- 7. Piper TTS
step "[7/11] Piper text-to-speech"
# piper-tts (Python, installed above) keeps the voice loaded; the binary is the fallback.
if [ ! -x piper-linux/piper ]; then
  mkdir -p piper-linux
  wget -O /tmp/piper.tar.gz https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_aarch64.tar.gz \
    && tar -xzf /tmp/piper.tar.gz -C piper-linux --strip-components=1 && rm -f /tmp/piper.tar.gz \
    || warn "Piper binary download failed (OK if piper-tts works)."
fi
mkdir -p piper voices
[ -s piper/en_GB-semaine-medium.onnx ] || wget -O piper/en_GB-semaine-medium.onnx \
  https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_GB/semaine/medium/en_GB-semaine-medium.onnx
[ -s piper/en_GB-semaine-medium.onnx.json ] || wget -O piper/en_GB-semaine-medium.onnx.json \
  https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_GB/semaine/medium/en_GB-semaine-medium.onnx.json

# British English female voice used by config.json (falls back to semaine if missing)
bash tools/get_voice.sh cori || warn "Could not download the cori voice; the semaine voice will be used."

# ---------------------------------------------------------------- 8. audio
step "[8/11] Audio (USB mic + speaker)"
bash jetson/audio_setup.sh --auto || warn "Audio setup needs attention - run: bash jetson/audio_setup.sh"

# ---------------------------------------------------------------- 9. camera
step "[9/11] Camera"
CAM_LIST=$(v4l2-ctl --list-devices 2>/dev/null || true)
echo "$CAM_LIST"
CAM_MODE=auto; CAM_INDEX=0
# A USB camera's line has "(usb-..." (even when its name says IMX, e.g. "U20CAM-IMX662");
# a ribbon (CSI) camera shows as "vi-output". "NVIDIA Tegra Video Input" is always there - ignore it.
if echo "$CAM_LIST" | grep -q '(usb-'; then
  CAM_MODE=webcam
  CAM_INDEX=$(echo "$CAM_LIST" | grep -A3 '(usb-' | grep -oP '/dev/video\K[0-9]+' | head -1)
elif echo "$CAM_LIST" | grep -qi 'vi-output'; then
  CAM_MODE=csi
fi
echo "Camera mode: $CAM_MODE (index ${CAM_INDEX:-0})"
CAM_MODE="$CAM_MODE" CAM_INDEX="${CAM_INDEX:-0}" python3 - <<'PY'
import json, os
p = "config.json"; c = json.load(open(p))
j = c.setdefault("platform_overrides", {}).setdefault("jetson", {})
j["camera"] = os.environ["CAM_MODE"]; j["webcam_index"] = int(os.environ["CAM_INDEX"])
json.dump(c, open(p, "w"), indent=2); open(p, "a").write("\n")
PY

# ---------------------------------------------------------------- 10. kiosk boot
step "[10/11] Boot straight into the robot (kiosk)"
chmod +x start_agent.sh jetson/*.sh
if [ "$KIOSK" = 1 ]; then
  bash jetson/kiosk_on.sh || warn "Kiosk setup failed - run: bash jetson/kiosk_on.sh"
else
  echo "Skipped (run 'bash jetson/kiosk_on.sh' later)."
fi

# ---------------------------------------------------------------- 11. health check
step "[11/11] Health check"
bash jetson/doctor.sh || true

echo -e "\n${G}Install finished.${N} Log: $LOG"
echo "Next: reboot (sudo reboot). With kiosk on, the robot starts by itself."
echo "Without kiosk:  ./start_agent.sh"
