#!/usr/bin/env bash
# Go back to the normal Ubuntu desktop (the robot no longer starts at boot).
set -euo pipefail
sudo systemctl disable --now be-more-agent.service 2>/dev/null || true
sudo systemctl set-default graphical.target
echo "Kiosk OFF. Reboot for the desktop: sudo reboot   (run the robot manually with ./start_agent.sh)"
