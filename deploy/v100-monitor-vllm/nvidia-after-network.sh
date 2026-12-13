#!/bin/bash
set -euo pipefail
if ! lspci -nn 2>/dev/null | grep -q '\[10de:'; then
  echo "nvidia-after-network: no NVIDIA GPU (10de), skip modprobe"
  exit 0
fi
/sbin/modprobe nvidia
/sbin/modprobe nvidia_uvm
/sbin/modprobe nvidia_drm || true
/usr/local/sbin/v100-power-limit.py --restore
