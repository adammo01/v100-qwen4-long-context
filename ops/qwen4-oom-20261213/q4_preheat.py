"""Use 1Cat's native per-policy freeze after measuring the TP2 draft FC."""

import torch
from vllm.v1.worker.gpu_worker import Worker


@torch.inference_mode()
def preheat(state, device):
    if (
        tuple(state.weight.shape) != (1024, 10240)
        or state.weight.dtype != torch.float16
    ):
        raise RuntimeError("unexpected DFlash2 TP2 FC geometry")
    if (
        not state._sm70_f16_prepared
        or state.native_ops is None
        or state._sm70_f16_tm_weight is None
    ):
        raise RuntimeError("FP16 packed provider unavailable")
    # No global RNG use or model state updates. Exercise the same projection
    # and native policy as non-graph inference, before concurrent requests.
    x = (
        torch.arange(16 * 10240, device=device, dtype=torch.int32)
        .remainder_(127)
        .sub_(63)
        .half()
        .view(16, 10240)
        .div_(256)
    )

    def project(m):
        y = state.apply(x[:m], None)
        if y is None or tuple(y.shape) != (m, 1024) or not torch.isfinite(y).all():
            raise RuntimeError(f"projection failed at m={m}")
        return y.contiguous().view(torch.uint8).clone()

    reference = [project(m) for m in range(1, 17)]
    torch.cuda.synchronize(device)
    hint = torch.empty(0, device=device)
    plans = int(state.native_ops.sm70_gemm_freeze_tuning(hint))
    if plans < 1:
        raise RuntimeError("unexpected empty tuning domain")
    for m, expected in enumerate(reference, 1):
        if not torch.equal(project(m), expected):
            raise RuntimeError(f"tuning freeze changed output at m={m}")
    if int(state.native_ops.sm70_gemm_freeze_tuning(hint)) != plans:
        raise RuntimeError("tuning count grew")
    return plans


class GuardedWorker(Worker):
    def compile_or_warm_up_model(self):
        times = super().compile_or_warm_up_model()
        if (
            not self.use_v2_model_runner
            or self.vllm_config.parallel_config.tensor_parallel_size != 2
        ):
            raise RuntimeError("this warmup requires 1Cat V2 TP2")
        fc = self.model_runner.speculator.model.model.fc
        state = fc._sm70_dense_state
        if state.weight is not fc.weight:
            raise RuntimeError("unbound projection")
        with torch.cuda.device(self.device):
            plans = preheat(state, self.device)
            torch.cuda.empty_cache()
            free = torch.cuda.mem_get_info(self.device)[0] // (1024**2)
        print(
            f"Q4_PREFLIGHT rank={self.rank} plans={plans} verified=16 free_mib={free}",
            flush=True,
        )
        return times
