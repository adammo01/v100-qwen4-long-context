#!/usr/bin/env bash
# HBM2 时钟 A/B 交替测试 —— 排除系统漂移的严格对照
#
# 为什么不用「先测 A 再测 B」：GPU 温度爬升、ECC 状态、模型 cache 状态、
# 其他租户负载都会让后测的那组系统性偏慢。交替 ABAB + 取中位数才能把
# 漂移摊平成噪声。
#
# 流程: 每轮 = [切时钟] -> [测带宽] -> [测 decode] -> [记录]
#       轮次序列 = STOCK, BOOST, BOOST, STOCK, STOCK, BOOST, BOOST, STOCK ...
#
# 用法: bash ab_hbm.sh <轮数> <boost档位参数>
#   例: bash ab_hbm.sh 4              # 默认 apply (1053 MHz)
#        bash ab_hbm.sh 4 --sprint     # 1080 MHz
#        bash ab_hbm.sh 4 --ndiv 82    # 1107 MHz (未验证档)

set -uo pipefail

ROUNDS="${1:-4}"
BOOST_ARGS="${2:-}"
UNLOCK="/home/ubuntu/fbr/demo/v100-unlock"
SUDO="/home/ubuntu/bin/sudo_do.py"
BW="/home/ubuntu/exp/hbm_bw"
NINFER="/home/ubuntu/ninfer"

log() { echo "[$(date +%H:%M:%S)] $*"; }

# 切时钟: 0=stock 1=boost
set_clock() {
  if [ "$1" = "0" ]; then
    python3 "$SUDO" "$UNLOCK restore" >/dev/null 2>&1
    python3 "$SUDO" "$UNLOCK status" 2>/dev/null | head -2 | sed 's/^/    /'
  else
    # shellcheck disable=SC2086
    python3 "$SUDO" "$UNLOCK apply $BOOST_ARGS" >/dev/null 2>&1
    python3 "$SUDO" "$UNLOCK status" 2>/dev/null | head -2 | sed 's/^/    /'
  fi
}

measure() {
  local label="$1"
  # 带宽: 两卡各测一次取 TRIAD
  local tri
  tri=$("$BW" 0 12 2>/dev/null | grep TRIAD | cut -d, -f2)
  local tri1
  tri1=$("$BW" 1 12 2>/dev/null | grep TRIAD | cut -d, -f2)
  # decode: 稳态 decode (warm, 这是服务实际主负载形态)
  local dec
  dec=$(cd "$NINFER" && timeout 600 python3 bench_single.py decode 8192 128 2 2>/dev/null \
        | grep '=>' | sed -n 's/.*decode_med=\([0-9.]*\).*/\1/p')
  # prefill: 必须用 cache 模式 —— 它强制 full_reset 制造冷 prefill。
  # decode 模式的 prompt 会被 prefix-cache 命中, prefill 显示为 '-', 拿不到冷启动值。
  local pre
  pre=$(cd "$NINFER" && timeout 600 python3 bench_single.py cache 8192 2>/dev/null \
        | grep -E '^  [AB]1' | sed -n 's/.*prefill=\([0-9]*\).*/\1/p' | head -1)
  echo "$label,${tri},${tri1},${dec},${pre:-NA}"
}

log "A/B 交替测试开始 rounds=$ROUNDS boost_args='${BOOST_ARGS:-default 1053MHz}'"
echo "state,triad_gpu0,triad_gpu1,decode_tps,prefill_tps"

for i in $(seq 1 "$ROUNDS"); do
  for state in STOCK BOOST; do
    log "轮 $i · $state"
    if [ "$state" = "STOCK" ]; then set_clock 0; else set_clock 1; fi
    measure "$state" | tee -a /tmp/ab_hbm_results.csv
    sleep 3
  done
done

log "结果文件: /tmp/ab_hbm_results.csv"
# 收尾回到生产档位 (BOOST 1053MHz)。不加这行的话, 最终时钟取决于轮数奇偶 ——
# 轮数为偶数时最后跑的是 STOCK, 生产会悄悄掉回 877.5MHz。
set_clock 1
log "已回到生产档位 1053 MHz"
log "汇总:"
python3 - <<'PY'
import csv, statistics
rows=[]
with open('/tmp/ab_hbm_results.csv') as f:
    for r in csv.reader(f):
        if not r or r[0]=='state': continue
        if len(r) < 5:
            print('skip short row:', r); continue
        def num(v):
            try: return float(v)
            except ValueError: return None
        rows.append((r[0], num(r[1]), num(r[2]), num(r[3]), num(r[4])))
if not rows:
    print('no rows'); raise SystemExit
def rep(name, idx):
    st=[r[idx] for r in rows if r[0]=='STOCK' and r[idx] is not None]
    bo=[r[idx] for r in rows if r[0]=='BOOST' and r[idx] is not None]
    if not st or not bo:
        print(f'{name}: 样本不足 (stock={len(st)} boost={len(bo)})'); return
    ms, mb = statistics.median(st), statistics.median(bo)
    print(f'{name}: stock_med={ms:.2f} boost_med={mb:.2f} delta={100*(mb-ms)/ms:+.2f}%  (n_stock={len(st)}, n_boost={len(bo)})')
print(f'样本: stock={sum(1 for r in rows if r[0]=="STOCK")} boost={sum(1 for r in rows if r[0]=="BOOST")}')
rep('TRIAD gpu0', 1); rep('TRIAD gpu1', 2); rep('decode tok/s', 3); rep('prefill tok/s', 4)
PY
