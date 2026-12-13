#!/usr/bin/env bash
# Qwen4 / 1Cat-vLLM 1.6.1, dual V100. Environment overrides are intentional.
set -euo pipefail
CTX=${CTX:-524288}
SEQS=${SEQS:-4}
MAXBATCH=${MAXBATCH:-4096}
GMU=${GMU:-0.78}
MTP_TOKENS=0 # Replaced by verified DFlash2-7 below.
LONG_PREFILL_CAP=${LONG_PREFILL_CAP:-2048}
if [[ ${MTP:-1} == 0 ]]; then
    MTP_TOKENS=0
fi
PORT=${PORT:-8084}
ADMISSION_GUARD=${ADMISSION_GUARD:-1}
export QWEN_ADMISSION_TOKENS=${QWEN_ADMISSION_TOKENS:-589824}
export PYTHONPATH="/home/ubuntu/qwen4-longctx-qualification-20261205:${PYTHONPATH:-}"
MODEL_PATH=${MODEL_PATH:-/home/ubuntu/models/Qwen4-35B-A3B-NVFP4}
VLLM_BIN=${VLLM_BIN:-/home/ubuntu/vllm-161-venv/bin/vllm}

# Clearing the override must also clear inherited allocator configuration.
# Empty ALLOC_CONF was already required by the original PLE IPC setup.
unset PYTORCH_CUDA_ALLOC_CONF PYTORCH_ALLOC_CONF
if [[ -n ${ALLOC_CONF:-} ]]; then
    export PYTORCH_CUDA_ALLOC_CONF="$ALLOC_CONF"
fi
export LD_LIBRARY_PATH="/home/ubuntu/vllm-161-venv/lib/python3.12/site-packages/z3/lib:${LD_LIBRARY_PATH:-}"
export VLLM_SM70_QSA_INDEXER_CUBLAS=${QSA_CUBLAS:-1}
export VLLM_QWEN4_QSA_RUNTIME_PREWARM=${QSA_PREWARM:-1}
if [[ "$VLLM_QWEN4_QSA_RUNTIME_PREWARM" == 1 ]]; then
    "$(dirname "$VLLM_BIN")/python" - <<'PY'
import importlib.util
from pathlib import Path
root = Path(importlib.util.find_spec("vllm").origin).parent / "v1/worker"
if (not (root / "qsa_runtime_prewarm.py").is_file()
        or "prewarm_qwen4_qsa(self.model_config, self.cache_config)" not in (root / "gpu_worker.py").read_text()):
    raise SystemExit("QSA runtime prewarm hook is missing; install the reviewed patch before enabling this profile")
PY
fi

args=(serve "$MODEL_PATH" --served-model-name Qwen4-35B-A3B-NVFP4
    --tensor-parallel-size 2 --host 0.0.0.0 --port "$PORT"
    --trust-remote-code --dtype half --attention-backend FLASH_ATTN_V100
    --max-model-len "$CTX" --max-num-seqs "$SEQS"
    --gpu-memory-utilization "$GMU" --max-num-batched-tokens "$MAXBATCH"
    --enable-prefix-caching --enable-auto-tool-choice
    --tool-call-parser qwen3_coder --reasoning-parser qwen3)
if [[ "$ADMISSION_GUARD" == 1 ]]; then
    if [[ "$CTX" != 524288 || "$SEQS" != 4 || "$GMU" != 0.78 || "$QWEN_ADMISSION_TOKENS" != 589824 ]]; then
        echo 'Admission profile is qualified only for CTX=524288 SEQS=4 GMU=0.78 budget=589824; requalify other settings or explicitly set ADMISSION_GUARD=0.' >&2
        exit 1
    fi
    args+=(--api-server-count 1 --middleware admission_guard.AdmissionGuard
        --limit-mm-per-prompt '{"image":32,"video":0,"audio":0}'
        --mm-processor-kwargs '{"do_resize":false,"size":{"longest_edge":4194304,"shortest_edge":1024}}'
        --mm-encoder-batch-size 1)
fi
if (( ${LONG_PREFILL_CAP:-0} > 0 )); then
    args+=(--long-prefill-token-threshold "$LONG_PREFILL_CAP")
fi
if (( MTP_TOKENS > 0 )); then
    args+=(--speculative-config "{\"method\":\"mtp\",\"num_speculative_tokens\":$MTP_TOKENS}")
fi
if [[ ${MTP:-1} != 0 && ${SPECULATION:-1} != 0 ]]; then
args+=(--speculative-config '{"method":"dflash","model":"/home/ubuntu/models/Qwen4-35B-A3B-Dflash2-162f0a55","num_speculative_tokens":7}')
printf 'Speculation: DFlash2-7, pinned draft 162f0a55\n'
fi
printf 'Qwen4 launch: CTX=%s SEQS=%s MAXBATCH=%s GMU=%s MTP=%s PORT=%s\n' \
    "$CTX" "$SEQS" "$MAXBATCH" "$GMU" "$MTP_TOKENS" "$PORT"
printf 'Long prefill cap=%s; QSA runtime prewarm=%s\n' \
    "${LONG_PREFILL_CAP:-0}" "$VLLM_QWEN4_QSA_RUNTIME_PREWARM"
if [[ ${1:-} == --check ]]; then
    printf '%q ' "$VLLM_BIN" "${args[@]}"
    printf '\n'
    exit 0
fi
exec "$VLLM_BIN" "${args[@]}"
