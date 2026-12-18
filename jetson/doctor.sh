#!/usr/bin/env bash
# Health check for Be More Agent on a Jetson. Run any time:  bash jetson/doctor.sh
# Tests each piece on its own (LLM, speech-to-text, voice, audio, camera) and times them.
cd "$(dirname "$0")/.." || exit 1
FAILS=0; WARNS=0
ok()   { echo -e "  \033[0;32m[OK]\033[0m   $*"; }
warn() { echo -e "  \033[1;33m[WARN]\033[0m $*"; WARNS=$((WARNS+1)); }
bad()  { echo -e "  \033[0;31m[FAIL]\033[0m $*"; FAILS=$((FAILS+1)); }
cfg()  { python3 -c "
import json,sys; c=json.load(open('config.json')); o=c.get('platform_overrides',{}).get('jetson',{})
v=o.get('$1', c.get('$1', '$2')); print(json.dumps(v) if isinstance(v,(list,dict,bool)) or v is None else v)"; }
PY=venv-jetson/bin/python

echo "== System"
[ -f /etc/nv_tegra_release ] && ok "$(head -1 /etc/nv_tegra_release | cut -c1-60)" || bad "Not a Jetson"
command -v nvpmodel >/dev/null && ok "Power mode: $(sudo -n nvpmodel -q 2>/dev/null | head -1 || nvpmodel -q 2>/dev/null | head -1)"
free -h | awk '/Mem|Swap/ {printf "  [..]   %s total %s, available %s\n", $1, $2, $7}'
avail=$(df -BG --output=avail . | tail -1 | tr -dc 0-9); [ "${avail:-0}" -ge 5 ] && ok "Disk free: ${avail} GB" || warn "Disk free: ${avail} GB"

echo "== Python environment"
if [ -x "$PY" ]; then
  out=$($PY -c "
import importlib
for m in ['tkinter','sounddevice','numpy','scipy','openwakeword','onnxruntime','ollama','ddgs','av','PIL','cv2','piper']:
    try: importlib.import_module(m); print('ok', m)
    except Exception as e: print('bad', m, str(e)[:80])" 2>&1)
  nbad=$(echo "$out" | grep -c '^bad')
  if [ "$nbad" -gt 0 ]; then echo "$out" | grep '^bad' | sed 's/^bad /  [FAIL] import /'; FAILS=$((FAILS+nbad)); fi
  ok "Imports: $(echo "$out" | grep -c '^ok')/12"
else
  bad "venv-jetson missing - run jetson/setup_jetson.sh"
fi

echo "== LLM (Ollama)"
MODEL=$(cfg text_model gemma3:1b); VMODEL=$(cfg vision_model moondream)
if curl -fs http://127.0.0.1:11434/api/version >/dev/null; then
  ok "Ollama running ($(curl -fs http://127.0.0.1:11434/api/version))"
  for m in $(echo "$MODEL $VMODEL" | tr ' ' '\n' | sort -u); do
    ollama list 2>/dev/null | awk '{print $1}' | grep -qx "$m" || ollama list 2>/dev/null | awk '{print $1}' | grep -qx "$m:latest" \
      && ok "Model present: $m" || bad "Model missing: $m  (ollama pull $m)"
  done
  t0=$(date +%s.%N)
  r=$(curl -fs http://127.0.0.1:11434/api/generate -d "{\"model\":\"$MODEL\",\"prompt\":\"Say hello to a child in five words.\",\"stream\":false,\"keep_alive\":-1}")
  t1=$(date +%s.%N)
  if [ -n "$r" ]; then
    echo "$r" | python3 -c "
import json,sys; d=json.load(sys.stdin); ec=d.get('eval_count',0); ed=d.get('eval_duration',1)/1e9
print(f'  [..]   Reply: {d.get(\"response\",\"\").strip()[:70]!r}  ({ec/ed:.1f} tokens/s)')"
    ok "LLM round trip $(awk "BEGIN{printf \"%.1f\", $t1-$t0}") s (first call includes loading the model)"
    ollama ps 2>/dev/null | grep -q 'GPU' && ok "Running on GPU: $(ollama ps | grep -o '[0-9]*% GPU' | head -1)" || warn "Model may be running on CPU - check 'ollama ps'"
  else
    bad "LLM did not answer"
  fi
else
  bad "Ollama not running (sudo systemctl start ollama)"
fi

echo "== Speech-to-text (whisper.cpp)"
WB=$(cfg whisper_bin whisper.cpp/build-jetson/bin/whisper-cli); WM=$(cfg whisper_model whisper.cpp/models/ggml-base.en.bin)
if [ -x "$WB" ]; then
  ok "whisper-cli: $WB"
  ldd "$WB" 2>/dev/null | grep -qiE 'cublas|cudart|ggml-cuda' && ok "Built with CUDA" || warn "CPU-only build (slower) - is nvcc installed?"
  [ -s "$WM" ] && ok "Model: $WM" || bad "Missing model $WM"
  if [ -s input.wav ] && [ -s "$WM" ]; then
    t0=$(date +%s.%N); txt=$("$WB" -m "$WM" -l en -nt -f input.wav 2>/dev/null | tr -s ' \n' ' '); t1=$(date +%s.%N)
    ok "Transcribed last recording in $(awk "BEGIN{printf \"%.1f\", $t1-$t0}") s: '${txt:0:60}'"
  fi
else
  bad "whisper-cli not built ($WB)"
fi

echo "== Voice (Piper)"
VM=$(cfg voice_model piper/en_GB-semaine-medium.onnx)
[ -s "$VM" ] && ok "Voice: $VM" || bad "Missing voice $VM"
if [ -x "$PY" ] && [ -s "$VM" ]; then
  $PY - "$VM" <<'PYX' 2>/dev/null && ok "In-process Piper works (voice stays loaded)" || warn "piper-tts not working; the binary will be used (slower between sentences)"
import sys, time
from piper import PiperVoice
t=time.time(); v=PiperVoice.load(sys.argv[1], config_path=sys.argv[1]+".json"); load=time.time()-t
t=time.time()
if hasattr(v, "synthesize_stream_raw"): n=sum(len(b) for b in v.synthesize_stream_raw("Hello! I am ready to play."))
else: n=sum(len(c.audio_int16_bytes) for c in v.synthesize("Hello! I am ready to play."))
print(f"  [..]   load {load:.1f}s, sentence {time.time()-t:.2f}s, {n} bytes")
assert n > 0
PYX
fi

echo "== Audio"
if aplay -l 2>/dev/null | grep -qi usb; then ok "USB playback device found"
elif grep -qs 'CARD=HDA' "$HOME/.asoundrc"; then ok "Using the monitor's speakers (DisplayPort/HDMI audio)"
else warn "No USB speaker found (aplay -l) - or run: bash jetson/audio_setup.sh to use the monitor's speakers"; fi
arecord -l 2>/dev/null | grep -qi usb && ok "USB capture device found" || warn "No USB microphone found (arecord -l)"
[ -f "$HOME/.asoundrc" ] && ok "~/.asoundrc present ($(grep -o 'CARD=[^,]*' "$HOME/.asoundrc" | tr '\n' ' '))" || warn "No ~/.asoundrc - run: bash jetson/audio_setup.sh"
WW=$(cfg wake_word_model wakeword.onnx); [ -s "$WW" ] && ok "Wake word model: $WW" || bad "Missing wake word model $WW"

echo "== Camera ($(cfg camera auto))"
CAM=$(cfg camera auto)
if ls /dev/video* >/dev/null 2>&1; then
  ok "Video devices: $(ls /dev/video* | tr '\n' ' ')"
  if [ "$CAM" = "csi" ] || [ "$CAM" = "auto" ]; then
    timeout 15 gst-launch-1.0 -q -e nvarguscamerasrc sensor-id="$(cfg csi_sensor_id 0)" num-buffers=10 ! \
      'video/x-raw(memory:NVMM),width=1280,height=720,framerate=30/1' ! nvvidconv ! jpegenc ! \
      multifilesink location=/tmp/bma_cam.jpg >/dev/null 2>&1 && [ -s /tmp/bma_cam.jpg ] \
      && ok "CSI camera captured /tmp/bma_cam.jpg" || { [ "$CAM" = "csi" ] && bad "CSI capture failed" || warn "No CSI camera (fine if you use USB)"; }
  fi
  if [ "$CAM" = "webcam" ] || [ "$CAM" = "auto" ]; then
    $PY -c "
import cv2,sys; c=cv2.VideoCapture($(cfg webcam_index 0), cv2.CAP_V4L2)
f=None
for _ in range(10): ok,f=c.read()
c.release(); sys.exit(0 if f is not None and cv2.imwrite('/tmp/bma_cam.jpg', f) else 1)" 2>/dev/null \
      && ok "USB webcam captured /tmp/bma_cam.jpg" || { [ "$CAM" = "webcam" ] && bad "USB webcam capture failed" || warn "USB webcam capture failed"; }
  fi
else
  warn "No camera connected"
fi

echo "== Kiosk"
systemctl is-enabled be-more-agent.service >/dev/null 2>&1 && ok "Starts at boot ($(systemctl is-active be-more-agent.service))" || warn "Kiosk not enabled (bash jetson/kiosk_on.sh)"
[ -f parent_alerts.log ] && warn "parent_alerts.log has $(wc -l < parent_alerts.log) entr(y/ies) - worth a look"

echo; echo "Result: $FAILS failure(s), $WARNS warning(s)"
exit "$FAILS"
