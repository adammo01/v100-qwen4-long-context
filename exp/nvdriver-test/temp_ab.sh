#!/usr/bin/env bash
# 温度归因实验: 同负载下 STOCK vs BOOST 的温度/功耗/降频对比
#
# 背景: bench_real_dist 跑完发现 GPU 温度到 80-83C (V100 TjMax throttle = 83C),
#       SM 从 1440 降到 1177-1432 MHz。需要分清是 BOOST 档位导致还是本来就这么热。
#
# 做法: 每个状态都跑同样的负载 (32K ctx decode), 期间每 2s 采一次温度/功耗/SM频率,
#       取后半段稳态 (排除起热的爬坡段)。
#
# 用法: bash temp_ab.sh [ctx]

set -uo pipefail

CTX="${1:-32768}"
NINFER="/home/ubuntu/ninfer"
SUDO="/home/ubuntu/bin/sudo_do.py"
UNLOCK="/home/ubuntu/fbr/demo/v100-unlock"

set_clock() {
  if [ "$1" = "STOCK" ]; then
    python3 "$SUDO" "$UNLOCK restore" >/dev/null 2>&1
  else
    python3 "$SUDO" "$UNLOCK apply" >/dev/null 2>&1
  fi
  sleep 2
}

sample() {
  # 每行: ts gpu temp sm_mhz power util mem_mhz
  nvidia-smi --query-gpu=timestamp,index,temperature.gpu,clocks.current.sm,power.draw,utilization.gpu,clocks.current.memory \
    --format=csv,noheader,nounits 2>/dev/null
}

run_state() {
  local state="$1"
  echo "### $state (ctx=$CTX)"
  set_clock "$state"
  # 后台跑负载, 前台采样
  ( cd "$NINFER" && timeout 300 python3 bench_single.py decode "$CTX" 256 3 >/dev/null 2>&1 ) &
  local loadpid=$!
  # 采样 90s
  local out="/tmp/temp_${state}.csv"
  : > "$out"
  local i=0
  while [ $i -lt 45 ]; do
    sample >> "$out"
    sleep 2
    i=$((i+1))
    kill -0 "$loadpid" 2>/dev/null || break
  done
  wait "$loadpid" 2>/dev/null
  python3 - "$out" "$state" <<'PY'
import sys, statistics
path, state = sys.argv[1], sys.argv[2]
rows=[]
with open(path) as f:
    for ln in f:
        p=[x.strip() for x in ln.split(',')]
        if len(p)<7: continue
        try:
            ts=p[0].split()[1]; gpu=p[1]; temp=float(p[2]); sm=float(p[3]); pw=float(p[4]); util=float(p[5]); mem=float(p[6])
        except (ValueError, IndexError): continue
        rows.append((ts,gpu,temp,sm,pw,util,mem))
# 取后半段稳态
half=rows[len(rows)//2:]
for g in sorted(set(r[1] for r in half)):
    sel=[r for r in half if r[1]==g]
    temps=[r[2] for r in sel]; sms=[r[3] for r in sel]; pws=[r[4] for r in sel]; mems=[r[6] for r in sel]
    print(f'  {state} GPU{g}: temp max={max(temps):.0f} med={statistics.median(temps):.1f} | '
          f'sm med={statistics.median(sms):.0f} min={min(sms):.0f} | '
          f'power med={statistics.median(pws):.0f}W max={max(pws):.0f}W | mem={mems[-1]:.0f}MHz')
PY
}

echo "=== 温度归因 A/B (ctx=$CTX) ==="
run_state STOCK
sleep 30   # 冷却, 避免热累积影响下一组
run_state BOOST
sleep 30
run_state STOCK
# 收尾恢复原厂
set_clock BOOST
echo "=== 已回到生产档位 1053 MHz ==="
