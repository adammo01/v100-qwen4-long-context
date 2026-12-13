#!/usr/bin/env bash
# 按真实请求分布跑业务侧 A/B bench
#
# 分布来源 (近7天 6821 条 usage_event):
#   prompt_tok  p50=7933  p90=62956  p99=144077
#   gen_tok     p50=120   p90=798
#   前缀缓存命中 23.7%
# 分桶:
#   0-2K     18.7%  decode_tps 119.6
#   2K-10K   29.8%  decode_tps 123.7
#   10K-30K  11.9%  decode_tps 106.5
#   30K-60K   8.3%  decode_tps 103.8
#   60K-120K 25.2%  decode_tps  96.8
#   120K+     6.2%  decode_tps  86.3   <- 31.4% 的流量 decode 最慢
#
# 测法: STOCK/BOOST 交替, 每个上下文档位单独 A/B, 取中位数
# 关键: 每个档位用 bench_single.py decode <ctx> 跑, 用第1次的 full_reset 拿冷 prefill
#
# 用法: bash bench_real_dist.sh [轮数]

set -uo pipefail

ROUNDS="${1:-2}"
NINFER="/home/ubuntu/ninfer"
SUDO="/home/ubuntu/bin/sudo_do.py"
UNLOCK="/home/ubuntu/fbr/demo/v100-unlock"
OUT="/tmp/bench_real_dist.csv"

CTXS="8192 32768 65536 131072"

log() { echo "[$(date +%H:%M:%S)] $*" >&2; }

set_clock() {
  if [ "$1" = "STOCK" ]; then
    python3 "$SUDO" "$UNLOCK restore" >/dev/null 2>&1
  else
    python3 "$SUDO" "$UNLOCK apply" >/dev/null 2>&1
  fi
}

# 跑一个上下文档位, 输出 "decode_tps prefill_tok_s ttft_ms"
run_one() {
  local ctx="$1"
  # reps=1 保证第1次是 full_reset(冷), 能拿到冷 prefill; 预热一次后测第2次拿稳态 decode
  local raw
  raw=$(cd "$NINFER" && timeout 900 python3 bench_single.py decode "$ctx" 128 2 2>/dev/null)
  local dec pre ttft
  dec=$(echo "$raw" | grep '=>' | sed -n 's/.*decode_med=\([0-9.]*\).*/\1/p')
  # run1 = full_reset => 有 prefill 值; run2 = warm => 无 prefill
  pre=$(echo "$raw" | grep 'run1' | sed -n 's/.*prefill=\([0-9]*\).*/\1/p')
  ttft=$(echo "$raw" | grep 'run1' | sed -n 's/.*ttft=\([0-9.]*\)s.*/\1/p')
  echo "${dec:-NA},${pre:-NA},${ttft:-NA}"
}

echo "state,ctx,decode_tps,prefill_toks,ttft_s" > "$OUT"
log "开始: rounds=$ROUNDS, 上下文档位: $CTXS"

for r in $(seq 1 "$ROUNDS"); do
  for ctx in $CTXS; do
    for state in STOCK BOOST; do
      set_clock "$state"
      sleep 2
      vals=$(run_one "$ctx")
      log "轮 $r ctx=$ctx $state -> $vals"
      echo "$state,$ctx,$vals" >> "$OUT"
    done
  done
done

# 收尾: 回到生产档位 (BOOST), 不是原厂 —— 生产环境就该是 1053 MHz
# 坑: 之前版本这里恢复成 STOCK, 跑完 bench 生产就掉回 877.5 了, 只有重启才会被
#     systemd unit 重施。生产档位必须是 BOOST。
set_clock BOOST
log "已回到生产档位 1053 MHz"

log "汇总:"
python3 - <<'PY'
import csv, statistics
from collections import defaultdict
rows=[]
with open('/tmp/bench_real_dist.csv') as f:
    for r in csv.reader(f):
        if not r or r[0]=='state' or len(r)<5: continue
        def n(v):
            try: return float(v)
            except ValueError: return None
        rows.append((r[0], int(r[1]), n(r[2]), n(r[3]), n(r[4])))
if not rows: print('no rows'); raise SystemExit
by=defaultdict(lambda: defaultdict(list))
for st,ctx,dec,pre,ttft in rows:
    by[ctx][st].append((dec,pre,ttft))
print(f"{'ctx':>8} {'state':>6} {'n':>3} {'decode_tps':>12} {'prefill_toks':>13} {'ttft_s':>8}")
for ctx in sorted(by):
    for st in ('STOCK','BOOST'):
        vals=by[ctx].get(st) or []
        if not vals: continue
        d=[v[0] for v in vals if v[0] is not None]
        p=[v[1] for v in vals if v[1] is not None]
        t=[v[2] for v in vals if v[2] is not None]
        print(f"{ctx:>8} {st:>6} {len(vals):>3} "
              f"{statistics.median(d) if d else float('nan'):>12.2f} "
              f"{statistics.median(p) if p else float('nan'):>13.1f} "
              f"{statistics.median(t) if t else float('nan'):>8.3f}")
    s=[v[0] for v in (by[ctx].get('STOCK') or []) if v[0] is not None]
    b=[v[0] for v in (by[ctx].get('BOOST') or []) if v[0] is not None]
    if s and b:
        ms,mb=statistics.median(s),statistics.median(b)
        print(f"{'':>8} {'DELTA':>6} {'':>3} {mb-ms:>+8.2f} ({100*(mb-ms)/ms:+.2f}%)")
PY
