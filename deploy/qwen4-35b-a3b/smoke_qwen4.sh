#!/bin/bash
# Qwen4-35B-A3B 在 V100 双卡上的冒烟测试
# 参数依据 unsloth 官方示例：-ngl 999 -fa on --jinja -ot per_layer_token_embd=CPU
set -euo pipefail
D=$HOME/models/qwen4-35b-a3b
B=$HOME/llama-b12776/llama-b12776/llama-cli
M=$D/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf
P=$D/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf

for f in "$M" "$P" "$B"; do
  [ -f "$f" ] || { echo "MISSING: $f"; exit 2; }
done

echo "=== 主体 $(stat -c%s "$M" | awk '{printf "%.2f GB",$1/1e9}') / 表 $(stat -c%s "$P" | awk '{printf "%.2f GB",$1/1e9}') ==="
gpu_before=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | tr '\n' ' ')
echo "加载前显存: $gpu_before MiB"

t0=$(date +%s)
"$B" -m "$M" --ple "$P" \
  -ngl 999 -fa on -c 4096 -n 128 \
  -ot per_layer_token_embd=CPU \
  --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.0 \
  --no-warmup \
  -p "用一句话说明你是谁。" \
  2>&1 | tail -40
t1=$(date +%s)

echo "=== 总耗时 $((t1-t0))s ==="
echo "=== 加载后显存 ==="
nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv,noheader
