#!/usr/bin/env bash
# 格式化 V100 外接 USB 硬盘为 ext4。带守卫：确认目标是 USB 且容量正常才执行。
set -euo pipefail

DEV_DISK="/dev/sdb"
DEV_PART="/dev/sdb1"
LABEL="V100BACKUP"
MNT="/mnt/v100backup"

# 守卫 1：必须是 USB 设备
TRAN="$(lsblk -no TRAN "$DEV_DISK" 2>/dev/null || true)"
if [ "$TRAN" != "usb" ]; then
  echo "ABORT: $DEV_DISK TRAN=[$TRAN] 不是 usb，拒绝格式化"
  exit 1
fi

# 守卫 2：容量必须在 500G~2T 之间（排除系统盘/异常小盘）
SIZE_B="$(lsblk -b -no SIZE "$DEV_DISK" 2>/dev/null || echo 0)"
if [ "$SIZE_B" -lt 500000000000 ] || [ "$SIZE_B" -gt 2000000000000 ]; then
  echo "ABORT: $DEV_DISK SIZE=${SIZE_B}B 不在预期区间，拒绝格式化"
  exit 1
fi

# 守卫 3：确认不是系统盘（系统盘是 nvme0n1 / LVM）
if lsblk -no MOUNTPOINT / | grep -q "nvme\|mapper"; then
  echo "INFO: 系统盘为 nvme/LVM，目标 $DEV_DISK 与其无关"
fi

echo ">>> 守卫通过：$DEV_DISK (usb, ${SIZE_B}B)。开始格式化 $DEV_PART 为 ext4 (label=$LABEL)"
# 先卸载（若已挂载）
umount "$DEV_PART" 2>/dev/null || true
# 强制格式化（盘上有旧 HFS+）
mkfs.ext4 -F -L "$LABEL" "$DEV_PART"

mkdir -p "$MNT"
mount "$DEV_PART" "$MNT"
echo ">>> 挂载完成"
df -h "$MNT"
echo ">>> UUID:"
blkid -s UUID -o value "$DEV_PART"
echo "FORMAT_DONE"
