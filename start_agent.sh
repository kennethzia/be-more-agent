#!/bin/bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$BASE_DIR"

# Jetson uses its own venv (the Windows/Pi 'venv' can't be shared)
if [ -f /etc/nv_tegra_release ] && [ -d venv-jetson ]; then
    source venv-jetson/bin/activate
else
    source venv/bin/activate
fi
exec python agent.py
