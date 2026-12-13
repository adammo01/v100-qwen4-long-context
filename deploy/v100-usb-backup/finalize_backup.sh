#!/usr/bin/env bash
# 补齐 root 属主文件 + 配置 fstab 自动挂载（含实测验证）
set -euo pipefail

MNT="/mnt/v100backup"
UUID="631d2465-3dae-4c75-81f2-103119b297a8"

# 1) root 身份补齐 hbm-qualification 里 8 个 Permission denied 的文件
echo ">>> 补齐 root 属主文件"
rsync -aH /home/ubuntu/hbm-qualification-20261203/ "$MNT/home-ubuntu/hbm-qualification-20261203/" \
  && echo "HBM_GAP_FILLED"

# 2) fstab 备份 + 追加自动挂载项（nofail：拔盘不阻塞开机）
cp -n /etc/fstab /etc/fstab.bak-20261210
if grep -q "$UUID" /etc/fstab; then
  echo ">>> fstab 已有该 UUID，跳过追加"
else
  echo "UUID=$UUID $MNT ext4 defaults,nofail 0 2" >> /etc/fstab
  echo ">>> fstab 已追加"
fi

# 3) 实测：卸载后按 fstab 重挂，验证开机可用
umount "$MNT"
mount -a
echo ">>> mount -a 后状态:"
df -h "$MNT" | tail -1
findmnt "$MNT" | tail -1
ls "$MNT" | head -3
echo "FSTAB_DONE"
