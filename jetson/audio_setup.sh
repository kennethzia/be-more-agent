#!/usr/bin/env bash
# Points the robot's audio at your USB mic + speaker by writing ~/.asoundrc.
# The agent always uses the "default" ALSA device, so this is all it needs.
#
#   bash jetson/audio_setup.sh            # interactive: shows cards, asks which to use
#   bash jetson/audio_setup.sh --auto     # pick the first USB playback + capture cards
#   bash jetson/audio_setup.sh --out Device --in Device   # by ALSA card id (see 'aplay -l')
#   bash jetson/audio_setup.sh --test     # play a test sound and record/play back 3 seconds
set -uo pipefail
#   bash jetson/audio_setup.sh --out HDA --out-dev 3   # a monitor's speakers (DisplayPort/HDMI audio)
# With no USB speaker, the monitor's speakers are used if the monitor reports it can play sound.
AUTO=0; OUT=""; OUT_DEV=""; IN=""; TEST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --auto) AUTO=1 ;; --test) TEST=1 ;;
    --out) OUT="$2"; shift ;; --in) IN="$2"; shift ;; --out-dev) OUT_DEV="$2"; shift ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac; shift
done

# "card 2: Device [USB PnP Sound Device], device 0: USB Audio [USB Audio]"  ->  Device
card_ids() { "$1" -l 2>/dev/null | sed -n 's/^card [0-9]*: \([^ ]*\) \[\(.*\)\], device.*/\1|\2/p' | sort -u; }
# A card is USB if the kernel says so (/proc/asound/<id>/usbid) or its device line mentions USB.
# (Speakerphones like "Anker PowerConf S3" don't have USB in their name.)
first_usb() {
  "$1" -l 2>/dev/null | grep '^card' | while IFS= read -r line; do
    id=$(echo "$line" | sed -n 's/^card [0-9]*: \([^ ]*\) .*/\1/p')
    if [ -e "/proc/asound/$id/usbid" ] || echo "$line" | grep -qi 'usb'; then echo "$id"; break; fi
  done
}

if [ "$TEST" = 1 ] && [ -z "$OUT$IN" ] && [ "$AUTO" = 0 ] && [ -f "$HOME/.asoundrc" ]; then
  :  # just run the test below with the existing config
else
  echo "Playback cards:"; card_ids aplay   | sed 's/|/  -  /; s/^/   /'
  echo "Capture cards:";  card_ids arecord | sed 's/|/  -  /; s/^/   /'
  [ -z "$OUT" ] && OUT=$(first_usb aplay)
  [ -z "$IN" ]  && IN=$(first_usb arecord)
  if [ -z "$OUT" ]; then
    # no USB speaker: use the monitor's speakers if a DisplayPort/HDMI monitor with audio is connected
    eld=$(grep -l 'monitor_present[[:space:]]*1' /proc/asound/card*/eld* 2>/dev/null | head -1)
    if [ -n "$eld" ]; then
      cardnum=$(echo "$eld" | sed -n 's#/proc/asound/card\([0-9]*\)/.*#\1#p')
      OUT=$(cat "/proc/asound/card$cardnum/id")
      [ -z "$OUT_DEV" ] && OUT_DEV=$(aplay -l 2>/dev/null | sed -n "s/^card $cardnum: .*, device \([0-9]*\): HDMI.*/\1/p" | head -1)
      echo "No USB speaker - using the monitor's speakers ($(grep monitor_name "$eld" | awk '{print $2}'), card $OUT device ${OUT_DEV:-0})."
    fi
  fi
  if [ "$AUTO" = 0 ]; then
    read -r -p "Speaker card id [${OUT:-none found}]: " a; [ -n "$a" ] && OUT="$a"
    read -r -p "Microphone card id [${IN:-none found}]: " a; [ -n "$a" ] && IN="$a"
  fi
  if [ -z "$OUT" ] || [ -z "$IN" ]; then
    echo "No USB speaker and/or microphone found. Plug them in and re-run this script."
    exit 1
  fi
  [ -f "$HOME/.asoundrc" ] && cp "$HOME/.asoundrc" "$HOME/.asoundrc.bak.$(date +%s)"
  if command -v pulseaudio >/dev/null && [ -e /usr/lib/aarch64-linux-gnu/alsa-lib/libasound_module_pcm_pulse.so ] \
     || [ -e /usr/lib/x86_64-linux-gnu/alsa-lib/libasound_module_pcm_pulse.so ]; then
    # The desktop sound server (PulseAudio) already owns the speaker. Going around it makes the two
    # fight over the device: the output switches on and off for every sentence (static / pops on
    # monitor speakers) and sounds get lost. So send everything through PulseAudio; it keeps the
    # speaker open and mixes the robot, radio and sound effects. Which speaker/mic it uses is set by
    # kiosk_session.sh / audio_watch.sh (USB first, else the monitor).
    cat > "$HOME/.asoundrc" <<CONF
# Written by be-more-agent/jetson/audio_setup.sh - everything goes through PulseAudio
pcm.!default { type pulse }
ctl.!default { type pulse }
CONF
    echo "Wrote $HOME/.asoundrc (through PulseAudio; speaker: $OUT device ${OUT_DEV:-0}, mic: $IN)"
    for ctl in PCM Speaker Master Headphone; do amixer -q -c "$OUT" sset "$ctl" 85% unmute 2>/dev/null; done
    for ctl in Mic Capture; do amixer -q -c "$IN" sset "$ctl" 80% cap 2>/dev/null; done
    TEST_DONE_WRITE=1
  fi
  [ "${TEST_DONE_WRITE:-0}" = 1 ] || cat > "$HOME/.asoundrc" <<CONF
# Written by be-more-agent/jetson/audio_setup.sh
# dmix/dsnoop let the robot, the radio and sound effects share the devices; plug converts sample rates.
pcm.!default {
  type asym
  playback.pcm "bma_out"
  capture.pcm "bma_in"
}
pcm.bma_out { type plug; slave.pcm "dmix:CARD=${OUT},DEV=${OUT_DEV:-0}" }
pcm.bma_in  { type plug; slave.pcm "dsnoop:CARD=${IN},DEV=0" }
ctl.!default { type hw; card ${OUT} }
CONF
  [ "${TEST_DONE_WRITE:-0}" = 1 ] || echo "Wrote $HOME/.asoundrc  (speaker: $OUT device ${OUT_DEV:-0}, mic: $IN)"
  # Sensible starting levels; names differ per device, so failures are fine.
  for ctl in PCM Speaker Master Headphone; do amixer -q -c "$OUT" sset "$ctl" 85% unmute 2>/dev/null; done
  for ctl in Mic Capture; do amixer -q -c "$IN" sset "$ctl" 80% cap 2>/dev/null; done
  sudo -n alsactl store 2>/dev/null || true
fi

if [ "$TEST" = 1 ]; then
  echo "Playing a test sound..."; speaker-test -D default -c 1 -t wav -l 1 >/dev/null 2>&1
  echo "Recording 3 seconds - say something!"; arecord -D default -f S16_LE -r 16000 -c 1 -d 3 /tmp/bma_mic_test.wav
  echo "Playing it back..."; aplay -D default /tmp/bma_mic_test.wav
fi
