#!/usr/bin/env bash
# Runs inside the X session that be-more-agent.service starts at boot.
cd "$(dirname "$0")/.." || exit 1

xset s off; xset s noblank; xset -dpms     # never blank the robot's face
openbox &                                  # tiny window manager so fullscreen behaves
sleep 1

# Wait up to 60 s for Ollama so the first question doesn't fail
for _ in $(seq 1 60); do curl -fs http://127.0.0.1:11434/api/version >/dev/null && break; sleep 1; done

# Sound: at boot the monitor's (HDMI/DisplayPort) speaker can appear seconds after we get here, and
# PulseAudio then falls back to the Jetson's built-in "analog" output, which has nothing plugged in.
# audio_watch.sh keeps fixing the speaker/microphone for ~2 minutes (log: audio_watch.log).
if command -v pactl >/dev/null; then
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  if [ ! -f "$HOME/.config/pulse/default.pa" ]; then  # keep the speaker awake across reboots
    mkdir -p "$HOME/.config/pulse"
    printf '.include /etc/pulse/default.pa\n.nofail\nunload-module module-suspend-on-idle\n' > "$HOME/.config/pulse/default.pa"
  fi
  bash jetson/audio_watch.sh &
  # Give it up to 25 s to find a real speaker so the start-up greeting is heard
  for _ in $(seq 1 25); do
    pactl get-default-sink 2>/dev/null | grep -q -e hdmi -e usb && break
    sleep 1
  done
  sleep 1                                  # let the monitor lock on to the audio before the greeting
fi

# shellcheck disable=SC1091
source venv-jetson/bin/activate
python agent.py
code=$?

if [ "$code" -eq 0 ]; then
  # A parent pressed Ctrl+Shift+Q: open a maintenance terminal. Closing it restarts the robot.
  xterm -fa Monospace -fs 12 -geometry 120x35 -title "Be More Agent - maintenance (close to restart robot)" \
        -e bash --login || sleep 5
fi
exit 0
