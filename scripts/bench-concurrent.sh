#!/usr/bin/env bash
# 并发基准：同时发 N 个请求，测总吞吐与单请求速度
# 用法: bench_concurrent.sh <N> <tag>
N="$1"; TAG="$2"
KEY=$(python3 -c "import json;print(json.load(open('/home/ubuntu/Strata/strata-orca-iq4_xs.json'))['api_key'])")
LOG=/home/ubuntu/logs/serve-$TAG.log
PROMPT="写一段三百字左右的家用净水器产品介绍"

if [[ -z "$N" || "$N" == "0" ]]; then
  echo "[$TAG] 基准: 串行 1 路"
  for i in 1 2 3; do
    curl -s -m 180 http://127.0.0.1:8080/v1/chat/completions -H "Authorization: Bearer $KEY" \
      -H "Content-Type: application/json" \
      -d "{\"model\":\"orca-qwen3.8-flash-next-uncensored-iq4_xs\",\"messages\":[{\"role\":\"user\",\"content\":\"$PROMPT\"}],\"max_tokens\":300,\"stream\":false}" \
      -o /dev/null
  done
  S=$(grep -aE "done: .* tok/s" "$LOG" | tail -3 | sed -E "s/.*\(([0-9.]+) tok\/s\).*/\1/" | paste -sd+ - | bc)
  echo "[$TAG] 串行 3 次的 tok/s: $S"
  exit 0
fi

echo "[$TAG] 并发 $N 路（同时发）"
START=$(date +%s.%N)
for i in $(seq 1 "$N"); do
  (
    curl -s -m 240 http://127.0.0.1:8080/v1/chat/completions -H "Authorization: Bearer $KEY" \
      -H "Content-Type: application/json" \
      -d "{\"model\":\"orca-qwen3.8-flash-next-uncensored-iq4_xs\",\"messages\":[{\"role\":\"user\",\"content\":\"$PROMPT\"}],\"max_tokens\":300,\"stream\":false}" \
      -o /dev/null
  ) &
done
wait
END=$(date +%s.%N)
echo "[$TAG] $N 路总耗时: $(python3 -c "print(f'{$END-$START:.1f}s')")"
echo "--- 引擎日志（每路各自的 tok/s）---"
grep -aE "done: .* tok/s" "$LOG" | tail -"$N" | sed -E "s/.*done: ([0-9]+) tokens in ([0-9]+) s \(([0-9.]+) tok\/s\).*/  \1 tokens in \2s = \3 tok\/s/" | cut -c1-90
