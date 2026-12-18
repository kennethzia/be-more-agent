#!/usr/bin/env bash
# Make the Jetson boot straight into the robot (no desktop). Undo with: bash jetson/kiosk_off.sh
set -euo pipefail
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
U="$(id -un)"; H="$HOME"
command -v xinit >/dev/null || sudo apt-get install -y xinit xserver-xorg-legacy openbox unclutter x11-xserver-utils
command -v xterm >/dev/null || sudo apt-get install -y xterm
chmod +x "$BASE_DIR/jetson/"*.sh
# Allow a normal user to start X from a systemd service
printf 'allowed_users=anybody\nneeds_root_rights=yes\n' | sudo tee /etc/X11/Xwrapper.config >/dev/null
sed -e "s|__USER__|$U|g" -e "s|__HOME__|$H|g" -e "s|__DIR__|$BASE_DIR|g" \
    "$BASE_DIR/jetson/be-more-agent.service" | sudo tee /etc/systemd/system/be-more-agent.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable be-more-agent.service
sudo systemctl set-default multi-user.target     # don't start the GNOME desktop
echo "Kiosk ON. Reboot to start the robot: sudo reboot"
echo "Parents: Ctrl+Shift+Q on a keyboard opens a maintenance terminal; SSH also works."
