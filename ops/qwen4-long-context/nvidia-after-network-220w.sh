#!/bin/bash
set -euo pipefail
if ! lspci -nn 2>/dev/null | grep -q '\[10de:'; then
  echo "nvidia-after-network: no NVIDIA GPU (10de), skip modprobe"
  exit 0
fi
/sbin/modprobe nvidia
/sbin/modprobe nvidia_uvm
/sbin/modprobe nvidia_drm || true
# V100-S23: requested 2026-12-06; both V100s support 150..300 W.
/usr/bin/nvidia-smi -pl 220
