"""Probe the actual installed FP16 provider and check frozen-policy behavior."""

import os
import time
from types import SimpleNamespace
from probe import check

import torch
from q4_preheat import preheat
from vllm.config.sm70_native import Sm70NativeConfig
from vllm.model_executor.kernels.linear.sm70_dense import (
    DenseLinearState,
    prepare_dense,
)

assert os.environ["CUDA_VISIBLE_DEVICES"] == "0"
for _ in range(90):
    try:
        check()
        break
    except RuntimeError:
        time.sleep(2)
else:
    raise RuntimeError("busy")
torch.cuda.set_per_process_memory_fraction(0.012)
assert torch.cuda.mem_get_info()[0] > 2200 * 1024**2
native = Sm70NativeConfig()
native.resolve("f16")
torch.manual_seed(16)


def make(k):
    w = torch.randn(1024, k, device="cuda", dtype=torch.float16).mul_(0.01)
    state = DenseLinearState(
        w,
        prefix="fc",
        policy=SimpleNamespace(native=native, dense_f16=True),
        trace=SimpleNamespace(dense_debug=False, qwen_next_trace=False),
        max_m=64,
    )
    prepare_dense(state, force_enable=True, input_parallel=True, suffix_allowed=True)
    return state


with torch.inference_mode():
    check()
    state = make(10240)
    plans = preheat(state, torch.device("cuda:0"))
    print("preheat", plans, "verified 16/16")
    check()
    unseen = make(8192)
    x = torch.ones((2, 8192), dtype=torch.float16, device="cuda")
    out = unseen.apply(x, None)
    assert torch.isfinite(out).all()
    err = (out.float() - unseen.weight.float().sum(dim=1)).abs().max().item()
    after = unseen.native_ops.sm70_gemm_freeze_tuning(x)
    print("plans after unseen", after, "error", err)
    assert after == plans and err < 0.04
    print("PASS")
