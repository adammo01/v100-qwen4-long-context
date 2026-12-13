#!/usr/bin/env bash
# 温度归因实验 v2: 等温起始的公平对比
#
# v1 的问题: 第一组 STOCK 承接了上一轮 bench 的余温 (82°C, SM 降到 1335),
#             第二组冷却后 STOCK 只有 72°C, 两者不可比。
# v2 做法: 每次测量前等到温度降到同一阈值 (默认 65°C), 保证起始热状态一致。
#          顺序 STOCK / BOOST / STOCK / BOOST 交替, 消除顺序效应。
#
# 用法: bash temp_ab_fair.sh [ctx] [目标起始温度]

set -uo pipefail

CTX="${1:-32768}"
TARGET="${2:-65}"
NINFER="/home/ubuntu/ninfer"
SUDO="/home/ubuntu/bin/sudo_do.py"
UNLOCK="/home/ubuntu/fbr/demo/v100-unlock"

set_clock() {
  if [ "$1" = "STOCK" ]; then
    python3 "$SUDO" "$UNLOCK restore" >/dev/null 2>&1
  else
    python3 "$SUDO" "$UNLOCK apply" >/dev/null 2>&1
  fi
}

# 等所有 GPU 温度降到 TARGET 以下
cool_down() {
  local waited=0
  while [ $waited -lt 300 ]; do
    local max_t
    max_t=$(nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader,nounits 2>/dev/null \
            | sort -rn | head -1)
    if [ -z "$max_t" ] || [ "$max_t" -le "$TARGET" ]; then
      echo "  [冷却完成 ${max_t}C, 等待 ${waited}s]"
      return 0
    fi
    sleep 5
    waited=$((waited+5))
  done
  echo "  [冷却超时, 继续]"
}

run_state() {
  local state="$1"
  set_clock "$state"
  cool_down
  sleep 3
  echo "### $state (ctx=$CTX, 起始温度已归一)"
  local out="/tmp/tempf_${state}_$$.csv"
  : > "$out"
  ( cd "$NINFER" && timeout 300 python3 bench_single.py decode "$CTX" 256 3 >/dev/null 2>&1 ) &
  local loadpid=$!
  local i=0
  while [ $i -lt 45 ]; do
    nvidia-smi --query-gpu=timestamp,index,temperature.gpu,clocks.current.sm,power.draw,utilization.gpu,clocks.current.memory \
      --format=csv,noheader,nounits 2>/dev/null >> "$out"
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
            gpu=p[1]; temp=float(p[2]); sm=float(p[3]); pw=float(p[4]); util=float(p[5]); mem=float(p[6])
        except (ValueError, IndexError): continue
        rows.append((gpu,temp,sm,pw,util,mem))
if not rows: print(f'  {state}: no samples'); raise SystemExit
half=rows[len(rows)//2:]
for g in sorted(set(r[0] for r in half)):
    sel=[r for r in half if r[0]==g]
    t=[r[1] for r in sel]; s=[r[2] for r in sel]; p=[r[3] for r in sel]
    throttle=[x for x in s if x < 1500]
    print(f'  {state:>5} GPU{g}: temp max={max(t):.0f} med={statistics.median(t):.1f} | '
          f'sm med={statistics.median(s):.0f} min={min(s):.0f} '
          f'({"降频" if throttle else "无降频"}) | '
          f'power med={statistics.median(p):.0f}W max={max(p):.0f}W | mem={sel[-1][5]:.0f}MHz')
PY
  rm -f "$out"
}

echo "=== 等温起始温度归因 (ctx=$CTX, 起始<=${TARGET}C) ==="
for state in STOCK BOOST STOCK BOOST; do
  run_state "$state"
  sleep 10
done
set_clock BOOST
echo "=== 已回到生产档位 1053 MHz ==="
