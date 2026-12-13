#!/bin/bash
# ninfer-serve 开机自启 + 常用操作（V100-S23）
#
# 2026-11-26 创建。ninfer v0.2.2（QUASAR NVFP4 / Qwen3.8-27B，双卡 TP2）。
# 与 Strata 共用 8080 端口，两者不能同时运行。
set -euo pipefail

ROOT=/home/ubuntu/ninfer/ninfer-0.2.2-linux-x86_64-sm70-cuda12.8
MODEL=/home/ubuntu/ninfer/models/qwen3_8_27b_nvfp4.ninfer
LOG=/home/ubuntu/ninfer/logs/serve.log
UNIT=/etc/systemd/system/ninfer-serve.service

usage() {
  cat <<'EOF'
用法: ninfer-ctl.sh <命令>

  start     启动（前台，日志到 /home/ubuntu/ninfer/logs/serve.log）
  stop      停止并等显存归零（实测需约 12s，别只 sleep 3）
  restart   重启
  status    看状态、显存、服务端吞吐日志
  bench     跑一次短请求基准（512 tokens）
  install   安装 systemd unit 并 enable（开机自启）
  uninstall 卸载 systemd unit
EOF
}

wait_gpu_free() {
  for i in $(seq 1 30); do
    used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | awk '{s+=$1} END{print int(s)}')
    [[ "$used" -lt 600 ]] && { echo "显存已归零（${i}×3s）"; return 0; }
    sleep 3
  done
  echo "警告: 90s 内显存未归零（当前 ${used} MiB）" >&2
}

case "${1:-}" in
  start)
    mkdir -p /home/ubuntu/ninfer/logs
    cd "$ROOT"
    nohup ./bin/ninfer-serve "$MODEL" \
      --host 0.0.0.0 --port 8080 --tp 2 --devices 0,1 \
      --max-context 180000 --kv-capacity auto --kv-dtype int8 \
      --prefill-chunk 2560 \
      --spec mtp --draft-tokens 4 --lm-head-draft \
      --max-concurrency 2 --default-max-tokens 65536 --no-thinking \
      --log-stats-interval-ms 1000 \
      >> "$LOG" 2>&1 &
    echo "started pid=$!  日志: $LOG"
    for i in $(seq 1 40); do
      curl -s -m 3 http://127.0.0.1:8080/health 2>/dev/null | grep -q ok && { echo "READY ~$((i*3))s"; break; }
      sleep 3
    done
    ;;
  stop)
    pkill -f ninfer-serve 2>/dev/null || true
    sleep 3
    wait_gpu_free
    ;;
  restart)
    "$0" stop
    "$0" start
    ;;
  status)
    echo "进程: $(pgrep -cf ninfer-serve) 个"
    nvidia-smi --query-gpu=index,memory.used,memory.total,temperature.gpu,power.draw --format=csv,noheader
    curl -s -m 5 http://127.0.0.1:8080/health 2>/dev/null && echo
    echo "--- 最近 6 条服务日志 ---"
    grep -E "listening|\[req .*\] done|throughput" "$LOG" 2>/dev/null | tail -6
    ;;
  bench)
    python3 - <<'PY'
import json, time, urllib.request
API = "http://127.0.0.1:8080/v1/chat/completions"
body = json.dumps({"model": "qwen3.8-27b", "max_tokens": 512, "messages": [
    {"role": "user", "content": "写一段约 400 字的连贯说明文字，主题是内存与硬盘的区别，不分点不列标题。"}]}).encode()
req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json"})
t0 = time.time()
with urllib.request.urlopen(req, timeout=600) as r:
    d = json.loads(r.read().decode())
w = time.time() - t0
u = d["usage"]
print(f"gen={u['completion_tokens']} wall={w:.2f}s → {u['completion_tokens']/w:.1f} tok/s")
PY
    ;;
  install)
    cat > /tmp/ninfer-serve.service <<UNIT
[Unit]
Description=NInfer v0.2.2 QUASAR TP2 serve (V100-S23)
After=network-online.target nvidia-after-network.service
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=$ROOT
ExecStart=$ROOT/bin/ninfer-serve $MODEL \\
  --host 0.0.0.0 --port 8080 --tp 2 --devices 0,1 \\
  --max-context 180000 --kv-capacity auto --kv-dtype int8 \\
  --prefill-chunk 2560 \\
  --spec mtp --draft-tokens 4 --lm-head-draft \\
  --max-concurrency 2 --default-max-tokens 65536 --no-thinking \\
  --log-stats-interval-ms 1000
Restart=on-failure
RestartSec=10
TimeoutStopSec=30
StandardOutput=append:/home/ubuntu/ninfer/logs/serve.log
StandardError=append:/home/ubuntu/ninfer/logs/serve.log

[Install]
WantedBy=multi-user.target
UNIT
    echo "$SUDO_PASS" | sudo -S -p '' install -m 644 /tmp/ninfer-serve.service "$UNIT"
    echo "$SUDO_PASS" | sudo -S -p '' systemctl daemon-reload
    echo "$SUDO_PASS" | sudo -S -p '' systemctl enable ninfer-serve.service
    echo "已安装并 enable。启动: systemctl start ninfer-serve"
    ;;
  uninstall)
    echo "$SUDO_PASS" | sudo -S -p '' systemctl disable --now ninfer-serve.service 2>/dev/null || true
    echo "$SUDO_PASS" | sudo -S -p '' rm -f "$UNIT"
    echo "$SUDO_PASS" | sudo -S -p '' systemctl daemon-reload
    echo "已卸载"
    ;;
  *)
    usage
    ;;
esac
