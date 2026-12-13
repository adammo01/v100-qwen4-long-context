"""Independent copy vs QPN down projection, NOT an AllReduce benchmark."""

import ctypes as c
import statistics
import random
import json
from moe import torch, weight, INTER, K, sample, check

rt = c.CDLL("libcudart.so.12")
copy = c.CDLL("./push.so").send_rows
copy.argtypes = [c.c_void_p, c.c_void_p, c.c_int, c.c_void_p]


def probe(m, down, y):
    check(1200)
    src = torch.randn((m, K), dtype=torch.float16, device="cuda:0")
    dest = torch.zeros_like(src, device="cuda:1")
    torch.cuda.synchronize(1)
    down(8)
    ref = y.clone()
    assert torch.isfinite(ref).all()
    side = torch.cuda.Stream(device=0)

    def send():
        err = copy(
            dest.data_ptr(),
            src.data_ptr(),
            src.numel() * 2,
            torch.cuda.current_stream().cuda_stream,
        )
        if err:
            raise RuntimeError(err)

    send()
    torch.cuda.synchronize()
    assert torch.equal(src.cpu(), dest.cpu())
    graphs = {}
    for mode in ["send", "down", "serial", "overlap"]:
        check(1200)
        g = torch.cuda.CUDAGraph()
        with torch.cuda.graph(g):
            main = torch.cuda.current_stream()
            if mode == "overlap":
                side.wait_stream(main)
            for _ in range(24):
                if mode in ["send", "serial"]:
                    send()
                if mode == "overlap":
                    with torch.cuda.stream(side):
                        send()
                if mode != "send":
                    down(8)
            if mode == "overlap":
                main.wait_stream(side)
        graphs[mode] = g
        dest.zero_()
        torch.cuda.synchronize(1)
        y.zero_()
        for _ in range(4):
            g.replay()
        torch.cuda.synchronize()
        if mode != "send":
            assert torch.equal(ref.view(torch.uint8), y.view(torch.uint8))
        if mode != "down":
            assert torch.equal(src.cpu(), dest.cpu())
    times = {k: [] for k in graphs}
    for _ in range(21):
        for mode in random.sample(list(graphs), len(graphs)):
            a, b = (
                torch.cuda.Event(enable_timing=True),
                torch.cuda.Event(enable_timing=True),
            )
            a.record()
            graphs[mode].replay()
            b.record()
            b.synchronize()
            times[mode].append(round(a.elapsed_time(b) * 1000 / 24, 3))
    print(
        json.dumps(
            dict(
                m=m,
                bytes=src.numel() * 2,
                median_us={k: statistics.median(v) for k, v in times.items()},
                free=check(1200),
                samples=times,
            )
        ),
        flush=True,
    )


with torch.inference_mode():
    assert torch.cuda.device_count() == 2 and torch.cuda.can_device_access_peer(0, 1)
    torch.cuda.set_per_process_memory_fraction(0.005, 1)
    torch.cuda.init()
    torch.cuda.synchronize(1)
    torch.cuda.set_device(0)
    if rt.cudaSetDevice(0) != 0 or torch.cuda.current_device() != 0:
        raise RuntimeError("failed to select GPU0")
    err = rt.cudaDeviceEnablePeerAccess(1, 0)
    if err not in (0, 704):
        raise RuntimeError(err)
    rt.cudaGetLastError()
    w13, w2 = weight(INTER * 2, K), weight(K, INTER)
    for m in [8, 16, 32]:
        sample(m, 64, w13, w2, probe)
