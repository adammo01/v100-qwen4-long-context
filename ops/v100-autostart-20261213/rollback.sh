#!/usr/bin/env bash
# Remove only this boot entry. Running inference remains supervised in tmux.
set -euo pipefail
root=/home/ubuntu/v100-autostart-20261213
cmp "$root/v100-qwen4.service" "$HOME/.config/systemd/user/v100-qwen4.service"
cmp "$root/10-wait-gpu.conf" "$HOME/.config/systemd/user/v100-hbm-unlock.service.d/10-wait-gpu.conf"
systemctl --user disable v100-qwen4.service
rm -- "$HOME/.config/systemd/user/v100-qwen4.service"
rm -- "$HOME/.config/systemd/user/v100-hbm-unlock.service.d/10-wait-gpu.conf"
systemctl --user daemon-reload
echo "Boot changes removed. Current Qwen4 process is untouched."
echo "Legacy ninfer remains disabled to avoid two engines competing for the GPUs."
echo "Its prior service configuration is retained in before/."
