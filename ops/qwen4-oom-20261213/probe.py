"""Isolated TP2 projection probe, never loads checkpoint weights."""

import os
import re
import json
import urllib.request
import subprocess


def check():
    with urllib.request.urlopen("http://127.0.0.1:8084/metrics", timeout=5) as r:
        jobs = re.findall(
            r"^vllm:num_requests_(?:running|waiting)\{[^\n]*\}\s+([0-9.eE+-]+)$",
            r.read().decode(),
            re.M,
        )
    if len(jobs) != 2 or any(map(float, jobs)):
        raise RuntimeError("engine not idle")


def run():
    import time
    import torch
    import vllm._custom_ops  # noqa: F401
    from vllm.config.sm70_native import Sm70NativeConfig
    from vllm._sm70.policy import NativeBindings

    for _ in range(75):
        try:
            check()
            break
        except RuntimeError:
            time.sleep(2)
    else:
        raise RuntimeError("busy")
    devices = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=memory.free,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        text=True,
    )
    for line in devices.splitlines():
        free, temp = map(int, line.split(","))
        if free < 2200 or temp >= 72:
            raise RuntimeError("insufficient headroom")
    assert os.environ["CUDA_VISIBLE_DEVICES"] == "0"
    torch.cuda.set_per_process_memory_fraction(0.012)
    torch.manual_seed(1088)
    data = {}
    for tag, value in (("guard", "0"), ("stock", None)):
        check()
        if value is not None:
            os.environ["VLLM_SM70_F16_DENSE_TUNE_MAX_M"] = value
        else:
            os.environ.pop("VLLM_SM70_F16_DENSE_TUNE_MAX_M", None)
        policy = Sm70NativeConfig()
        policy.resolve("f16")
        if value is not None:
            assert policy.hash_options()["f16_dense_tune_max_m"] == value
        op = NativeBindings(policy.values)
        torch.manual_seed(1088)
        result = {}
        for n in [1024, 2048]:
            check()
            torch.manual_seed(1000 + n)
            w = torch.randn(n, 10240, dtype=torch.float16, device="cuda").mul_(0.01)
            prepared, ld = op.sm70_f16_prepare(w)
            ld = int(ld[0].item())
            for m in [2] if tag == "stock" else range(1, 17):
                if tag == "stock" or m == 1:
                    check()
                torch.manual_seed(n + m)
                x = torch.randn(m, 10240, dtype=torch.float16, device="cuda")
                out = torch.empty((m, n), dtype=x.dtype, device=x.device)
                op.sm70_f16_gemm_out(out, x, prepared, ld, False)
                assert torch.isfinite(out).all() and out.abs().max() > 0
                result[n, m] = out.cpu()
                if m == 2:
                    ref = x.cpu().float() @ w.cpu().float().T
                    err = float((ref - result[n, m].float()).abs().max())
                    print(json.dumps(dict(tag=tag, n=n, m=m, err=err)), flush=True)
                    assert err < 0.04
            del w, prepared
        measured = int(op.sm70_gemm_freeze_tuning(torch.empty(0, device="cuda")))
        print(
            json.dumps(
                dict(
                    test=tag,
                    measured=measured,
                    cases=len(result),
                    free_mib=torch.cuda.mem_get_info()[0] // 2**20,
                )
            ),
            flush=True,
        )
        data[tag] = result
        if tag == "stock":
            assert measured > 0
        else:
            assert measured == 0
    diff = {
        str(k): float((v - data["stock"][k]).abs().max())
        for k in data["stock"]
        for v in [data["guard"][k]]
        if not torch.equal(v.view(torch.uint8), data["stock"][k].view(torch.uint8))
    }
    print(json.dumps(dict(differences=diff)), flush=True)


if __name__ == "__main__":
    run()
