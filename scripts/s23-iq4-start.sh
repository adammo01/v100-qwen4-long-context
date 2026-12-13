#!/bin/bash
# 一键切到 IQ4 8K 模式（原生配置，非 1M）
#
# 2026-11-26 改写说明：
#   原版依赖 /tmp/swift-iq4-serve.service 预置文件（重启后 /tmp 清空即失效），
#   且会 disable iq3 的开机自启。现改为直接启停各自专用 unit，不改动 enable 状态。
#   原版备份见 ~/v100-backup-20261126/s23-iq4-start.sh。
set -euo pipefail

sudo_run() {
  if [[ -n "${SUDO_PASS:-}" ]]; then
    echo "$SUDO_PASS" | sudo -S -p '' "$@"
  else
    sudo "$@"
  fi
}

CFG=/home/ubuntu/Strata/strata-unsloth-ud-iq4_xs.json
mkdir -p /home/ubuntu/logs

if [[ ! -f "$CFG" ]]; then
  echo "FAIL 缺少静态配置 $CFG" >&2
  exit 2
fi

echo "[1/3] 停 IQ3（同端口互斥）"
sudo_run systemctl stop swift-iq3-serve.service 2>/dev/null || true

echo "[2/3] 起 IQ4 8K"
sudo_run systemctl reset-failed swift-iq4-serve.service 2>/dev/null || true
sudo_run systemctl start swift-iq4-serve.service
sleep 3

echo "[3/3] 状态"
systemctl is-active swift-iq4-serve.service

python3 - "$CFG" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
a = d["args"]
print("生效配置:", sys.argv[1])
print("  model =", d.get("model_name"),
      "| ctx =", a[a.index("--max-context") + 1],
      "| spec =", a[a.index("--spec") + 1],
      "| vram-reserve =", a[a.index("--vram-reserve-mib") + 1])
PY
