#!/usr/bin/env python3
"""用真实长请求反推 KV 池的真实 token 容量。

原理：kv_cache_usage_perc × 池容量 = 实际占用 token 数。
发一个已知长度的唯一 prompt（不命中 prefix cache），在 prefill/decode 期间
采样 usage 峰值，用 usage.prompt_tokens / (peak - baseline) 反算池容量。
与 cache_config_info 报的 num_gpu_blocks*block_size 对照，判断哪个是真实值。
"""
import json
import random
import re
import string
import threading
import time
import urllib.request

BASE = "http://127.0.0.1:8084"
RESULT = {}


def read_metrics():
    try:
        text = urllib.request.urlopen(BASE + "/metrics", timeout=5).read().decode("utf-8", "replace")
    except Exception:
        return None, None
    usage = None
    cap = None
    blocks = None
    bsize = None
    for line in text.splitlines():
        if line.startswith("vllm:kv_cache_usage_perc"):
            usage = float(line.rsplit(" ", 1)[1])
        elif line.startswith("vllm:cache_config_info"):
            m1 = re.search(r'num_gpu_blocks="(\d+)"', line)
            m2 = re.search(r'(?<![a-z_])block_size="(\d+)"', line)
            if m1 and m2:
                blocks = int(m1.group(1))
                bsize = int(m2.group(1))
                cap = blocks * bsize
    return usage, {"cap": cap, "blocks": blocks, "bsize": bsize}


def sampler(stop_evt, out):
    peak = 0.0
    while not stop_evt.is_set():
        u, _ = read_metrics()
        if u is not None and u > peak:
            peak = u
        time.sleep(0.15)
    out["peak"] = peak


def main():
    # 1) 基线（静止态）
    base_samples = []
    for _ in range(6):
        u, info = read_metrics()
        if u is not None:
            base_samples.append(u)
        time.sleep(0.5)
    base = max(base_samples) if base_samples else 0.0
    print("metrics 报的池: blocks=%s block_size=%s cap=%s tokens" % (info["blocks"], info["bsize"], info["cap"]))
    print("baseline usage samples:", base_samples)

    # 2) 唯一长 prompt（tag 保证不命中 prefix cache）
    tag = "%d-%s" % (int(time.time()), "".join(random.choices(string.ascii_lowercase, k=16)))
    filler = "这一段用于填充上下文长度，内容刻意不重复以免命中前缀缓存。" * 4000
    prompt = ("材料编号 %s 开始。\n" % tag) + filler + "\n材料结束。请只回复 OK。"

    payload = json.dumps({
        "model": "Qwen4-35B-A3B-NVFP4",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 48,
        "temperature": 0.0,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode("utf-8")

    out = {}
    stop = threading.Event()
    th = threading.Thread(target=sampler, args=(stop, out), daemon=True)
    th.start()

    t0 = time.time()
    req = urllib.request.Request(BASE + "/v1/chat/completions", data=payload,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.loads(r.read().decode("utf-8"))
    elapsed = time.time() - t0
    stop.set()
    th.join(timeout=3)

    usage = resp["usage"]
    peak = out.get("peak", 0.0)
    delta = peak - base
    pt = usage["prompt_tokens"]
    print("请求耗时: %.2fs" % elapsed)
    print("usage.prompt_tokens = %d, completion_tokens = %d" % (pt, usage["completion_tokens"]))
    print("usage 峰值 = %.6f, 基线 = %.6f, Δ = %.6f" % (peak, base, delta))
    if delta > 1e-6:
        implied = pt / delta
        print("==> 反推池容量 = %.0f tokens (%.1fK)" % (implied, implied / 1024.0))
        print("==> metrics 报的池 = %s tokens (%.1fK)" % (info["cap"], info["cap"] / 1024.0))
        print("==> 比值 反推/metrics = %.3f" % (implied / float(info["cap"])))
    else:
        print("!! Δ 过小，无法反推")


if __name__ == "__main__":
    main()
