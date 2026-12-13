#!/usr/bin/env bash
# 用指定参数重启 ninfer-serve（systemd drop-in 覆盖 ExecStart），等就绪后返回。
# 用法: bench_restart.sh "<额外参数，可含空格>"
# 退出码: 0 就绪 / 2 启动失败（已 stop，避免重启环） / 3 有在途请求，未动手
# 注意：以 bash 路径执行（scp 后用 bash 调用），不要用 bash -s < 文件 喂，否则会被 stdin 吃掉。
set -uo pipefail

EXTRA="${1:-}"
CONF=/tmp/90-bench.conf
UNIT_DIR=/etc/systemd/system/ninfer-serve.service.d
BIN=/home/ubuntu/ninfer/ninfer-0.2.2-linux-x86_64-sm70-cuda12.8/bin/ninfer-serve
MODEL=/home/ubuntu/ninfer/models/coder390/coder390-w4a4-mtp.ninfer
LOG=/home/ubuntu/ninfer/logs/systemd-ninfer.log

# 有人在用就让路。注意：引擎空闲时不再打 throughput 行（日志会停住），
# 所以判据是「日志连续 5 秒没有新增字节」而不是看 running=0。
PREV=$(stat -c %s "$LOG" 2>/dev/null || echo 0)
IDLE=0
for i in $(seq 1 90); do
  sleep 1
  CUR=$(stat -c %s "$LOG" 2>/dev/null || echo 0)
  if [ "$CUR" = "$PREV" ]; then IDLE=$((IDLE+1)); else IDLE=0; fi
  PREV=$CUR
  if [ "$IDLE" -ge 5 ]; then break; fi
  if [ "$i" -eq 90 ]; then echo "BUSY: 日志持续有活动，本轮跳过（未改动服务）"; exit 3; fi
done

{
  echo "[Service]"
  echo "ExecStart="
  printf 'ExecStart=%s %s --host 0.0.0.0 --port 8082 --devices 0,1 ' "$BIN" "$MODEL"
  printf -- '--kv-dtype int8 --presence-penalty 0 --frequency-penalty 0 '
  printf -- '--request-log-jsonl /home/ubuntu/ninfer/logs/requests.jsonl '
  printf -- '--log-stats-interval-ms 1000 '
  printf '%s\n' "$EXTRA"
} > "$CONF"

echo "--- variant ---"
sed -n '3p' "$CONF" | tr ' ' '\n' | grep -E '^--' | tr '\n' ' ' | fold -w 150
echo
echo "---------------"

BEFORE=$(grep -ac "KV capacity" "$LOG" 2>/dev/null || echo 0)
python3 /home/ubuntu/bin/sudo_do.py \
  "install -D -m644 $CONF $UNIT_DIR/90-bench.conf && systemctl daemon-reload && systemctl restart ninfer-serve" \
  || exit 2

OK=0
for i in $(seq 1 150); do
  NOW=$(grep -ac "KV capacity" "$LOG" 2>/dev/null || echo 0)
  if [ "$NOW" -gt "$BEFORE" ] && curl -s -m 2 -o /dev/null http://127.0.0.1:8082/v1/models; then
    echo "READY after ${i}s"
    OK=1
    break
  fi
  sleep 1
done

if [ "$OK" -ne 1 ]; then
  echo "START FAILED; last log:"
  tail -25 "$LOG"
  python3 /home/ubuntu/bin/sudo_do.py "systemctl stop ninfer-serve" >/dev/null 2>&1
  exit 2
fi

grep -a "KV capacity" "$LOG" | tail -1 | sed 's/.*ninfer-serve: //'
grep -a -iE "unknown option|unsupported|refus|invalid" "$LOG" | tail -3
exit 0
