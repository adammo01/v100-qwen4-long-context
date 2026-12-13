#!/usr/bin/env bash
# V100 HBM2 时钟控制 —— 部署/回滚/自检 一体脚本
#
# 背景: NVIDIA 官方驱动把 Tesla V100 的 HBM2 PLL 锁在 877.5 MHz (NDIV 65)。
#       V100S 出厂规格是 1107 MHz (NDIV 82)，即硬件本可以做 +26% 带宽，
#       被驱动按产品线写死。本脚本用 FBR-ROM 的 v100-unlock 直接写 BAR0
#       的 HBMPLL 多播系数寄存器 (0x98BC98)，保留官方驱动不动。
#
# 关键安全属性:
#   - 不换驱动, 不卸载 nvidia.ko, 不重启
#   - 16 个 HBM 分区 PLL 全部锁定后才算成功, 失败自动写回原值
#   - 36-bit DRAM 周期计数器做硬件计量验证 (不信任 nvidia-smi 上报值)
#   - 两卡原子: 一张失败全部回滚
#   - volatile: 重启回 877.5, 由 systemd user unit v100-hbm-unlock.service 重施
#
# 用法:
#   hbm_ctl.sh status              # 只读: 显示每卡实测频率
#   hbm_ctl.sh apply [档位]         # 应用时钟
#        档位: 78 (1053MHz, 已验证) | 80 (1080MHz) | 82 (1107MHz, 需自行验证)
#             不带参数 = 78
#   hbm_ctl.sh restore             # 恢复到 877.5 MHz 原厂
#   hbm_ctl.sh bench [轮数]         # STOCK/BOOST 交替 A/B 实测

set -uo pipefail

UNLOCK="/home/ubuntu/fbr/demo/v100-unlock"
SUDO="/home/ubuntu/bin/sudo_do.py"
BW="/home/ubuntu/exp/hbm_bw"
LOG="/home/ubuntu/v100-monitor/hbm-unlock.log"

as_root() {
  # 走既有 root 通道, 不在命令行出现密码
  python3 "$SUDO" "$*" 2>&1 | tee -a "$LOG"
}

usage() {
  cat <<'EOF'
用法: hbm_ctl.sh <command> [arg]

  status              显示每张 V100 的实测 HBM2 频率 (只读)
  apply [ndiv]        应用 HBM2 时钟, ndiv 默认 78 (1053 MHz)
  restore             恢复原厂 877.5 MHz
  bench [rounds]      STOCK/BOOST 交替 A/B 实测, 默认 4 轮
  check               全面自检: 时钟 + ECC + Xid + 引擎健康

档位对照:
  ndiv 65 =  877.5 MHz  原厂 (NVDA 锁定)
  ndiv 78 = 1053.0 MHz  +20%  生产默认, 本机已验证 (30 轮 soak 零 ECC 增长)
  ndiv 80 = 1080.0 MHz  +23%  短跑档, 未在本机验证
  ndiv 82 = 1107.0 MHz  +26%  V100S 出厂规格, 本机实测产生 125 个 double-bit
                   ECC 错误, 生产环境不要用
EOF
}

cmd_status() {
  as_root "$UNLOCK status"
}

cmd_apply() {
  local ndiv="${1:-78}"
  if [ "$ndiv" = "82" ]; then
    cat >&2 <<'WARN'
警告: 1107 MHz (ndiv 82) 在本机实测产生了 125 个 Double-Bit Device Memory ECC
      错误 (不可纠正的数据损坏), 发生在 GPU1 0000:03:00.0。
      该档位虽实测 decode 126.9 tok/s (vs 1053 档 123.8), 但:
        - FBR 作者明确标注该档位未做 memtest 验证
        - nvdriver issue #76 报告 V100-PCIE 在 1107 出 NaN logits 与 GPU 挂起
      生产环境请用 78 (1053 MHz)。仅在明确知晓风险时使用 82。
WARN
  fi
  case "$ndiv" in
    78) as_root "$UNLOCK apply" ;;
    80) as_root "$UNLOCK apply --sprint" ;;
    82) as_root "$UNLOCK apply --ndiv 82" ;;
    *)  as_root "$UNLOCK apply --ndiv $ndiv" ;;
  esac
  echo "--- 复核 ---"
  as_root "$UNLOCK status"
}

cmd_restore() {
  as_root "$UNLOCK restore"
  echo "--- 复核 ---"
  as_root "$UNLOCK status"
}

cmd_bench() {
  local rounds="${1:-4}"
  rm -f /tmp/ab_hbm_results.csv
  bash /home/ubuntu/exp/ab_hbm.sh "$rounds"
}

cmd_check() {
  echo "=== 1. HBM2 时钟 ==="
  as_root "$UNLOCK status"
  echo
  echo "=== 2. GPU 状态 ==="
  nvidia-smi --query-gpu=index,name,clocks.current.sm,clocks.current.memory,utilization.gpu,memory.used,temperature.gpu,power.draw --format=csv
  echo
  echo "=== 3. ECC (应全 0) ==="
  nvidia-smi -q -d ECC 2>/dev/null | grep -E 'Single Bit|Double Bit' -A4 \
    | grep -E 'Device Memory|Register File|L1 Cache|L2 Cache' | sed 's/^/  /'
  echo
  echo "=== 4. Xid / 内核错误 (应为空) ==="
  dmesg 2>/dev/null | grep -iE 'xid|nvrm.*error|fell off the bus' | tail -10
  echo "  (以上为空 = 无错误)"
  echo
  echo "=== 5. 推理引擎健康 ==="
  curl -s -m 5 -o /dev/null -w "  8082 http=%{http_code}\n" http://127.0.0.1:8082/v1/models
  curl -s -m 5 -o /dev/null -w "  8770 http=%{http_code}\n" http://127.0.0.1:8770/
  echo
  echo "=== 6. 开机重施单元 ==="
  systemctl --user is-enabled v100-hbm-unlock.service 2>&1 | sed 's/^/  enabled=/'
  systemctl --user is-active v100-hbm-unlock.service 2>&1 | sed 's/^/  active=/'
}

case "${1:-}" in
  status)  cmd_status ;;
  apply)   shift; cmd_apply "${1:-78}" ;;
  restore) cmd_restore ;;
  bench)   shift; cmd_bench "${1:-4}" ;;
  check)   cmd_check ;;
  ""|-h|--help|help) usage ;;
  *) echo "未知命令: $1" >&2; usage; exit 2 ;;
esac
