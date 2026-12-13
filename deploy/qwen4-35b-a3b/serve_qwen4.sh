#!/bin/bash
# Qwen4-35B-A3B 常驻服务（V100 双卡，llama.cpp b12776）
# 关键点：
#   --ple            : 单独挂 n-gram 表（第 2 分片）
#   -ot ...=CPU      : 表放 128G 内存，不占显存（官方推荐写法）
#   --override-kv    : GGUF 里 tokenizer.ggml.pre="qwen4"，本 build 只注册了 qwen35；
#                      上游 master 里 qwen4 直接映射为 QWEN35 + ignore_merges=true，
#                      这里用等价覆盖，pre_type 与 ignore_merges 完全一致
#   --spec-type draft-mtp : MTP 权重内置在主体 GGUF 的 blk.40.nextn.*，可开投机解码
#
# ⚠️ 2026-12-05 15:40 权重已迁出：$HOME/models/qwen4-35b-a3b 已删除（腾 34G 给 NVFP4），
#    权重在 E:\16_v100模型备份\gguf\qwen4-35b-a3b\，恢复命令见该目录 README；
#    或直接跑 fetch_qwen4.sh 用 hf-mirror 重下（43 MB/s，约 14 分钟）。本脚本本身无需改动。
set -euo pipefail
D=$HOME/models/qwen4-35b-a3b
B=$HOME/llama-b12776/llama-b12776/llama-server
M=$D/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf
P=$D/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf
CTX=${CTX:-16384}
SPEC=${SPEC:-}

exec "$B" \
  -m "$M" --ple "$P" \
  -ngl 999 -fa on -c "$CTX" \
  -ot per_layer_token_embd=CPU \
  --override-kv tokenizer.ggml.pre=str:qwen35,tokenizer.ggml.ignore_merges=bool:true \
  --host 0.0.0.0 --port 8083 \
  --jinja \
  --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0.0 \
  $SPEC \
  --no-warmup
