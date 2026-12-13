#!/bin/bash
# 一键切到 IQ4 1M 模式（与 IQ3 8K 同端口互斥）
#
# 2026-11-26 改写说明：
#   原版把 swift-iq3-serve.service 的 --config 用正则改成 runtime-serve.json（内容为 IQ4 1M），
#   造成「unit 名 iq3、实际起 IQ4」，是本次漂移的直接成因。现改为直接启停各自专用 unit，
#   不再改写任何 unit 文件。原版备份见 ~/v100-backup-20261126/s23-1m-start.sh。
set -euo pipefail

sudo_run() {
  if [[ -n "${SUDO_PASS:-}" ]]; then
    echo "$SUDO_PASS" | sudo -S -p '' "$@"
  else
    sudo "$@"
  fi
}

CFG=/home/ubuntu/Strata/strata-unsloth-ud-iq4_xs-1m.json
mkdir -p /home/ubuntu/logs

if [[ ! -f "$CFG" ]]; then
  echo "FAIL 缺少静态配置 $CFG" >&2
  exit 2
fi

echo "[1/3] 停 IQ3（同端口互斥）"
sudo_run systemctl stop swift-iq3-serve.service 2>/dev/null || true

echo "[2/3] 起 IQ4 1M（约 200s 就绪，长上下文加载慢属正常）"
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
      "| kv-resident =", a[a.index("--kv-resident") + 1],
      "| rope-scale =", a[a.index("--rope-scale") + 1])
PY
echo "START_OK（就绪后：curl -H 'Authorization: Bearer strata-v100-local' http://127.0.0.1:8080/v1/models）"
