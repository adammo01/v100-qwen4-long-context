#!/usr/bin/env bash
# V100-S23 开机后等待就绪。由 v100.bat 通过 `ssh "bash -s" < 本文件` 送入执行。
#
# 只做三件事：等 8082 能响应 → 确保 v100-monitor 起来 → 退出。
# 输出纯 ASCII（原因见 v100-status.sh 顶部说明）：远端 UTF-8 中文到 cmd 会乱码。
# 同样禁止 heredoc / read / `python3 -`（会抢 stdin，吃掉后续脚本行）。
set -uo pipefail

MODELS_URL="http://127.0.0.1:8082/v1/models"
LIMIT="${WAIT_LIMIT:-60}"      # 60 x 2s = 120s

echo "  waiting for engine (up to $((LIMIT * 2))s) ..."
ok=0
for _ in $(seq 1 "$LIMIT"); do
  if curl -s -m 2 -o /dev/null "$MODELS_URL" 2>/dev/null; then
    ok=1
    break
  fi
  printf '.'
  sleep 2
done
echo

if [ "$ok" = "0" ]; then
  echo "  ERR engine not responding in time, last 8 log lines:"
  tail -8 /home/ubuntu/ninfer/logs/systemd-ninfer.log 2>/dev/null | sed 's/^/    /'
  echo "    (first boot often logs cudaErrorNoDevice then retries after ~10s; retry once later)"
  exit 1
fi
echo "  OK  engine ready on 8082"

# 持久模式重启后会复位为 Disabled，这里补一次（不影响推理速度，只省掉每次调用的初始化抖动）
PM=$(nvidia-smi --query-gpu=persistence_mode --format=csv,noheader 2>/dev/null | head -1 | tr -d ' \r')
if [ "$PM" = "Enabled" ]; then
  echo "  OK  persistence mode already enabled"
else
  if python3 /home/ubuntu/bin/sudo_do.py "nvidia-smi -pm 1" >/dev/null 2>&1; then
    echo "  OK  persistence mode enabled"
  else
    echo "  ..  persistence mode skipped (sudo helper unavailable)"
  fi
fi

# SM 时钟锁 1440-1530（同样不跨重启）。重复设置是幂等的，所以每次开机直接补，
# 不要去读 clocks.applications.*——那个字段报的是「默认应用时钟」1290，不是锁值。
if python3 /home/ubuntu/bin/sudo_do.py "nvidia-smi -lgc 1440,1530" >/dev/null 2>&1; then
  echo "  OK  clock lock 1440-1530 applied"
else
  echo "  ..  clock lock skipped"
fi

if systemctl --user is-active --quiet v100-monitor 2>/dev/null; then  echo "  OK  v100-monitor already running"
else
  echo "  ..  v100-monitor not running (was stopped before last poweroff), starting"
  if systemctl --user start v100-monitor 2>/dev/null; then
    sleep 2
    echo "  OK  started"
  else
    echo "  ERR start failed, run manually: systemctl --user start v100-monitor"
  fi
fi
exit 0
