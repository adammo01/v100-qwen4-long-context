#!/usr/bin/env bash
# Qwen4 / 1Cat-vLLM 1.6.0, dual V100. Environment overrides are intentional.
set -euo pipefail
CTX=${CTX:-524288}
SEQS=${SEQS:-4}
MAXBATCH=${MAXBATCH:-4096}
GMU=${GMU:-0.78}
MTP_TOKENS=${MTP_TOKENS:-4}
LONG_PREFILL_CAP=${LONG_PREFILL_CAP:-2048}
if [[ ${MTP:-1} == 0 ]]; then
    MTP_TOKENS=0
fi
PORT=${PORT:-8084}
ADMISSION_GUARD=${ADMISSION_GUARD:-1}
export QWEN_ADMISSION_TOKENS=${QWEN_ADMISSION_TOKENS:-589824}
REPO_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
export PYTHONPATH="$REPO_DIR/runtime:${PYTHONPATH:-}"
: "${MODEL_PATH:?Set MODEL_PATH to the local Qwen4-35B-A3B-NVFP4 directory}"
VLLM_BIN=${VLLM_BIN:-$(command -v vllm || true)}
[[ -x "$VLLM_BIN" ]] || { echo 'Set VLLM_BIN to your reviewed venv/bin/vllm' >&2; exit 1; }
PYTHON_BIN="$(dirname "$VLLM_BIN")/python"
HOST=${HOST:-127.0.0.1}

# Clearing the override must also clear inherited allocator configuration.
# Empty ALLOC_CONF was already required by the original PLE IPC setup.
unset PYTORCH_CUDA_ALLOC_CONF PYTORCH_ALLOC_CONF
if [[ -n ${ALLOC_CONF:-} ]]; then
    export PYTORCH_CUDA_ALLOC_CONF="$ALLOC_CONF"
fi
Z3_LIB=$("$PYTHON_BIN" -c 'import sysconfig; print(sysconfig.get_path("purelib") + "/z3/lib")')
if [[ -d "$Z3_LIB" ]]; then
    export LD_LIBRARY_PATH="$Z3_LIB:${LD_LIBRARY_PATH:-}"
fi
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
    --tensor-parallel-size 2 --host "$HOST" --port "$PORT"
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
