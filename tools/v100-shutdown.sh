#!/usr/bin/env bash
# V100-S23 关机前置流程。由 v100.bat 通过 `ssh "bash -s" < 本文件` 送入执行。
#
#   1) 检查在途请求（有就中止，FORCE=1 可跳过）
#   2) 停 v100-monitor —— 先断采集，避免 checkpoint 和写入打架
#   3) 冻结用量账本：WAL checkpoint + integrity_check（坏了就不关机）
#   4) 置 WOL 并复验（失败必须中止 —— 否则下次唤不醒只能去现场按电源）
#   5) poweroff --no-block
#
# 退出码：0 已发关机信号 / 10 有在途请求 / 1 WOL 失败 / 2 账本损坏
#
# 输出纯 ASCII（原因见 v100-status.sh 顶部说明）。禁止 heredoc / read /
# `python3 -`：本脚本从 stdin 读入，抢 stdin 会吃掉后续行。
set -uo pipefail

DB=/home/ubuntu/v100-monitor/usage.db
LOGF=/home/ubuntu/ninfer/logs/systemd-ninfer.log
IFACE=enp5s0
FORCE="${FORCE:-0}"

echo "== V100 shutdown preflight =="

# ---------- 1) 在途请求 ----------
line=$(grep -a "throughput interval" "$LOGF" 2>/dev/null | tail -1)
running=$(printf '%s' "$line" | sed -n 's/.*running=\([0-9]\+\).*/\1/p')
waiting=$(printf '%s' "$line" | sed -n 's/.*waiting=\([0-9]\+\).*/\1/p')
running=${running:-0}
waiting=${waiting:-0}
if [ "$running" -gt 0 ] || [ "$waiting" -gt 0 ]; then
  echo "  WARN in-flight requests: running=$running waiting=$waiting"
  if [ "$FORCE" != "1" ]; then
    echo "  ABORT not powered off (use FORCE=1 to override)"
    exit 10
  fi
  echo "  FORCE=1, continue"
else
  echo "  in-flight: none"
fi

# ---------- 2) 停采集 ----------
if systemctl --user is-active --quiet v100-monitor 2>/dev/null; then
  systemctl --user stop v100-monitor
  echo "  monitor stopped (collector detached)"
else
  echo "  monitor already stopped"
fi

# ---------- 3) 冻结账本 ----------
python3 -c "
import sqlite3, os, sys
p = '$DB'
if not os.path.exists(p):
    print('  ledger not found, skip'); sys.exit(0)
c = sqlite3.connect(p)
busy, walf, ckpt = c.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
ok = c.execute('PRAGMA integrity_check').fetchone()[0]
n = c.execute('SELECT count(*) FROM usage_event').fetchone()[0]
last = c.execute('SELECT ts_text FROM usage_event ORDER BY ts DESC LIMIT 1').fetchone()
c.close()
print('  checkpoint busy=%d wal_frames=%d merged=%d' % (busy, walf, ckpt))
print('  ledger rows=%d last=%s' % (n, last[0] if last else '-'))
print('  integrity=%s' % ok)
sys.exit(0 if ok == 'ok' else 2)
"
rc=$?
if [ "$rc" -ne 0 ]; then
  echo "  ERR ledger integrity check failed (rc=$rc), refuse to power off"
  exit 2
fi

# ---------- 4) WOL ----------
if [ "$(id -u)" -eq 0 ]; then
  ethtool -s "$IFACE" wol g 2>/dev/null
  wols=$(ethtool "$IFACE" 2>/dev/null | sed -n 's/.*Wake-on:[[:space:]]*\(.*\)/\1/p' | head -1)
else
  python3 "$HOME/bin/sudo_do.py" "ethtool -s $IFACE wol g" >/dev/null 2>&1
  wols=$(python3 "$HOME/bin/sudo_do.py" "ethtool $IFACE | grep -i 'Wake-on:'" 2>/dev/null \
         | sed -n 's/.*Wake-on:[[:space:]]*\(.*\)/\1/p' | head -1)
fi
case "$wols" in
  *g*)
    echo "  WOL set to g (verified)"
    ;;
  *)
    echo "  ERR WOL not set (Wake-on=${wols:-unknown}), refuse to power off"
    echo "      otherwise next boot needs a physical power button. check: ethtool $IFACE"
    exit 1
    ;;
esac

# ---------- 5) 关机 ----------
echo "  sending poweroff --no-block ..."
if [ "$(id -u)" -eq 0 ]; then
  systemctl poweroff --no-block 2>/dev/null
else
  python3 "$HOME/bin/sudo_do.py" "systemctl poweroff --no-block" >/dev/null 2>&1
fi
echo "  poweroff signal sent"
exit 0
