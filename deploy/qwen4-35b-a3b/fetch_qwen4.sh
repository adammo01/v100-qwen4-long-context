#!/bin/bash
# 下载 Qwen4-35B-A3B GGUF（V100 用）
# 依据 unsloth 官方 engram README：
#   - 每个量化两片，第 2 片只装 n-gram 表（per_layer_token_embd）
#   - 表可用 --ple 单独加载，-ot per_layer_token_embd=CPU 把表放内存，不占显存
#   - MTP 已内置在主体量化里，无需单独下
set -euo pipefail
export HF_ENDPOINT=https://hf-mirror.com
DEST=$HOME/models/qwen4-35b-a3b
mkdir -p "$DEST"

echo "=== 磁盘基线 ==="; df -h / | tail -1

~/comfy-venv/bin/hf download unsloth/Qwen4-35B-A3B-GGUF \
  --include "UD-Q4_K_XL/*" \
  --include "mmproj-F16.gguf" \
  --local-dir "$DEST" \
  --max-workers 8

echo "=== 下载完成 ==="
df -h / | tail -1
du -sh "$DEST"
find "$DEST" -name '*.gguf' -printf '%10s  %p\n' | sort -rn
