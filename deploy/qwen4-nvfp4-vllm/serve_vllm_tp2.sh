#!/bin/bash
# Qwen4-35B-A3B-NVFP4 on 2x V100-32G (1Cat-vLLM 1.6.0, TP2)
# 环境变量：TP(默认2) CTX(默认65536) SEQS(默认4) GMU(默认0.78) MTP(1=开原生MTP4) PORT(默认8084) MAXBATCH(默认4096)
#
# 四条实测硬约束（2026-12-05）：
# 1) ALLOC_CONF 必须为空——expandable_segments 会让 PLE 跨进程拷贝报 "PLE H2D copy failed: 1" 并挂死引擎
# 2) MAXBATCH 必须显式给 8192——否则 chunked prefill 的 batch 随 max_model_len 放大，长 prompt 时激活爆显存
# 3) CTX 不要为了"省显存"设小：1Cat 的 mamba align 策略下池容量随 max_model_len 反向增长
#    实测 32K→775,946 tokens / 512K→1,167,282 / 1M→1,181,409（同 GMU 0.92，每 block 23.4 MiB 不变）
# 4) GMU 不能给 0.92：Qwen4 的 QSA 稀疏注意力算子(qsa_mqa_paged)工作区直接向驱动申请显存，
#    0.92 时只剩 284 MiB，任何长请求后必报 "Triton Error [CUDA]: out of memory" 并整机退出。
#    实测 0.86（未分配余量 4.6 GiB）可稳定跑 512K，连续 7 请求含空闲后首请求全过。
set -euo pipefail
# ALLOC_CONF="" 可关闭 expandable_segments（PLE 的跨进程 H2D 拷贝在 expandable 下会报 invalid value）
if [ -n "${ALLOC_CONF-expandable_segments:True}" ]; then
  export PYTORCH_CUDA_ALLOC_CONF="${ALLOC_CONF-expandable_segments:True}"
fi
# tilelang 需要 libz3.so.4.15（系统只有 4.8），用 pip 的 z3-solver 提供的库
export LD_LIBRARY_PATH=/home/ubuntu/vllm-venv/lib/python3.12/site-packages/z3/lib:${LD_LIBRARY_PATH:-}
# RAM-PLE 的 CUDA IPC 需要 pidfd_getfd，依赖 kernel.yama.ptrace_scope=0
M=/home/ubuntu/models/Qwen4-35B-A3B-NVFP4
VLLM=/home/ubuntu/vllm-venv/bin/vllm

# QSA indexer 的 cuBLAS 分支(_qsa_mqa_cublas)会一次性分配 rows × 全序列长度 × 4B 的
# FP32 logits：小 prompt + 长 KV 前缀时(如 rows=1821, 100K 前缀)就要 736 MB 连续块，
# 直接 OOM 打死引擎；1M 长 prefill 反而不崩(走 HMMA page4)。默认关闭该分支。
export VLLM_SM70_QSA_INDEXER_CUBLAS="${QSA_CUBLAS:-1}"

ARGS=(
  serve "$M"
  --served-model-name Qwen4-35B-A3B-NVFP4
  --tensor-parallel-size "${TP:-2}"
  --host 0.0.0.0 --port "${PORT:-8084}"
  --trust-remote-code
  --max-model-len "${CTX:-65536}"
  --max-num-seqs "${SEQS:-4}"
  --gpu-memory-utilization "${GMU:-0.78}"
  --attention-backend FLASH_ATTN_V100
  --dtype half
  --enable-prefix-caching
  --enable-auto-tool-choice
  --tool-call-parser qwen3_coder
  --reasoning-parser qwen3
)

if [ "${MTP:-1}" = "1" ]; then
  ARGS+=(--speculative-config '{"method":"mtp","num_speculative_tokens":4}')
fi

# 长上下文必须限制分块大小，否则默认 batch 会随 max_model_len 放大，激活爆显存
ARGS+=(--max-num-batched-tokens "${MAXBATCH:-4096}")

exec "$VLLM" "${ARGS[@]}"
