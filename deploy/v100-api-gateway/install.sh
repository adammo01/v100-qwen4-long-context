#!/usr/bin/env bash
# 安装/更新 V100 API 网关（用户级 systemd）。幂等：key 已存在则保留。
# 凭据不打印；key 只写在 600 文件里。
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
UD="$HOME/.config/systemd/user"
KEYF="$HOME/.vllm-api-key"

mkdir -p "$UD"

if [ ! -s "$KEYF" ]; then
  ( umask 077; openssl rand -hex 24 > "$KEYF" )
  echo "generated key -> $KEYF (600, 不打印)"
else
  echo "existing key kept -> $KEYF"
fi
chmod 600 "$KEYF"

install -m 644 "$DIR/v100-api-gateway.service" "$UD/v100-api-gateway.service"
systemctl --user daemon-reload
systemctl --user enable --now v100-api-gateway.service
sleep 2

echo -n "is-active: "
systemctl --user is-active v100-api-gateway.service
echo -n "is-enabled: "
systemctl --user is-enabled v100-api-gateway.service
if ss -lnt 2>/dev/null | grep -q '127.0.0.1:8085'; then
  echo "listening: 127.0.0.1:8085"
else
  echo "ERR not listening on 8085"
  journalctl --user -u v100-api-gateway -n 15 --no-pager 2>/dev/null | tail -15
  exit 1
fi
