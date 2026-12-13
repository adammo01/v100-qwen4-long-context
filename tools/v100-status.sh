#!/usr/bin/env bash
# V100-S23 状态速览。本地直接跑，或由 v100.bat 通过 `ssh "bash -s" < 本文件` 送入执行。
#
# 输出必须是纯 ASCII：
#   远端 echo 出来的是 UTF-8 字节，经 SSH 到中文 Windows 的 cmd（代码页 936）
#   会被按 GBK 解释，中文全变成"绛夊緟"这种乱码。而 chcp 65001 又会踩
#   "65001 + 中文路径" 的老坑（本仓库路径就含中文）。所以远端只说英文，
#   中文只留在注释里。度符号也别用（用 C），货币用 CNY。
#
# 注意：可能以 `bash -s` 方式从 stdin 读取，所以本文件里绝不能出现
# heredoc / read / `python3 -` 这类会抢 stdin 的写法——那会把后面的脚本行吃掉。
# 需要给 python 喂代码时一律用 `python3 -c "..."`。
set -uo pipefail

echo "== $(hostname)  $(date '+%F %T') =="
uptime | sed 's/^ *//'
echo

echo "--- services ---"
for u in ninfer-serve loopguard think-gate jev-style; do
  printf '  %-14s %s\n' "$u" "$(systemctl is-active "$u" 2>/dev/null)"
done
printf '  %-14s %s\n' "v100-monitor" "$(systemctl --user is-active v100-monitor 2>/dev/null)"
echo

echo "--- engine (last 1s sample) ---"
grep -a "throughput interval" /home/ubuntu/ninfer/logs/systemd-ninfer.log 2>/dev/null \
  | tail -1 | sed 's/.*ninfer-serve: //' | sed 's/^/  /'
echo

echo "--- resources ---"
free -g 2>/dev/null | awk 'NR==2{printf "  %-5s total %4s GiB  used %4s  avail %4s\n",$1,$2,$3,$7}'
df -h / 2>/dev/null | awk 'NR==2{printf "  disk /   %s used %s free %s (%s)\n",$2,$3,$4,$5}'
nvidia-smi --query-gpu=index,temperature.gpu,power.draw,memory.used --format=csv,noheader,nounits 2>/dev/null \
  | awk -F', ' '{printf "  GPU%s  %sC  %sW  mem %sMiB\n",$1,$2,$3,$4}'
echo

echo "--- context ledger ---"
curl -s -m 5 http://127.0.0.1:8770/api/usage/snapshot 2>/dev/null | python3 -c "
import sys, json
try:
    d = json.load(sys.stdin)['data']
except Exception:
    print('  monitor not responding (v100-monitor down?)')
    raise SystemExit(0)
a, t = d['all'], d['today']
print('  all    %6d req / %7.1fM tok / hit %5.1f%% / %.2fM tok/h' % (
    a['req'], a['total_tok'] / 1e6, a['cache_hit_pct'], a['per_hour_window'] / 1e6))
print('  today  %6d req / %7.1fM tok / hit %5.1f%% / equiv CNY %.2f' % (
    t['req'], t['total_tok'] / 1e6, t['cache_hit_pct'], t['ds_yuan']))
print('  rows   %6d' % d['db']['rows'])
"
