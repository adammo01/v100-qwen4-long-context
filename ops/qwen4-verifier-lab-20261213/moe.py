"""Time each QPN projection at TP2 widths, with two synthetic routing distributions."""

import json
import statistics
import random
from native import torch, check, nv, device

E, K, INTER, TOP = 64, 2048, 256, 8
torch.manual_seed(20261213)
D = "cuda"


def weight(n, k):
    return (
        torch.randint(0, 256, (E, n, k // 2), dtype=torch.uint8, device=D),
        torch.randint(25, 48, (E, n, k // 16), dtype=torch.uint8, device=D),
        torch.full((E,), 0.008, dtype=torch.float32, device=D),
    )


def sample(m, pool, w13, w2, overlap=None):
    check(1250)
    ids = torch.cat([torch.randperm(pool)[:TOP] for _ in range(m)])
    gids, cnt = torch.unique(ids, sorted=True, return_counts=True)
    slots = m * TOP
    offsets = torch.full((slots + 1,), slots, dtype=torch.int32)
    offsets[0] = 0
    offsets[1 : len(cnt) + 1] = cnt.cumsum(0)
    experts = torch.zeros(slots, dtype=torch.int32)
    experts[: len(cnt)] = gids
    args = (ids.argsort(stable=True).int().cuda(), experts.cuda(), offsets.cuda(), TOP)
    x = torch.randn((m, K), dtype=torch.float16, device=D)
    inter = torch.empty((slots, INTER), dtype=torch.float16, device=D)
    y = torch.empty((slots, K), dtype=torch.float16, device=D)
    baseline = 4 if 13 <= m <= 28 else 8

    def up(s):
        torch.ops._C.skinny_moe_qpn_w13_silu_sm70(x, *w13, *args, inter, m, s, 3, 0.0)

    def down(s):
        torch.ops._C.skinny_moe_qpn_sm70(inter, *w2, *args, y, True, m, s, 1, 0)

    if overlap:
        up(baseline)
        return overlap(m, down, y)

    for proj, fn, out, base in [("up", up, inter, baseline), ("down", down, y, 8)]:
        up(baseline)
        fn(base)
        ref = out.clone()
        assert torch.isfinite(ref).all() and ref.abs().max() > 0
        graphs, changed, times = {}, {}, {}
        for split in [4, 8, 16]:
            out.fill_(float("nan"))
            fn(split)
            assert torch.isfinite(out).all()
            changed[split] = (
                (ref.view(torch.uint8) != out.view(torch.uint8)).sum().item()
            )
            g = torch.cuda.CUDAGraph()
            with torch.cuda.graph(g):
                for _ in range(16):
                    fn(split)
            graphs[split] = g
            times[split] = []
            for _ in range(3):
                g.replay()
        torch.cuda.synchronize()
        for _ in range(15):
            for s in random.sample(list(graphs), len(graphs)):
                a, b = (
                    torch.cuda.Event(enable_timing=True),
                    torch.cuda.Event(enable_timing=True),
                )
                a.record()
                graphs[s].replay()
                b.record()
                b.synchronize()
                times[s].append(round(a.elapsed_time(b) * 1000 / 16, 3))
        print(
            json.dumps(
                dict(
                    m=m,
                    pool=pool,
                    unique=len(cnt),
                    projection=proj,
                    base=base,
                    changed_bytes=changed,
                    median_us={s: statistics.median(t) for s, t in times.items()},
                    free=check(1200),
                    clock=nv.nvmlDeviceGetClockInfo(device, nv.NVML_CLOCK_SM),
                    samples=times,
                )
            ),
            flush=True,
        )


@torch.inference_mode()
def main():
    w13, w2 = weight(INTER * 2, K), weight(K, INTER)
    for m in [8, 16, 32]:
        for pool in [16, 64]:
            sample(m, pool, w13, w2)
    print("Peak allocated MiB", torch.cuda.max_memory_allocated() / 2**20)


if __name__ == "__main__":
    main()
