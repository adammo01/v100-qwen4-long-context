#!/usr/bin/env bash
# 关机前的系统恢复套件：把重建系统所需的最小配置集抓进移动硬盘
set -uo pipefail

D="/mnt/v100backup/v100-system"
mkdir -p "$D"

echo ">>> 1/6 复制 /etc"
rsync -a /etc/ "$D/etc/"

echo ">>> 2/6 systemd 单元清单"
{
  echo "== enabled unit files =="
  systemctl list-unit-files --state=enabled --no-pager
  echo
  echo "== running services =="
  systemctl list-units --type=service --state=running --no-pager
} > "$D/units.txt" 2>&1

echo ">>> 3/6 软件包清单"
dpkg --get-selections > "$D/packages-selections.txt"
dpkg -l > "$D/packages-list.txt" 2>/dev/null || true
apt-mark showmanual > "$D/apt-manual.txt" 2>/dev/null || true

echo ">>> 4/6 驱动/硬件/系统信息"
{
  echo "== uname =="; uname -a
  echo; echo "== os =="; cat /etc/os-release
  echo; echo "== nvidia-smi =="; nvidia-smi 2>/dev/null || echo "nvidia-smi failed"
  echo; echo "== lsblk -f =="; lsblk -f
  echo; echo "== df -h =="; df -h
  echo; echo "== lspci (vga/3d) =="; lspci 2>/dev/null | grep -iE "vga|3d|nvidia" || true
  echo; echo "== ip =="; ip -br addr 2>/dev/null || ifconfig -a 2>/dev/null || true
  echo; echo "== fstab =="; cat /etc/fstab
  echo; echo "== crontab (ubuntu) =="; crontab -l 2>/dev/null || echo "(none)"
  echo; echo "== root crontab =="; crontab -l -u root 2>/dev/null || echo "(none)"
} > "$D/system-info.txt" 2>&1

echo ">>> 5/6 用户级服务与 tmux"
{
  echo "== user units =="
  systemctl --user list-units --type=service --state=running --no-pager 2>/dev/null || true
  echo; echo "== user unit files =="
  ls -la ~/.config/systemd/user/ 2>/dev/null || echo "(none)"
  echo; echo "== tmux sessions =="
  tmux ls 2>/dev/null || echo "(none)"
} > "$D/user-services.txt" 2>&1

echo ">>> 6/6 校验"
du -sh "$D"
echo "KIT_DONE"
