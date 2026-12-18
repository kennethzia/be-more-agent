#!/usr/bin/env bash
# Keeps Claudette's speaker and microphone right while the Jetson starts up.
# Started in the background by kiosk_session.sh. At boot the monitor's (HDMI/DisplayPort) sound can
# show up seconds after the robot starts, so instead of checking once this watches for ~2 minutes:
#   - turns the monitor's sound card on if PulseAudio switched it "off"
#   - resets the display once if the monitor's audio details (ELD) never arrived
#   - makes the USB speaker (else the monitor) the default, and moves sounds already playing to it
#   - makes the USB microphone the default input
# What it does is written to audio_watch.log next to robot.log.
cd "$(dirname "$0")/.." || exit 1
LOG=audio_watch.log
log() { echo "$(date '+%H:%M:%S') $*" >> "$LOG"; }
: > "$LOG"
command -v pactl >/dev/null || { log "no pactl - nothing to do"; exit 0; }
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

reset_done=0
ok_since=0
for i in $(seq 1 60); do                     # 60 x 2 s = 2 minutes
  if ! pactl info >/dev/null 2>&1; then log "waiting for PulseAudio"; sleep 2; continue; fi

  monitor=0; grep -qs 'monitor_present[[:space:]]*1' /proc/asound/card*/eld* && monitor=1
  eld_ok=0;  grep -qs 'eld_valid[[:space:]]*1' /proc/asound/card*/eld* && eld_ok=1

  # Monitor connected but the driver never sent its audio details: reset the display once
  if [ $monitor = 1 ] && [ $eld_ok = 0 ] && [ $reset_done = 0 ] && [ "$i" -ge 3 ] && [ -n "$DISPLAY" ]; then
    out=$(xrandr 2>/dev/null | awk '/ connected/ {print $1; exit}')
    mode=$(xrandr 2>/dev/null | awk '/\*/ {print $1; exit}')
    if [ -n "$out" ] && [ -n "$mode" ]; then
      log "monitor audio not ready - resetting $out ($mode)"
      xrandr --output "$out" --off; sleep 2; xrandr --output "$out" --mode "$mode"; sleep 2
    fi
    reset_done=1
  fi

  sinks=$(pactl list short sinks 2>/dev/null)
  sink=$(echo "$sinks" | awk '/usb/ {print $2; exit}')
  if [ -z "$sink" ] && [ $monitor = 1 ] && ! echo "$sinks" | grep -q hdmi; then
    card=$(pactl list short cards 2>/dev/null | awk '/hda/ {print $2; exit}')
    [ -n "$card" ] && pactl set-card-profile "$card" output:hdmi-stereo 2>/dev/null && log "turned on $card"
    sinks=$(pactl list short sinks 2>/dev/null)
  fi
  [ -z "$sink" ] && sink=$(echo "$sinks" | awk '/hdmi/ {print $2; exit}')

  if [ -n "$sink" ]; then
    if [ "$(pactl get-default-sink 2>/dev/null)" != "$sink" ]; then
      pactl set-default-sink "$sink" && log "speaker: $sink"
      pactl suspend-sink "$sink" 0 2>/dev/null
      for s in $(pactl list short sink-inputs 2>/dev/null | awk '{print $1}'); do
        pactl move-sink-input "$s" "$sink" 2>/dev/null && log "moved sound $s to the speaker"
      done
    fi
    if pactl list short modules 2>/dev/null | grep -q suspend-on-idle; then
      pactl unload-module module-suspend-on-idle 2>/dev/null && log "speaker kept awake"
    fi
  fi

  src=$(pactl list short sources 2>/dev/null | awk '/usb/ && !/monitor/ {print $2; exit}')
  if [ -n "$src" ] && [ "$(pactl get-default-source 2>/dev/null)" != "$src" ]; then
    pactl set-default-source "$src" && log "microphone: $src"
  fi

  # Done once the speaker has stayed right for 20 s (a monitor speaker can appear late)
  if [ -n "$sink" ] && { [ $monitor = 0 ] || echo "$sink" | grep -q -e hdmi -e usb; }; then
    ok_since=$((ok_since + 1)); [ $ok_since -ge 10 ] && { log "all set"; exit 0; }
  else
    ok_since=0
  fi
  sleep 2
done
log "gave up after 2 minutes: default speaker is $(pactl get-default-sink 2>/dev/null)"
