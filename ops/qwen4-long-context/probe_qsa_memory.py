"""Isolated paged-QSA launch diagnostic. Run only while serving is stopped.

Compares a fresh kernel launch under memory pressure with prewarming before
pressure. GPU allocations are process-local and released when the process exits.
"""
import argparse
import json
import math
import torch
from vllm.models.qwen4_exp.nvidia.ops.qsa import qsa_mqa_paged


def state():
    free, total = torch.cuda.mem_get_info()
    return {"driver_free": free, "total": total, "allocated": torch.cuda.memory_allocated(),
            "reserved": torch.cuda.memory_reserved()}


def launch():
    logits, visible = qsa_mqa_paged(q, keys, pages, mapping, positions, lengths, 4,
                                   num_columns=65536, shared_key_scoring=False)
    torch.cuda.synchronize()
    expected = torch.relu(q[0].float() @ keys[0, :128, 0].float().t()).sum(0) / math.sqrt(128)
    difference = (logits[0, :128] - expected).abs().max().item()
    valid = int(visible[0].item())
    finite = bool(torch.isfinite(logits[0, :valid]).all())
    return {"max_abs_error": difference, "visible": visible.cpu().tolist(),
            "finite": finite,
            "passed": difference < .02 and finite and valid == 64999}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prewarm", action="store_true")
    parser.add_argument("--leave-mib", type=int, default=320)
    args = parser.parse_args()
    torch.cuda.set_device(0)
    torch.manual_seed(20261205)
    q = torch.randn((80, 4, 128), device="cuda", dtype=torch.float16) * .1
    keys = torch.randn((1, 512, 1, 128), device="cuda", dtype=torch.float16) * .1
    pages = torch.zeros((2, 256), device="cuda", dtype=torch.int32)
    mapping = torch.cat((torch.zeros(4, device="cuda", dtype=torch.int32), torch.ones(76, device="cuda", dtype=torch.int32)))
    positions = torch.cat((torch.arange(259996, 260000, device="cuda", dtype=torch.int32), torch.arange(76, device="cuda", dtype=torch.int32)))
    lengths = torch.tensor([260000, 76], device="cuda", dtype=torch.int32)
    torch.cuda.synchronize()
    record = {"args": vars(args), "initial": state()}
    if args.prewarm:
        record["prewarm"] = launch()
        record["after_prewarm"] = state()
        torch.cuda.empty_cache()
    free, _ = torch.cuda.mem_get_info()
    parking = torch.empty((free - args.leave_mib * 1024**2,), device="cuda", dtype=torch.uint8)
    record["before_launch"] = state()
    try:
        record["launch"] = launch()
        record["after_launch"] = state()
    except Exception as exc:
        record["error"] = str(exc)
    print(json.dumps(record), flush=True)
