#!/usr/bin/env bash
# 设置电子税务局「全量发票查询」的开票日期区间（TDesign 日期框）。
#
#   bash etax_set_range.sh 2026-10-01 2026-11-30 [TABID]
#
# 实现见 etax_set_range.py（两阶段：evaluate 导航 + 真实点击）。
# 输出一行 JSON，退出码 0=两侧都成功 / 2=入参错 / 3=有一侧失败。
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/etax_set_range.py" "$@"
