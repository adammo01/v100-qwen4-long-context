"""Isolated 1Cat 1.6.1 SM70 GDN verifier comparison. No engine changes."""

import os
import ctypes
import json
import random
import statistics
import sys
from pathlib import Path
import re
import urllib.request
import pynvml as nv

nv.nvmlInit()
devices = [
    nv.nvmlDeviceGetHandleByIndex(int(i))
    for i in os.environ["CUDA_VISIBLE_DEVICES"].split(",")
]
device = devices[0]


def check(reserve=1024):
    with urllib.request.urlopen("http://127.0.0.1:8084/metrics", timeout=5) as r:
        data = r.read().decode()
    jobs = re.findall(
        r"^vllm:num_requests_(?:running|waiting)\{[^\n]*\}\s+([0-9.eE+-]+)$", data, re.M
    )
    if len(jobs) != 2 or any(map(float, jobs)):
        raise RuntimeError("non-idle engine")
    free = min(nv.nvmlDeviceGetMemoryInfo(d).free // 2**20 for d in devices)
    if free < reserve or any(nv.nvmlDeviceGetTemperature(d, 0) >= 72 for d in devices):
        raise RuntimeError("headroom")
    return free


print("before MiB", check(1650), flush=True)
import torch  # noqa: E402 - check available memory before loading CUDA

torch.set_num_threads(1)
torch.cuda.set_per_process_memory_fraction(0.005)
torch.ops.load_library(
    str(Path(sys.prefix) / "lib/python3.12/site-packages/vllm/_C.abi3.so")
)
op = torch.ops._C.sm70_gdn_verify_conv_gated_norm_out
print("loaded MiB", check(), flush=True)
custom = "--custom" in sys.argv
variants = {}
if custom:
    for i, name in enumerate(["generic", "heads", "packed"], 4):
        run_fn = ctypes.CDLL(str(Path(name + ".so").resolve())).run_gdn
        run_fn.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        run_fn.restype = ctypes.c_int
        variants[i] = run_fn
configs = [1, *variants] if custom else [1, 2, 3]


def make(n, t, seed):
    torch.manual_seed(seed)

    def half(*shape):
        return (torch.randn(shape) * 0.2).half().cuda()

    def ints(lst):
        return torch.tensor(lst, dtype=torch.int32, device="cuda")

    m = n * t
    pack = half(m, 4096 + 2048 + 32)
    q = pack[:, :4096]
    z = pack[:, 4096:6144].view(m, 16, 128)
    a, b = pack[:, 6144:6160], pack[:, 6160:]
    alog = half(16).float()
    bias = half(16)
    if seed % 2:
        bias = bias.float()
    cu = ints(list(range(0, m + 1, t)))
    idx = ints(list(range(n))).reshape(n, 1)
    rn = ints([seed % t] * n)
    rmap = ints([2 * i + seed % 2 for i in range(n)])
    ckt = ints([t // 2 if seed % 2 else -1] * n)
    cks = ints([n + i if seed % 2 else -1 for i in range(n)])
    conv = half(n, 4096, 10)
    cw = half(4096, 4)
    acc = ints([1 + seed % t] * n)
    state = half(2 * n, 16, 128, 128).float()
    buf = half(2, n, 8, 3104).float()
    w = half(128)
    o = torch.zeros((m, 16, 128), dtype=torch.float16, device="cuda")
    outputs = [o, state, conv, buf]
    initial = [x.clone() for x in outputs]
    args = [
        q,
        a,
        b,
        alog,
        bias,
        state,
        o,
        cu,
        idx,
        buf,
        rn,
        rmap,
        ckt,
        cks,
        z,
        w,
        conv,
        cw,
        acc,
    ]
    pointers = (ctypes.c_void_p * len(args))(*(x.data_ptr() for x in args))

    def run(cfg):
        if cfg in variants:
            assert t == 8 and n in (1, 2, 4)
            err = variants[cfg](
                n,
                int(bias.dtype == torch.float32),
                torch.cuda.current_stream().cuda_stream,
                pointers,
            )
            if err:
                raise RuntimeError(err)
            return
        op(
            q,
            a,
            b,
            alog,
            bias,
            state,
            o,
            cu,
            idx,
            None,
            8,
            16,
            128**-0.5,
            cfg,
            buf,
            rn,
            None,
            t,
            rmap,
            ckt,
            cks,
            z,
            w,
            1.0e-6,
            conv,
            cw,
            acc,
        )

    def verify(cfg):
        for x, y in zip(outputs, initial):
            x.copy_(y)
        run(cfg)
        return [x.cpu() for x in outputs]

    return run, verify


def bench(n, t):
    check()
    diffs = {str(i): [0] * 4 for i in configs}
    for seed in (0, 1, 3, 6, 7, 8):
        run, verify = make(n, t, seed)
        ref = verify(1)
        assert ref[0].abs().max() > 0 and all(torch.isfinite(x).all() for x in ref)
        for cfg in configs:
            for j, (x, y) in enumerate(zip(ref, verify(cfg))):
                assert torch.isfinite(y).all()
                diffs[str(cfg)][j] += int(
                    (x.view(torch.uint8) != y.view(torch.uint8)).sum()
                )
    # Time only the native launch in a CUDA graph. Shared synthetic state is for timing only.
    run, verify = make(n, t, 3)
    graphs = {}
    for cfg in configs:
        verify(cfg)
        g = torch.cuda.CUDAGraph()
        with torch.cuda.graph(g):
            for _ in range(64):
                run(cfg)
        graphs[cfg] = g
        for _ in range(3):
            g.replay()
    torch.cuda.synchronize()
    samples = {i: [] for i in graphs}
    for _ in range(19):
        for cfg in random.sample(configs, len(configs)):
            a, b = (
                torch.cuda.Event(enable_timing=True),
                torch.cuda.Event(enable_timing=True),
            )
            a.record()
            graphs[cfg].replay()
            b.record()
            b.synchronize()
            samples[cfg].append(round(a.elapsed_time(b) * 1000 / 64, 3))
    print(
        json.dumps(
            dict(
                n=n,
                t=t,
                free=check(),
                clock=nv.nvmlDeviceGetClockInfo(device, nv.NVML_CLOCK_SM),
                differences=diffs,
                median_us={k: statistics.median(v) for k, v in samples.items()},
                samples=samples,
            )
        ),
        flush=True,
    )


random.seed(20261213)


@torch.inference_mode()
def main():
    for n, t in (
        [(1, 8), (2, 8), (4, 8)] * 3
        if custom
        else [(1, 8), (2, 8), (4, 8), (1, 6), (1, 4)]
    ):
        bench(n, t)
    print("Peak allocated MiB", torch.cuda.max_memory_allocated() / 2**20)


if __name__ == "__main__":
    main()
