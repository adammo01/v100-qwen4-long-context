#!/usr/bin/env bash
# Orca 无审查版 IQ4_XS：转换 pack + 生成配置 + 起服务
#
# 前置：fetch-orca-iq4xs.sh 已完成（GGUF 在 models/orca-iq4_xs/）
#
# 与 ORCA.md 的差异（按我们硬件改）：
#   - IQ4_XS 而非 IQ3_XXS（ORCA.md 只验证过 IQ3_XXS，但 iq_pack.py 的
#     NATIVE_PLE_KEY 含 IQ4_XS，工具链支持；这一步是本方案的风险点）
#   - --spec 6 + --suffix-draft 3（我们要"整机拉满"；我们之前是 --spec 2）
#   - --layer-split auto（两卡分层；注意与 --peer-device 互斥）
#   - --max-context 262144（原生上下文，不做 yarn 拉伸，省 CPU）
#   - STRATA_CPU_IQ_ALL_EXACT1=1（Xeon E5-2698B v3 只有 AVX2，无 AVX-512）
#
# ⚠️ 0.1.59 已移除 --vram-reserve-mib / --resident-budget-gib（11-24 那套配置用的就是它们）。
#    新机制是 --expert-cache auto + --mmap-experts / --resident-cpu-experts / --shared-expert-arena，
#    本脚本不显式传这些，走引擎默认。
set -euo pipefail

GGUF="/home/ubuntu/models/orca-iq4_xs/Qwen3.8-Flash-Next-Uncensored.IQ4_XS.gguf"
PACK="/home/ubuntu/Strata-data/packs/orca-iq4_xs"
STRATA="/home/ubuntu/Strata"
VENV_PY="$STRATA/.venv/bin/python3"
ENGINE="$STRATA/engine-cuda12/strata"

export PYTHONPATH="$STRATA/third_party/llama.cpp/gguf-py"

if [[ ! -f "$GGUF" ]]; then
  echo "FAIL: 找不到 GGUF $GGUF" >&2
  exit 2
fi

# ---------------------------------------------------------------- 1. 转换 pack
if [[ -f "$PACK/index.txt" ]]; then
  echo "[1/3] pack 已存在，跳过转换：$PACK"
else
  echo "[1/3] 转换 pack（--compat-bf16，不写 experts.bin 以省 ~90GB 磁盘）"
  mkdir -p "$PACK"
  cd "$STRATA"
  # --compat-bf16: Qwen4Exp 几何，hyperconnection/小投影/PLE key 按 BF16 展开
  # 不加 --experts-bin: 引擎直接从 GGUF 读专家，不额外占磁盘
  "$VENV_PY" tools/iq_pack.py \
    --gguf "$GGUF" \
    --out "$PACK" \
    --compat-bf16
fi

echo "--- pack 内容 ---"
ls -la "$PACK"
du -sh "$PACK"

# ---------------------------------------------------------------- 2. 生成配置
CFG="$STRATA/strata-orca-iq4_xs.json"
echo "[2/3] 写配置 $CFG"
cat > "$CFG" <<JSON
{
  "exe": "$ENGINE",
  "args": [
    "--pack", "$PACK",
    "--native", "$GGUF",
    "--ple-gguf", "$GGUF",
    "--expert-profile", "$STRATA/data/expert-profile.bin",
    "--expert-cache", "auto",
    "--prefill", "auto",
    "--spec", "6",
    "--suffix-draft", "3",
    "--spec-min-p", "0.5",
    "--mtp", "/home/ubuntu/models/mtp/rt",
    "--mtp-draft-vocab", "$STRATA/data/draft_vocab_en.bin",
    "--max-context", "262144",
    "--kv", "int8",
    "--kv-grow",
    "--layer-split", "auto"
  ],
  "cwd": "$STRATA",
  "tokenizer": "$PACK/tokenizer",
  "model_name": "orca-qwen3.8-flash-next-uncensored-iq4_xs",
  "log": "$STRATA/strata-orca-iq4_xs.log",
  "lib_dirs": [
    "/usr/local/cuda-12.9/bin",
    "/usr/local/cuda-12.9/lib64"
  ],
  "port": 8080,
  "cuda": 12,
  "gpu": [0, 1],
  "gpus_asked": true,
  "host": "0.0.0.0",
  "api_key": "strata-v100-local"
}
JSON
echo "--- 配置 ---"
cat "$CFG"

# ---------------------------------------------------------------- 3. 起服务
echo "[3/3] 起服务（前台，日志到 stdout）"
export STRATA_EXPERIMENTAL_SM60=1
export STRATA_SM70_TABLE=1
export STRATA_CPU_IQ_ALL_EXACT1=1
export CUDA_VISIBLE_DEVICES=0,1
export PATH="/usr/local/cuda-12.9/bin:$PATH"
export LD_LIBRARY_PATH="/usr/local/cuda-12.9/lib64:${LD_LIBRARY_PATH:-}"

cd "$STRATA"
exec "$VENV_PY" -m serve.server --engine strata --config "$CFG" --port 8080
