#!/usr/bin/env bash
# V100-S23 重启后自动恢复脚本
#
# 用途：机器重启（或 GPU 掉线后冷启动）回来时，一条命令恢复全部状态并验证。
# 在控制机（Windows / Git Bash）上执行：
#   bash scripts/recover-v100-after-reboot.sh
#
# 做的事：
#   1. 等 SSH 可用
#   2. 验证两张 V100 都被 nvidia-smi 识别（重启后应自动恢复）
#   3. 重设 GPU 锁频 1380MHz + 持久化（ECC 关闭需 nvidia-smi --ecc-config 0，已持久化到显卡）
#   4. 确认 ulimit -l unlimited（PLE 表锁内存）
#   5. 恢复 v100-monitor（8770 监控页）
#   6. 起 Strata（Orca 无审查 IQ4_XS）
#   7. 实测基准 + Web UI 验证
set -uo pipefail

HOST="${HOST:-192.168.1.53}"
USER_="${USER_:-ubuntu}"
KEY="${KEY:-$HOME/.ssh/id_ed25519}"
SSH="ssh -o ConnectTimeout=10 -o BatchMode=no -i $KEY $USER_@$HOST"
SCP="scp -i $KEY"

say() { printf '\n=== %s ===\n' "$*"; }

say "1/7 等待 SSH 就绪"
for i in $(seq 1 60); do
  if timeout 6 bash -c "cat < /dev/null > /dev/tcp/$HOST/22" 2>/dev/null; then
    echo "  22 端口已开（第 ${i} 次探测）"; break
  fi
  sleep 10
done
if ! $SSH 'echo UP' 2>/dev/null | grep -q UP; then
  echo "FAIL: SSH 仍不可达，主机可能未完成启动。请到机柜检查 BIOS/POST。"
  exit 2
fi

say "2/7 验证 GPU"
$SSH 'nvidia-smi --query-gpu=index,name,memory.total,pcie.link.width.current --format=csv,noheader'
COUNT=$($SSH 'nvidia-smi --query-gpu=index --format=csv,noheader 2>/dev/null | wc -l')
echo "  识别到 $COUNT 张卡（应为 2）"
if [ "$COUNT" -ne 2 ]; then
  echo "FAIL: 未识别到两张 V100。需物理冷启动（断电 30 秒）。"
  exit 3
fi

say "3/7 重设 GPU 锁频与持久化"
# ⚠️ 不要再用 setpci 重置 PCIe 链路：本机 root port 电气宽度就是 x8，
#    setpci Secondary Bus Reset 曾导致 GPU0 驱动掉线、必须整机重启才恢复。
source <($SSH 'grep -m1 "^export SUDO_PASS=" ~/bin/s23-kill.sh')
$SSH "printf '%s\n' '$SUDO_PASS' | sudo -S -p '' bash -c '
  nvidia-smi --lock-gpu-clocks=1380,1380 >/dev/null 2>&1
  nvidia-smi --persistence-mode 1 >/dev/null 2>&1
  nvidia-smi --query-gpu=index,clocks.gr,persistence_mode --format=csv,noheader
'" 2>&1 | grep -vi password

say "4/7 确认 memlock"
$SSH 'grep -h memlock /etc/security/limits.d/99-strata-memlock.conf 2>/dev/null | head -2 || echo "  WARN: limits.d 配置不存在"'

say "5/7 恢复 v100-monitor（8770）"
$SSH "source <(grep -m1 '^export SUDO_PASS=' ~/bin/s23-kill.sh); printf '%s\n' \"\$SUDO_PASS\" | sudo -S -p '' systemctl --user start v100-monitor.service 2>/dev/null || systemctl start v100-monitor 2>/dev/null; sleep 3; curl -s -m 4 -o /dev/null -w '  monitor 8770 http=%{http_code}\n' http://127.0.0.1:8770/" 2>&1 | grep -vi password | tail -3

say "6/7 起 Strata（Orca 无审查 IQ4_XS）"
$SSH 'ls -la ~/models/orca-iq4_xs/*.gguf 2>/dev/null | awk "{print \"  GGUF:\", \$5, \"bytes\"}"; ls ~/Strata-data/packs/orca-iq4_xs/ 2>/dev/null | tr "\n" " "; echo'
# 用已验证的配置重启（spec 文件在服务器上）
$SSH 'cat > /tmp/s_recover.json <<EOF
{"ctx":"262144","kvres":"16384","spec":"3","suffix":"3","layer_split":"auto","spec_min_p":"0.5","prefill":"auto","short_read":"32","vram_reserve":"1024"}
EOF
bash ~/bin/restart-strata.sh recover /tmp/s_recover.json 2>&1 | tail -3'

say "7/7 等就绪并实测"
for i in $(seq 1 45); do
  C=$(timeout 6 $SSH 'curl -s -m 3 -o /dev/null -w "%{http_code}" http://127.0.0.1:8080/ 2>/dev/null' 2>/dev/null)
  if echo "$C" | grep -qE "200|401|403"; then echo "  READY（${i}×10s）"; break; fi
  sleep 10
done
$SSH 'grep -aiE "experts resident|expert cache .* slots|ready:" ~/Strata/strata-orca-iq4_xs.log 2>/dev/null | tail -4 | cut -c1-170'
$SSH 'bash ~/bin/bench-strata.sh "recover" ~/logs/serve-recover.log 2>&1 | tail -3'

echo
echo "完成。若基准异常，先看 ~/logs/serve-recover.log 与 nvidia-smi。"